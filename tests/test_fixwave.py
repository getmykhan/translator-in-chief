"""Fix wave after the plan 2 final review: refusals, ChiefError instead of tracebacks, world and value edge cases."""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from chieflib import drivers, values  # noqa: E402
from chieflib.cli import cmd_record, cmd_verify  # noqa: E402
from chieflib.core import ChiefError, fill, kill_group, load_cases, load_config, start_group  # noqa: E402
from chieflib.gate import pending  # noqa: E402
from chieflib.kinds import command, get_kind, service, workflow  # noqa: E402
from chieflib.world import World  # noqa: E402


class Args:
    unit = "u"
    impl = None
    repeat = None


class Repo(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.dir.name)
        (self.repo / ".chief").mkdir()
        (self.repo / ".chief/config.json").write_text(json.dumps({"canonical": "python"}))
        self.cfg = load_config(self.repo)

    def tearDown(self):
        self.dir.cleanup()

    def unit(self, unit: dict, **files: str) -> None:
        udir = self.repo / ".chief/units/u"
        udir.mkdir(parents=True, exist_ok=True)
        (udir / "unit.json").write_text(json.dumps(unit))
        for name, text in files.items():
            (udir / name).write_text(text)

    def cases_file(self) -> Path:
        return self.repo / ".chief/units/u/cases.jsonl"


class RecordRefusals(Repo):
    def test_command_with_todo_api_refuses(self):
        self.unit({"kind": "command", "source": "a.py", "target": "b.py", "api": {"TODO": "see references/kinds.md"},
                   "run": {"source": "true", "target": "true"}}, **{"inputs.jsonl": '{"args": []}\n'})
        with self.assertRaisesRegex(ChiefError, r"u: unit.json still has TODO markers at api.TODO.*chief record u"):
            cmd_record(self.repo, self.cfg, Args)
        self.assertFalse(self.cases_file().exists())

    def test_service_with_todo_api_refuses(self):
        self.unit({"kind": "service", "source": "a.py", "target": "b.py", "api": {"TODO": "x"},
                   "run": {"source": "true", "target": "true"}})
        with self.assertRaisesRegex(ChiefError, "TODO markers at api.TODO"):
            cmd_record(self.repo, self.cfg, Args)

    def test_todo_string_values_in_world_refuse(self):
        self.unit({"kind": "command", "source": "a.py", "target": "b.py", "world": {"clock": "TODO: iso time"},
                   "run": {"source": "true", "target": "true"}}, **{"inputs.jsonl": '{"args": []}\n'})
        with self.assertRaisesRegex(ChiefError, "TODO markers at world.clock"):
            cmd_record(self.repo, self.cfg, Args)

    def test_source_that_cannot_exec_is_not_recorded(self):
        self.unit({"kind": "command", "source": "a.py", "target": "b.py",
                   "run": {"source": "no-such-chief-binary", "target": "true"}}, **{"inputs.jsonl": '{"args": ["x"]}\n'})
        with self.assertRaisesRegex(ChiefError, r"u: case .x files.*chief:exec.*run\.source exists in source_cwd"):
            cmd_record(self.repo, self.cfg, Args)
        self.assertFalse(self.cases_file().exists())

    def test_source_server_that_never_starts_is_not_recorded(self):
        req = {"method": "GET", "path": "/", "query": {}, "headers": {}}
        self.unit({"kind": "service", "source": "a.py", "target": "b.py",
                   "run": {"source": "exit 1", "target": "true", "startup_timeout": 5}},
                  **{"sessions.jsonl": json.dumps({"name": "s1", "requests": [req]}) + "\n"})
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(
                ChiefError, r"u: case s1: GET /.*chief:startup.*starts the server on \{port\}"):
            cmd_record(self.repo, self.cfg, Args)
        self.assertFalse(self.cases_file().exists())


class ImplRefusal(Repo):
    def test_verify_impl_refuses_for_a_command_unit(self):
        self.unit({"kind": "command", "source": "a.py", "target": "b.py", "run": {"source": "echo hi", "target": "echo hi"}},
                  **{"inputs.jsonl": '{"args": []}\n'})
        (self.repo / "a.py").write_text("")
        (self.repo / "b.py").write_text("")
        cmd_record(self.repo, self.cfg, Args)
        self.assertEqual(len(load_cases(self.repo, "u")[1]), 1)

        class WithImpl(Args):
            impl = "nonsense.py"

        with self.assertRaisesRegex(ChiefError, "u: --impl works for module units only"):
            cmd_verify(self.repo, self.cfg, WithImpl)


