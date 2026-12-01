"""chief capture: inputs from the team's own tests (python modules) and a recording proxy (services)."""
from __future__ import annotations

import contextlib
import dataclasses
import enum
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from chieflib.cli import cmd_capture, main  # noqa: E402
from chieflib.core import ChiefError, load_config, read_jsonl  # noqa: E402

CALC = '''
def add(a, b):
    return a + b

def div(a, b):
    return a / b

def _hidden(x):
    return x

class Acc:
    def __init__(self, start=0):
        self.n = start

    def add(self, k):
        self.n += k
        return self.n

    def twice(self, k):
        self.add(k)
        return self.add(k)
'''
TEST_CALC = '''
import unittest
import calc


class T(unittest.TestCase):
    def test_all(self):
        self.assertEqual(calc.add(1, 2), 3)
        self.assertEqual(calc.add(1, 2), 3)
        self.assertEqual(calc.add(a=4, b=5), 9)
        with self.assertRaises(ZeroDivisionError):
            calc.div(1, 0)
        a = calc.Acc(10)
        a.add(2)
        a.twice(3)
        self.assertEqual(a.n, 18)
        with self.assertRaises(TypeError):
            calc.add(object(), 1)


if __name__ == "__main__":
    unittest.main()
'''
APP = '''import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

ITEMS = []


class H(BaseHTTPRequestHandler):
    def send(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.send(200, {"items": ITEMS})

    def do_POST(self):
        ITEMS.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send(201, {"n": len(ITEMS)})

    def log_message(self, *a):
        pass


HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), H).serve_forever()
'''
CLIENT = '''import json, os, urllib.request

base = os.environ["API_URL"]
req = urllib.request.Request(base + "/items", json.dumps({"name": "a"}).encode(),
                             {"Content-Type": "application/json"}, method="POST")
assert urllib.request.urlopen(req).status == 201
assert json.load(urllib.request.urlopen(base + "/items?limit=5"))["items"] == [{"name": "a"}]
'''


BOX = """
class Res:
    def __init__(self, n):
        self.n = n

    def poke(self, k):
        return k


class Svc:
    def notify(self, client, msg):
        client.send(msg)


class Boom(Exception):
    pass


SENTINEL = object()
ERR = Boom("x")


def fails():
    raise ERR


def gives():
    return SENTINEL


def one(a):
    return a
"""
AWAIT = """
async def fetch(x):
    return x
"""


def load_sitecustomize():
    spec = importlib.util.spec_from_file_location("chief_sc_under_test", ROOT / "chieflib/capture/py/sitecustomize.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # no CHIEF_CAPTURE_FILE here: nothing is hooked
    return mod


@dataclasses.dataclass
class Point:
    a: int
    b: str


@dataclasses.dataclass
class Guarded:
    a: int

    def __getattribute__(self, name):
        if name == "a":
            raise AssertionError("team code ran")
        return object.__getattribute__(self, name)


class Color(enum.Enum):
    RED = 1


class SitecustomizeTest(unittest.TestCase):
    def setUp(self):
        self.sc = load_sitecustomize()

    def test_a_finalizer_firing_while_the_lock_is_held_completes(self):
        tmp = tempfile.NamedTemporaryFile(mode="w", delete=False)
        self.addCleanup(os.unlink, tmp.name)
        self.sc.FILE = tmp.name

        def inside_append():  # json.dumps inside append triggers a GC pass that finalizes an instance: flush -> append
            with self.sc._lock:
                self.sc.append({"fn": "f", "args": []})

        t = threading.Thread(target=inside_append, daemon=True)
        t.start()
        t.join(5)
        self.assertFalse(t.is_alive(), "append re-entered on the same thread and hung")

    def test_plain_accepts_dataclass_enum_and_numpy(self):
        self.assertTrue(self.sc.plain([Point(1, "x"), Color.RED]))
        try:
            import numpy
        except ImportError:
            self.skipTest("numpy not installed")
        self.assertTrue(self.sc.plain([numpy.array([1, 2])]))

    def test_plain_reads_dataclass_fields_without_running_team_code(self):
        self.assertTrue(self.sc.plain([Guarded(1)]))


class Args:
    unit = "calc"
    max = 500
    command = [sys.executable, "-m", "unittest", "test_calc"]


class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.dir.name)
        (self.repo / ".chief").mkdir()
        (self.repo / ".chief/config.json").write_text(json.dumps({"canonical": "rust"}))
        self.cfg = load_config(self.repo)

    def tearDown(self):
        self.dir.cleanup()

    def unit(self, name, **u):
        d = self.repo / ".chief/units" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "unit.json").write_text(json.dumps(u))
        return d

    def capture(self, cwd=None, **over):
        """The team's command runs where the user stands: the repo root unless `cwd` says otherwise."""
        args = type("A", (Args,), over)
        out, old = io.StringIO(), os.getcwd()
        os.chdir(cwd or self.repo)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = cmd_capture(self.repo, self.cfg, args)
        finally:
            os.chdir(old)
        return code, out.getvalue()

    def module(self):
        (self.repo / "calc.py").write_text(CALC)
        (self.repo / "test_calc.py").write_text(TEST_CALC)
        return self.unit("calc", sources=["calc.py"], target="calc.rs")

    def test_capture_python_module_calls(self):
        d = self.module()
        code, out = self.capture()
        self.assertEqual(code, 0)
        rows = read_jsonl(d / "inputs.jsonl")
        self.assertIn({"fn": "add", "args": [1, 2]}, rows)
        self.assertIn({"fn": "add", "args": [4, 5]}, rows)  # keyword call, bound to positions
        self.assertIn({"fn": "div", "args": [1, 0]}, rows)
        self.assertEqual(sum(r == {"fn": "add", "args": [1, 2]} for r in rows), 1)  # deduped
        self.assertNotIn("_hidden", json.dumps(rows))
        # twice() calls add() inside: only the outer call is an op
        self.assertIn({"new": "Acc", "args": [10], "ops": [["add", [2]], ["twice", [3]]]}, rows)
        self.assertEqual(out.strip(), "captured 4 new calls (1 duplicates skipped); run `chief record calc`")
        code, out = self.capture()  # second run finds only duplicates
        self.assertIn("captured 0 new calls (5 duplicates skipped)", out)
        self.assertEqual(len(read_jsonl(d / "inputs.jsonl")), 4)

    def test_capture_skips_unencodable_args(self):
        d = self.module()
        code, _ = self.capture()
        self.assertEqual(code, 0)  # the team's test passes: add(object(), 1) still raised TypeError
        self.assertNotIn("object", (d / "inputs.jsonl").read_text())

    def test_capture_max_and_exit_code(self):
        d = self.module()
        code, out = self.capture(max=2, command=[sys.executable, "-c",
                                                 "import sys, calc; calc.add(1, 1); calc.add(2, 2); calc.add(3, 3); sys.exit(3)"])
        self.assertEqual(code, 3)
        self.assertEqual(len(read_jsonl(d / "inputs.jsonl")), 2)
        self.assertIn("captured 2 new calls", out)

    def test_capture_chains_to_the_teams_sitecustomize(self):
        self.module()
        (self.repo / "team").mkdir()
        (self.repo / "team/sitecustomize.py").write_text("import builtins\nbuiltins.TEAM_HOOK = 'ran'\n")
        old = os.environ.get("PYTHONPATH")
        os.environ["PYTHONPATH"] = str(self.repo / "team")
        try:
            code, _ = self.capture(command=[sys.executable, "-c",
                                            "import builtins, sys; sys.exit(0 if builtins.TEAM_HOOK == 'ran' else 9)"])
        finally:
            if old is None:
                del os.environ["PYTHONPATH"]
            else:
                os.environ["PYTHONPATH"] = old
        self.assertEqual(code, 0)

    def run_main(self, *argv):
        old, out = os.getcwd(), io.StringIO()
        os.chdir(self.repo)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                return main(list(argv)), out.getvalue()
        finally:
            os.chdir(old)

    def test_capture_cli_max_before_separator(self):
        d = self.module()
        code, out = self.run_main("capture", "calc", "--max", "1", "--", sys.executable, "-m", "unittest", "test_calc")
        self.assertEqual(code, 0)
        self.assertEqual(len(read_jsonl(d / "inputs.jsonl")), 1)
        self.assertIn("captured 1 new calls", out)

    def test_capture_cli_command_keeps_its_own_dashes(self):
        d = self.module()
        code, _ = self.run_main("capture", "calc", "--", sys.executable, "-c",
                                "import sys; sys.exit(0 if sys.argv[1:] == ['--max', '1', '--'] else 7)", "--max", "1", "--")
        self.assertEqual(code, 0)
        self.assertEqual(read_jsonl(d / "inputs.jsonl"), [])

    def test_capture_help_shows_the_command_form(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            main(["capture", "-h"])
        self.assertIn("-- COMMAND...", out.getvalue().split("\n\n")[0])

    def test_capture_max_below_one_is_refused(self):
        self.module()
        with self.assertRaisesRegex(ChiefError, "--max must be at least 1"):
            self.capture(max=0)

    def test_capture_says_how_many_calls_the_cap_dropped(self):
        self.module()
        _, out = self.capture(max=2, command=[sys.executable, "-c",
                                              "import calc; calc.add(1, 1); calc.add(2, 2); calc.add(3, 3)"])
        self.assertIn("captured 2 new calls (0 duplicates skipped, 1 dropped by --max 2)", out)

    def test_capture_cli_needs_a_command(self):
        self.module()
        code, _ = self.run_main("capture", "calc", "--max", "3")
        self.assertEqual(code, 2)

    def test_capture_service_session(self):
        (self.repo / "app.py").write_text(APP)
        (self.repo / "client.py").write_text(CLIENT)
        d = self.unit("svc", kind="service", sources=["app.py"], target="app.rs",
                      run={"source": "python3 app.py --port {port}", "ready": "/", "startup_timeout": 20},
                      capture={"env": "API_URL"})
        code, out = self.capture(unit="svc", command=[sys.executable, "client.py"])
        self.assertEqual(code, 0)
        sessions = read_jsonl(d / "sessions.jsonl")
        self.assertEqual(len(sessions), 1)
        reqs = sessions[0]["requests"]
        self.assertEqual(sessions[0]["name"], "captured")
        self.assertEqual([(r["method"], r["path"]) for r in reqs], [("POST", "/items"), ("GET", "/items")])
        self.assertEqual(reqs[0]["json"], {"name": "a"})
        self.assertEqual(reqs[1]["query"], {"limit": "5"})
        self.assertEqual(out.strip(), "captured 1 new calls (0 duplicates skipped); run `chief record svc`")
        _, out = self.capture(unit="svc", command=[sys.executable, "client.py"])
        self.assertIn("captured 0 new calls (1 duplicates skipped)", out)

    def test_capture_service_needs_env_name(self):
        (self.repo / "app.py").write_text(APP)
        self.unit("svc", kind="service", sources=["app.py"], target="app.rs", run={"source": "x {port}"})
        with self.assertRaisesRegex(ChiefError, r"svc: .*capture\.env"):
            self.capture(unit="svc")

    def test_capture_refuses_other_languages(self):
        (self.repo / "calc.ts").write_text("export const a = 1;\n")
        self.unit("calc", sources=["calc.ts"], target="calc.rs")
        with self.assertRaisesRegex(ChiefError, "capture supports python modules and services today; "
                                                "for typescript add inputs by hand"):
            self.capture()


    def box(self, text=BOX):
        (self.repo / "box.py").write_text(text)
        return self.unit("box", sources=["box.py"], target="box.rs")

    def run_child(self, script, unit="box", **over):
        """Run `script` under capture; its stderr (fd 2) lands in the returned string."""
        err = self.repo / "err.txt"
        pre = f"import os\nos.dup2(os.open({str(err)!r}, os.O_WRONLY | os.O_CREAT | os.O_APPEND), 2)\n"
        code, _ = self.capture(unit=unit, command=[sys.executable, "-c", pre + script], **over)
        return code, err.read_text() if err.exists() else ""

    def test_capture_never_calls_methods_on_a_mock_argument(self):
        d = self.box()
        code, err = self.run_child(
            "import sys\nfrom unittest.mock import Mock, call\nimport box\n"
            "c = Mock(); box.Svc().notify(c, 'hi')\n"
            "assert c.mock_calls == [call.send('hi')], c.mock_calls\n"
            "assert '_chief_capture_driver' not in sys.modules\n")
        self.assertEqual(code, 0, err)
        self.assertFalse((d / "inputs.jsonl").exists() and "Mock" in (d / "inputs.jsonl").read_text())

    def test_capture_keeps_exception_and_result_identity(self):
        d = self.box()
        code, err = self.run_child(
            "import box\n"
            "try:\n    box.fails()\nexcept box.Boom as e:\n    assert e is box.ERR\n"
            "else:\n    raise SystemExit(5)\n"
            "assert box.gives() is box.SENTINEL\n")
        self.assertEqual(code, 0, err)
        self.assertIn({"fn": "fails", "args": []}, read_jsonl(d / "inputs.jsonl"))

    def test_capture_bad_keywords_are_silent_and_still_raise(self):
        self.box()
        code, err = self.run_child(
            "import box\ntry:\n    box.one(nope=1)\nexcept TypeError:\n    pass\nelse:\n    raise SystemExit(5)\n")
        self.assertEqual(code, 0, err)
        self.assertNotIn("chief capture:", err)

    def test_capture_keeps_async_functions_async(self):
        d = self.box(AWAIT)
        code, err = self.run_child(
            "import asyncio, box\nassert asyncio.iscoroutinefunction(box.fetch)\n"
            "assert asyncio.run(box.fetch(3)) == 3\n")
        self.assertEqual(code, 0, err)
        self.assertIn({"fn": "fetch", "args": [3]}, read_jsonl(d / "inputs.jsonl"))

    def test_capture_lets_recorded_instances_die(self):
        d = self.box()
        code, err = self.run_child(
            "import gc, weakref, box\no = box.Res(1)\no.poke(2)\nr = weakref.ref(o)\ndel o\ngc.collect()\n"
            "assert r() is None\n")
        self.assertEqual(code, 0, err)
        self.assertIn({"new": "Res", "args": [1], "ops": [["poke", [2]]]}, read_jsonl(d / "inputs.jsonl"))

    def test_merge_appends_after_a_file_with_no_final_newline(self):
        d = self.module()
        (d / "inputs.jsonl").write_text(json.dumps({"fn": "add", "args": [9, 9]}))
        code, _ = self.capture()
        self.assertEqual(code, 0)
        rows = read_jsonl(d / "inputs.jsonl")
        self.assertIn({"fn": "add", "args": [9, 9]}, rows)
        self.assertIn({"fn": "add", "args": [1, 2]}, rows)

    def test_malformed_jsonl_line_names_file_and_line(self):
        d = self.module()
        (d / "inputs.jsonl").write_text('{"fn": "add", "args": [1, 1]}\nnot json\n')
        with self.assertRaisesRegex(ChiefError, r"inputs\.jsonl:2"):
            self.capture()

    def test_capture_runs_the_command_where_the_user_stands(self):
        self.module()
        sub = self.repo / "sub"
        sub.mkdir()
        out = self.repo / "cwd.txt"
        self.capture(cwd=sub, command=[sys.executable, "-c", f"import os; open({str(out)!r}, 'w').write(os.getcwd())"])
        self.assertEqual(os.path.realpath(out.read_text()), os.path.realpath(sub))

    def test_capture_hints_when_nothing_was_recorded(self):
        self.module()
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            cmd_capture(self.repo, self.cfg, type("A", (Args,), {"command": [sys.executable, "-c", "pass"]}))
        self.assertRegex(err.getvalue(), r"PYTHONPATH.*-I.*-S.*container")

    def test_capture_wraps_only_the_entry_file(self):
        (self.repo / "entry.py").write_text("def a(x):\n    return x\n")
        (self.repo / "helper.py").write_text("def b(x):\n    return x\n")
        d = self.unit("two", sources=["entry.py", "helper.py"], target="two.rs")
        self.run_child("import entry, helper\nentry.a(1)\nhelper.b(2)\n", unit="two")
        self.assertEqual(read_jsonl(d / "inputs.jsonl"), [{"fn": "a", "args": [1]}])

    def test_capture_warnings_bypass_a_redirected_stderr(self):
        self.box()
        code, err = self.run_child(
            "import contextlib, io, sitecustomize\nbuf = io.StringIO()\n"
            "with contextlib.redirect_stderr(buf):\n    sitecustomize.warn('x', ValueError('boom'))\n"
            "assert buf.getvalue() == ''\n")
        self.assertEqual(code, 0, err)
        self.assertIn("chief capture: x: ValueError: boom", err)


if __name__ == "__main__":
    unittest.main()