class NoTracebacks(Repo):
    def test_fill_unknown_placeholder_is_a_chief_error(self):
        with self.assertRaisesRegex(ChiefError, r"u: template 'echo \$\{HOME\}': unknown placeholder HOME; write literal braces"):
            fill("echo ${HOME}", "u")
        with self.assertRaisesRegex(ChiefError, "unknown placeholder"):
            fill("awk '{print}'", "u")
        self.assertEqual(fill("echo {{x}} {root}", "u", root="r"), "echo {x} r")

    def test_command_template_error_names_the_unit(self):
        self.unit({"kind": "command", "source": "a.py", "target": "b.py", "run": {"source": "echo ${HOME}", "target": "x"}},
                  **{"inputs.jsonl": '{"args": []}\n'})
        with self.assertRaisesRegex(ChiefError, "u: case .*template .echo"):
            cmd_record(self.repo, self.cfg, Args)

    def test_workflow_shape_command_may_use_root(self):
        u = {"name": "u", "kind": "workflow", "shape": {"source": "echo {root} >&2; echo '{{\"dags\": {{}}}}'", "target": "x"}}
        self.assertEqual(workflow.run(self.repo, self.cfg, u, "source", [{}])[0], [{"ok": {"dags": {}}}])

    def test_workflow_shape_with_wrong_nested_types_is_a_chief_error(self):
        for bad in ('{"dags": {"x": []}}', '{"dags": {"x": {"tasks": []}}}', '{"dags": {"x": {"tasks": {"t": 1}}}}'):
            cmd = "echo '" + bad.replace("{", "{{").replace("}", "}}") + "'"
            u = {"name": "u", "kind": "workflow", "shape": {"source": cmd, "target": "x"}}
            with self.assertRaisesRegex(ChiefError, "did not print a shape"):
                workflow.run(self.repo, self.cfg, u, "source", [{}])

    def test_integer_args_are_stringified(self):
        u = {"name": "u", "kind": "command", "run": {"source": "echo", "target": "x"}}
        got = command.run(self.repo, self.cfg, u, "source", [{"args": [1, 2], "files": {}}])[0]
        self.assertEqual(got[0]["ok"]["stdout"], "1 2\n")

    def test_csv_error_in_stdout_is_a_value(self):
        run = {"source": "python3 -c \"print('a' * 200000)\"", "target": "x"}
        u = {"name": "u", "kind": "command", "run": run, "outputs": {"stdout": "csv"}}
        got = command.run(self.repo, self.cfg, u, "source", [{"args": [], "files": {}}])[0]
        self.assertIn("chief:unreadable", got[0]["ok"]["stdout"])

    def test_route_without_space_is_a_chief_error(self):
        u = {"name": "u", "kind": "service", "api": {"orders": {}}}
        with self.assertRaisesRegex(ChiefError, r"u: api route 'orders' must be written \"METHOD /path\""):
            service.calls(self.repo, self.cfg, u)

    def test_every_route_is_checked_before_drawing(self):
        api = {f"GET /r{i}": {} for i in range(40)} | {"orders": {}}
        u = {"name": "u", "kind": "service", "api": api, "random": {"count": 1, "ops": [1, 1]}}
        with self.assertRaisesRegex(ChiefError, r"api route 'orders' must be written"):
            service.calls(self.repo, self.cfg, u)

    def test_workflow_upstream_sorts_mixed_types(self):
        got = workflow._normal({"dags": {"d": {"tasks": {"t": {"upstream": [2, "a", 1]}}}}})
        self.assertEqual(got["dags"]["d"]["tasks"]["t"]["upstream"], [1, 2, "a"])

    def test_repeat_below_one_names_the_flag(self):
        self.unit({"source": "a.py", "target": "a.rs", "api": {"f": {"args": []}}})
        (self.repo / "a.py").write_text("def f(): return 1\n")
        for n in (0, -1):
            with self.assertRaisesRegex(ChiefError, "--repeat must be at least 1"):
                cmd_record(self.repo, self.cfg, type("A", (Args,), {"repeat": n}))

    def test_driver_crash_names_the_first_unanswered_call(self):
        (self.repo / "drv.py").write_text(
            "import sys\nline = sys.stdin.readline()\nprint('1')\nsys.exit(3)\n")
        (self.repo / "a.fk").write_text("x\n")
        cfg = {**self.cfg, "languages": {"fake": {"name": "fake", "ext": [".fk"], "driver": f"{sys.executable} drv.py"}}}
        with self.assertRaisesRegex(ChiefError, r"(?s)driver failed \(1/2 answers.*first unanswered call: \{\"fn\": \"second\""):
            drivers.run_driver(self.repo, cfg, self.repo / "a.fk", "u", [{"fn": "first"}, {"fn": "second"}])

    def test_list_api_builds_first(self):
        (self.repo / "drv.py").write_text(
            "import json, os\nprint(json.dumps({'functions': {'f': []}, 'classes': {}} if os.path.exists('built') else {}))\n"
            "raise SystemExit(0 if os.path.exists('built') else 1)\n")
        (self.repo / "a.fk").write_text("x\n")
        lang = {"name": "buildfake", "ext": [".fk"], "driver": f"{sys.executable} drv.py", "build": "touch built"}
        got = drivers.list_api(self.repo, {**self.cfg, "languages": {"buildfake": lang}}, self.repo / "a.fk")
        self.assertEqual(got, {"functions": {"f": []}, "classes": {}})

    def test_session_without_name_gets_an_index_name(self):
        req = {"method": "GET", "path": "/", "query": {}, "headers": {}}
        self.unit({"kind": "service"}, **{"sessions.jsonl": json.dumps({"requests": [req]}) + "\n"})
        got = service.calls(self.repo, self.cfg, {"name": "u"})
        self.assertEqual(service.describe(got[0]), "session 0: GET /")

    def test_each_route_is_validated_at_load(self):
        for bad, why in (('{"path": "/x"}', "route 0 has no response"), ('[1]', "route 0 is not an object"),
                         ('[{"method": "FETCH", "path": "/x", "json": {}}]', "route 0 has method 'FETCH'"),
                         ('{"a": 1}', "must hold a JSON list")):
            (self.repo / "routes.json").write_text(bad if bad.startswith(("[", "{\"a")) else f"[{bad}]")
            with self.assertRaisesRegex(ChiefError, f"u: world http U: routes file routes.json.*{why}"):
                World(self.repo, {"name": "u", "world": {"http": {"U": "routes.json"}}}, self.repo / "w").__enter__()


class WorldEdges(Repo):
    def upstream(self):
        (self.repo / "routes.json").write_text(json.dumps([{"path": "/*", "json": {}}]))
        return World(self.repo, {"world": {"http": {"U": "routes.json"}}}, self.repo / "w")

    def test_chunked_post_body_is_logged(self):
        with self.upstream() as w:
            sock = socket.create_connection(("127.0.0.1", w.upstreams["U"].port), timeout=5)
            sock.sendall(b"POST /c0/charges HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                         b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
                         b'6;ext=1\r\n{"amou\r\n8\r\nnt": 5}\n\r\n0\r\nX-Trailer: 1\r\n\r\n')
            while sock.recv(4096):
                pass
            sock.close()
            self.assertEqual(w.snapshot(0)["http"]["U"][0]["body"], {"amount": 5})

    def test_capture_proxy_decodes_chunked_bodies_and_survives_a_dead_upstream(self):
        from chieflib.capture.proxy import Recorder
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        dead = s.getsockname()[1]
        s.close()
        rec = Recorder(dead)
        self.addCleanup(rec.stop)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            sock = socket.create_connection(("127.0.0.1", rec.port), timeout=5)
            sock.sendall(b"POST /c HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                         b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
                         b'6\r\n{"amou\r\n8\r\nnt": 5}\n\r\n0\r\n\r\n')
            reply = b""
            while chunk := sock.recv(4096):
                reply += chunk
            sock.close()
        self.assertTrue(reply.startswith(b"HTTP/1.0 502") or reply.startswith(b"HTTP/1.1 502"), reply[:40])
        self.assertEqual(rec.requests[0]["json"], {"amount": 5})
        lines = [ln for ln in err.getvalue().splitlines() if ln.startswith("chief capture:")]
        self.assertEqual(len(lines), 1, err.getvalue())

    def test_non_utf8_body_is_logged_as_bytes(self):
        with self.upstream() as w:
            req = urllib.request.Request(f"http://127.0.0.1:{w.upstreams['U'].port}/c0/up", b"\xff\xfe\x00", method="POST")
            urllib.request.urlopen(req).read()
            self.assertEqual(w.snapshot(0)["http"]["U"][0]["body"], {"$bytes": base64.b64encode(b"\xff\xfe\x00").decode()})

    def test_kill_group_waits_for_the_group_not_the_shell(self):
        (self.repo / "slow.py").write_text(
            "import signal, sys, time\n"
            "def bye(*a):\n    time.sleep(0.6)\n    open('done', 'w').write('x')\n    sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, bye)\nopen('ready', 'w').write('x')\ntime.sleep(60)\n")
        proc = start_group("python3 slow.py & wait", self.repo, {}, subprocess.DEVNULL, subprocess.DEVNULL)
        for _ in range(100):
            if (self.repo / "ready").exists():
                break
            time.sleep(0.05)
        kill_group(proc, grace=10)
        self.assertTrue((self.repo / "done").exists())

    def test_keep_world_keeps_command_tmp_and_says_where(self):
        u = {"name": "u", "kind": "command", "run": {"source": "echo hi", "target": "x"}}
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"CHIEF_KEEP_WORLD": "1"}), contextlib.redirect_stderr(err):
            command.run(self.repo, self.cfg, u, "source", [{"args": [], "files": {}}])
        m = re.search(r"chief: kept world dirs in (\S+)", err.getvalue())
        self.assertTrue(m, err.getvalue())
        self.assertTrue(Path(m.group(1)).is_dir())
        shutil.rmtree(m.group(1))

    def test_seed_edit_makes_the_unit_stale(self):
        (self.repo / "a.py").write_text("")
        (self.repo / "b.py").write_text("")
        (self.repo / "s.sql").write_text("CREATE TABLE t(x);")
        (self.repo / "r.json").write_text("[]")
        (self.repo / "seed/sub").mkdir(parents=True)
        (self.repo / "seed/sub/f.txt").write_text("1")
        world = {"sqlite": {"env": "DB", "seed": "s.sql"}, "http": {"U": "r.json"}, "files": {"env": "D", "seed": "seed"}}
        self.unit({"kind": "command", "source": "a.py", "target": "b.py", "world": world,
                   "run": {"source": "true", "target": "true"}}, **{"inputs.jsonl": '{"args": []}\n'})
        cmd_record(self.repo, self.cfg, Args)
        self.assertEqual([p for p in pending(self.repo, self.cfg, False) if "changed" in p], [])
        for rel in ("s.sql", "r.json", "seed/sub/f.txt"):
            f = self.repo / rel
            old = f.read_text()
            f.write_text(old + " ")
            self.assertTrue([p for p in pending(self.repo, self.cfg, False) if "changed since" in p], rel)
            f.write_text(old)

    def test_module_coverage_lists_with_the_world_env(self):
        (self.repo / "m.py").write_text('import os\nDB = os.environ["APP_DB"]\n\ndef f(x: int) -> int:\n    return x\n\n'
                                       "def g(x: int) -> int:\n    return x\n")
        (self.repo / "s.sql").write_text("CREATE TABLE t(x);")
        u = {"name": "u", "source": "m.py", "target": "m.py", "world": {"sqlite": {"env": "APP_DB", "seed": "s.sql"}}}
        cases = [{"call": {"fn": "f", "args": [1]}, "expect": {}}]
        self.assertEqual(get_kind(u).coverage(self.repo, self.cfg, u, cases), ["g"])


class Values(Repo):
    def test_cell_with_trailing_newline_is_a_string(self):
        self.assertEqual(values._cell("5\n"), "5\n")
        self.assertEqual(values._cell("1.5\n"), "1.5\n")
        self.assertEqual((values._cell("5"), values._cell("1.5")), (5, 1.5))

    def test_csv_parts_with_different_headers_are_unreadable(self):
        d = self.repo / "t"
        d.mkdir()
        (d / "part-0.csv").write_text("a,b\n1,2\n")
        (d / "part-1.csv").write_text("b,a\n3,4\n")
        with self.assertRaisesRegex(values.Unreadable, r"part-1.csv has columns \['b', 'a'\]"):
            values.read_table(d, "csv", True)

    def test_jsonl_columns_are_sorted_by_name(self):
        f = self.repo / "t.jsonl"
        f.write_text('{"b": 2, "a": 1}\n')
        self.assertEqual(values.read_table(f, "jsonl", True)["$table"], {"columns": ["a", "b"], "rows": [[1, 2]]})

    def test_oserror_text_carries_no_temp_path(self):
        boom = OSError(2, "No such file or directory", str(self.repo / "out/t.csv"))
        f = self.repo / "t.csv"
        f.write_text("a\n")
        with mock.patch.object(values, "_read_part", side_effect=boom), self.assertRaises(values.Unreadable) as cm:
            values.read_table(f, "csv", True)
        self.assertEqual(str(cm.exception), "FileNotFoundError: No such file or directory")


if __name__ == "__main__":
    unittest.main()
