"""Tests for bin/chief and the bundled drivers. Run: python3 -m unittest discover tests"""
from __future__ import annotations

import contextlib
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import chieflib as chief  # noqa: E402

HAS_NODE = shutil.which("node") is not None

PY_SOURCE = '''
from dataclasses import dataclass

def split(total: int, parts: int) -> list:
    if parts <= 0:
        raise ValueError("parts must be positive")
    q, r = divmod(total, parts)
    return [q + 1] * r + [q] * (parts - r)

class Counter:
    def __init__(self, start: int):
        self.n = start
    def add(self, k: int) -> int:
        if k < 0:
            raise ValueError("negative")
        self.n += k
        return self.n
'''

# A faithful JavaScript translation: floor division and Python's modulo sign rule.
JS_TARGET = '''
export function split(total, parts) {
  if (parts <= 0) throw new ValueError();
  const q = Math.floor(total / parts), r = total - q * parts;
  return [...Array(r).fill(q + 1), ...Array(parts - r).fill(q)];
}
class ValueError extends Error {}
export class Counter {
  constructor(start) { this.n = start; }
  add(k) { if (k < 0) throw new ValueError(); this.n += k; return this.n; }
}
'''


def run(args, cwd):
    out, err = io.StringIO(), io.StringIO()
    old = os.getcwd()
    os.chdir(cwd)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = chief.main(args)
    finally:
        os.chdir(old)
    return code, out.getvalue() + err.getvalue()


class LoadConfigTest(unittest.TestCase):
    def test_configured_language_merges_over_the_built_in_entry(self):
        before = json.dumps(chief.LANGUAGES, sort_keys=True)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".chief").mkdir()
            (Path(tmp) / ".chief" / "config.json").write_text(
                json.dumps({"canonical": "go", "languages": {"go": {"cwd": "go"}}}))
            go = chief.load_config(Path(tmp))["languages"]["go"]
        self.assertEqual(go["ext"], [".go"])
        self.assertEqual(go["driver"], chief.LANGUAGES["go"]["driver"])
        self.assertEqual((go["cwd"], go["name"]), ("go", "go"))
        self.assertEqual(json.dumps(chief.LANGUAGES, sort_keys=True), before)


@unittest.skipUnless(shutil.which("go"), "go not installed")
class GoBuildTest(unittest.TestCase):
    def test_go_builds_when_git_cannot_read_the_repo(self):
        # a CI checkout owned by another user, or a .git the container cannot read: chief never needs the VCS stamp
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(chief.drivers, "_built", set()):
            root = Path(tmp)
            (root / ".git").mkdir()
            (root / "go.mod").write_text("module m\n\ngo 1.21\n")
            (root / "main.go").write_text("package main\n\nfunc main() {}\n")
            chief.build(root, {}, {**chief.LANGUAGES["go"], "name": "go"})


class EntryPointTest(unittest.TestCase):
    def test_entry_point_runs_from_any_cwd(self):
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "chief"), "--version"],
                           cwd=tempfile.gettempdir(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith(f"chief {chief.__version__}"), r.stdout)


class GenTest(unittest.TestCase):
    def test_deterministic_for_a_seed(self):
        spec = {"list": {"int": [-5, 5]}, "max": 6}
        a = [chief.gen(spec, random.Random("1:f")) for _ in range(50)]
        b = [chief.gen(spec, random.Random("1:f")) for _ in range(50)]
        self.assertEqual(a, b)

    def test_edges_show_up_and_bounds_hold(self):
        r = random.Random(7)
        ints = [chief.gen({"int": [-3, 900]}, r) for _ in range(400)]
        self.assertTrue({-3, 900, 0} <= set(ints))
        self.assertTrue(all(-3 <= i <= 900 for i in ints))
        strs = [chief.gen({"str": {"chars": "unicode", "max": 4}}, r) for _ in range(400)]
        self.assertIn("", strs)
        self.assertTrue(any(ord(ch) > 127 for s in strs for ch in s))
        floats = [chief.gen({"float": [0, 1]}, r) for _ in range(200)]
        self.assertTrue(all(0.0 <= f <= 1.0 for f in floats))

    def test_record_and_enum_shapes(self):
        r = random.Random(1)
        v = chief.gen({"record": {"sku": {"enum": ["a", "b"]}, "qty": {"int": [1, 2]}}}, r)
        self.assertEqual(set(v), {"sku", "qty"})

    def test_todo_spec_refuses(self):
        with self.assertRaises(chief.ChiefError):
            chief.gen_calls({"name": "u", "api": {"f": {"args": ["TODO"]}}})


class CompareTest(unittest.TestCase):
    def test_numbers(self):
        self.assertTrue(chief.same(3, 3.0, 0, 0))
        self.assertFalse(chief.same(True, 1, 0, 0))
        self.assertTrue(chief.same(float("nan"), float("nan"), 0, 0))
        self.assertFalse(chief.same(0.1 + 0.2, 0.3, 0, 0))
        self.assertTrue(chief.same(0.1 + 0.2, 0.3, 1e-9, 0))
        self.assertTrue(chief.same(chief.norm({"$int": str(2**80)}), 2**80, 0, 0))

    def test_errors(self):
        call = {"fn": "f", "args": []}
        self.assertTrue(chief.same_answer(call, {"err": "ValueError"}, {"err": "ValueError"}, {}))
        self.assertFalse(chief.same_answer(call, {"err": "ValueError"}, {"err": "KeyError"}, {}))
        self.assertTrue(chief.same_answer(call, {"err": "ValueError"}, {"err": "KeyError"}, {"errors": "any"}))
        self.assertFalse(chief.same_answer(call, {"err": "ValueError"}, {"ok": None}, {}))

    def test_lone_surrogates_compare_as_replacement_only_when_declared(self):
        call = {"new": "Buf", "ops": [["slice", []], ["text", []]]}
        want = {"ok": [{"ok": "a\ud83d"}, {"ok": "\ude00b😀"}]}
        got = {"ok": [{"ok": "a�"}, {"ok": "�b😀"}]}
        self.assertFalse(chief.same_answer(call, want, got, {}))
        self.assertTrue(chief.same_answer(call, want, got, {"lone_surrogates": "replace"}))
        self.assertFalse(chief.same_answer(call, want, {"ok": [{"ok": "a�"}, {"ok": "�b�"}]},
                                           {"lone_surrogates": "replace"}))

    def test_reports_show_invisible_characters(self):
        self.assertEqual(chief.short(["a\ufeffb", "é 中"]), '["a\\ufeffb", "é 中"]')

    def test_scenarios_compare_per_step(self):
        call = {"new": "C", "args": [], "ops": [["a", []], ["b", []]]}
        want = {"ok": [{"ok": 1}, {"err": "ValueError"}]}
        self.assertTrue(chief.same_answer(call, want, {"ok": [{"ok": 1.0}, {"err": "ValueError"}]}, {}))
        self.assertFalse(chief.same_answer(call, want, {"ok": [{"ok": 1}]}, {}))


class PythonDriverTest(unittest.TestCase):
    def test_encoding_errors_and_scenarios(self):
        with tempfile.TemporaryDirectory() as d:
            mod = Path(d) / "m.py"
            mod.write_text(textwrap.dedent('''
                from decimal import Decimal
                def big(): return 2**70
                def odd(): return [float("nan"), float("-inf"), Decimal("1.50"), {3, 1}, (1, 2), b"hi"]
                def boom(): raise KeyError("x")
                def noisy():
                    print("this must not reach stdout")
                    return 1
                class Acc:
                    def __init__(self): self.t = 0
                    def add(self, k):
                        if k < 0: raise ValueError
                        self.t += k
                        return self.t
            '''))
            calls = [{"fn": "big"}, {"fn": "odd"}, {"fn": "boom"}, {"fn": "noisy"}, {"fn": "nope"},
                     {"new": "Acc", "args": [], "ops": [["add", [2]], ["add", [-1]], ["add", [3]]]}]
            proc = subprocess.run([sys.executable, str(ROOT / "drivers" / "python_driver.py"), str(mod)],
                                  input="".join(json.dumps(c) + "\n" for c in calls), capture_output=True, text=True)
            rows = [json.loads(line) for line in proc.stdout.splitlines()]
            self.assertEqual(rows[0], {"ok": {"$int": str(2**70)}})
            self.assertEqual(rows[1]["ok"], [{"$float": "nan"}, {"$float": "-inf"}, {"$dec": "1.50"},
                                             [1, 3], [1, 2], {"$bytes": "aGk="}])
            self.assertEqual(rows[2], {"err": "KeyError"})
            self.assertEqual(rows[3], {"ok": 1})
            self.assertEqual(rows[4], {"err": "chief:missing:nope"})
            self.assertEqual(rows[5], {"ok": [{"ok": 2}, {"err": "ValueError"}, {"ok": 5}]})
            self.assertIn("$elapsed_ns", rows[6])
            self.assertFalse((Path(d) / "__pycache__").exists(), "the driver must not litter the team's folder")

    def test_module_named_like_stdlib(self):
        with tempfile.TemporaryDirectory() as d:
            mod = Path(d) / "random.py"
            mod.write_text("import json\ndef dump(x): return json.dumps(x)\n")
            proc = subprocess.run([sys.executable, str(ROOT / "drivers" / "python_driver.py"), str(mod)],
                                  input='{"fn": "dump", "args": [[1]]}\n', capture_output=True, text=True)
            self.assertEqual(json.loads(proc.stdout.splitlines()[0]), {"ok": "[1]"}, proc.stderr)

    def test_module_inside_a_package_keeps_its_imports(self):
        # A file in a package uses relative and absolute package imports; no PYTHONPATH needed.
        with tempfile.TemporaryDirectory() as d:
            pkg = Path(d) / "app" / "core"
            pkg.mkdir(parents=True)
            (pkg.parent / "__init__.py").write_text("")
            (pkg / "__init__.py").write_text("")
            (pkg / "helper.py").write_text("BASE = 10\n")
            mod = pkg / "lang.py"
            mod.write_text("from .helper import BASE\nfrom app.core.helper import BASE as B2\n\n"
                           "def f(x: int) -> int:\n    return x + BASE + B2\n")
            driver = [sys.executable, str(ROOT / "drivers" / "python_driver.py"), str(mod)]
            proc = subprocess.run(driver, input='{"fn": "f", "args": [1]}\n', capture_output=True, text=True, cwd="/")
            self.assertEqual(json.loads(proc.stdout.splitlines()[0]), {"ok": 21}, proc.stderr)
            listed = subprocess.run(driver, capture_output=True, text=True, cwd="/", env={**os.environ, "CHIEF_MODE": "list"})
            self.assertEqual(list(json.loads(listed.stdout)["functions"]), ["f"], listed.stderr)

    def test_listing_infers_specs_from_hints(self):
        with tempfile.TemporaryDirectory() as d:
            mod = Path(d) / "m.py"
            mod.write_text(PY_SOURCE)
            proc = subprocess.run([sys.executable, str(ROOT / "drivers" / "python_driver.py"), str(mod)],
                                  env={**os.environ, "CHIEF_MODE": "list"}, capture_output=True, text=True)
            listing = json.loads(proc.stdout)
            self.assertEqual([p["spec"] for p in listing["functions"]["split"]], [{"int": [-1000, 1000]}] * 2)
            self.assertIn("add", listing["classes"]["Counter"]["methods"])


@unittest.skipUnless(HAS_NODE, "node not installed")
class NodeDriverTest(unittest.TestCase):
    def test_typescript_module(self):
        with tempfile.TemporaryDirectory() as d:
            mod = Path(d) / "m.ts"
            mod.write_text(textwrap.dedent('''
                export function units(s: string): number { return s.length; }
                export function big(): bigint { return 2n ** 70n; }
                export class Bad extends Error {}
                export function fail(): never { throw new Bad(); }
                export class Acc { t = 0; add(k: number): number { console.log("noise"); return (this.t += k); } }
            '''))
            calls = [{"fn": "units", "args": ["😀"]}, {"fn": "big"}, {"fn": "fail"},
                     {"new": "Acc", "args": [], "ops": [["add", [2]], ["add", [3]]]}]
            proc = subprocess.run(["node", str(ROOT / "drivers" / "node_driver.mjs"), str(mod)],
                                  input="".join(json.dumps(c) + "\n" for c in calls), capture_output=True, text=True)
            rows = [json.loads(line) for line in proc.stdout.splitlines()]
            self.assertEqual(rows[:4], [{"ok": 2}, {"ok": {"$int": str(2**70)}}, {"err": "Bad"},
                                        {"ok": [{"ok": 2}, {"ok": 5}]}])


class DriverLimitTest(unittest.TestCase):
    """Two sides that both fail to encode a value would match; a driver limit is never recorded behavior."""

    def setUp(self):
        WorkflowTest.setUp(self)

    def tearDown(self):
        self.dir.cleanup()

    def chief(self, *args):
        return run(list(args), self.repo)

    def test_a_value_chief_cannot_record_keeps_the_gate_red(self):
        (self.repo / "py/graph.py").write_text("def build(n: int):\n    return (i for i in range(n))\n")
        (self.repo / "js/graph.mjs").write_text("export const build = (n) => () => n;\n")
        self.chief("init", "--canonical", "javascript", "--sources", "py")
        code, out = self.chief("add", "py/graph.py", "--target", "js/graph.mjs")
        self.assertEqual(code, 0, out)
        code, out = self.chief("record", "graph")
        self.assertEqual(code, 0, out)
        self.assertIn("chief:unencodable:generator", out)
        code, out = self.chief("status")
        self.assertEqual(code, 1, out)
        self.assertIn("graph: ", out)
        self.assertIn("driver limits, e.g. build -> chief:unencodable:generator", out)

    def test_drivers_answer_too_large_instead_of_sending_a_huge_answer(self):
        # intcomma(200000, 1000000000) from humanize asks for a billion decimals; one answer must not sink the run
        calls = [{"fn": "pad", "args": [3]}, {"fn": "pad", "args": [2_000_000]}, {"fn": "boom", "args": []}]
        want = [{"ok": "xxx"}, {"err": "chief:too-large"}, {"err": "chief:too-large"}]
        drivers = [("py", "def pad(n):\n    return 'x' * n\ndef boom():\n    raise MemoryError\n",
                    [sys.executable, str(ROOT / "drivers/python_driver.py")])]
        if HAS_NODE:
            drivers.append(("mjs", "export const pad = (n) => 'x'.repeat(n);\n"
                                   "export const boom = () => 'x'.repeat(2 ** 31);\n",
                            ["node", str(ROOT / "drivers/node_driver.mjs")]))
        for ext, code, cmd in drivers:
            mod = self.repo / f"big.{ext}"
            mod.write_text(code)
            proc = subprocess.run(cmd + [str(mod)], input="".join(json.dumps(c) + "\n" for c in calls),
                                  capture_output=True, text=True, check=True)
            self.assertEqual([json.loads(x) for x in proc.stdout.splitlines()][:-1], want, ext)

    def test_chief_reads_any_drivers_huge_answer_as_too_large(self):
        # an agent-written driver with no size check of its own
        (self.repo / "loud.py").write_text("import json\nprint(json.dumps({'ok': 'x' * 2_000_000}))\n")
        cfg = {"languages": {"python": {"name": "python", "ext": [".py"], "driver": f"{sys.executable} {{root}}/loud.py"}}}
        results, _ = chief.run_driver(self.repo, cfg, self.repo / "py/money.py", "money", [{"fn": "f", "args": []}])
        self.assertEqual(results, [{"err": "chief:too-large"}])

    def test_inputs_whose_answers_are_too_large_are_left_out_and_named(self):
        (self.repo / "py/pad.py").write_text("def pad(n: int, fill: str):\n    return fill * n\n")
        self.chief("init", "--canonical", "javascript", "--sources", "py")
        self.assertEqual(self.chief("add", "py/pad.py", "--target", "js/pad.mjs")[0], 0)
        inputs = self.repo / ".chief/units/pad/inputs.jsonl"
        inputs.write_text('{"fn": "pad", "args": [3, "ab"]}\n{"fn": "pad", "args": [2000000, "ab"]}\n')
        code, out = self.chief("record", "pad")
        self.assertEqual(code, 0, out)
        self.assertIn("left out 1 input whose answer passes 1 MB, e.g. pad[2000000, \"ab\"]", out)
        header, cases = chief.load_cases(self.repo, "pad")
        self.assertNotIn([2000000, "ab"], [c["call"]["args"] for c in cases])
        self.assertIn({"fn": "pad", "args": [2000000, "ab"]}, header["too_large"])
        _, out = self.chief("status")
        self.assertNotIn("not recorded yet", out)
        self.assertNotIn("driver limits", out)

    def test_recorded_code_never_sees_inherited_cloud_credentials(self):
        (self.repo / "py/creds.py").write_text(
            "import os\ndef creds(n: int):\n"
            "    return [os.environ.get(k) for k in ('AWS_SECRET_ACCESS_KEY', 'GOOGLE_APPLICATION_CREDENTIALS',"
            " 'AZURE_CLIENT_SECRET', 'AWS_CONFIG_FILE', 'CHIEF_KEEPS_THIS')]\n")
        self.chief("init", "--canonical", "javascript", "--sources", "py")
        self.assertEqual(self.chief("add", "py/creds.py", "--target", "js/creds.mjs")[0], 0)
        leak = {"AWS_SECRET_ACCESS_KEY": "s3cret", "GOOGLE_APPLICATION_CREDENTIALS": "/k.json",
                "AZURE_CLIENT_SECRET": "az", "CHIEF_KEEPS_THIS": "yes"}
        with mock.patch.dict(os.environ, leak):
            code, out = self.chief("record", "creds")
        self.assertEqual(code, 0, out)
        _, cases = chief.load_cases(self.repo, "creds")
        self.assertEqual(cases[0]["expect"], {"ok": [None, None, None, os.devnull, "yes"]})

    def test_recorded_answers_do_not_depend_on_the_laptops_time_zone(self):
        # A teammate in Chicago records; CI in UTC checks. Both must see the same clock.
        (self.repo / "py/clock.py").write_text("import time\ndef hour(n: int):\n    return time.localtime(n).tm_hour\n")
        self.chief("init", "--canonical", "javascript", "--sources", "py")
        self.assertEqual(self.chief("add", "py/clock.py", "--target", "js/clock.mjs")[0], 0)
        with mock.patch.dict(os.environ, {"TZ": "EST+5"}):  # POSIX form, needs no tz database
            code, out = self.chief("record", "clock")
        self.assertEqual(code, 0, out)
        _, cases = chief.load_cases(self.repo, "clock")
        ok = [c for c in cases if "ok" in c["expect"]]
        self.assertTrue(ok, cases)
        self.assertEqual([c["expect"]["ok"] for c in ok], [time.gmtime(c["call"]["args"][0]).tm_hour for c in ok])
        self.assertEqual(chief.core.code_env(keep_cloud=True)["TZ"], "UTC")  # the team's tests and builds too


@unittest.skipUnless(HAS_NODE, "node not installed")
class WorkflowTest(unittest.TestCase):
    """A Python team's module, carried into a JavaScript-canonical repo end to end."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.dir.name)
        (self.repo / "py").mkdir()
        (self.repo / "js").mkdir()
        (self.repo / "py" / "money.py").write_text(PY_SOURCE)
        (self.repo / "js" / "money.mjs").write_text(JS_TARGET)

    def tearDown(self):
        self.dir.cleanup()

    def chief(self, *args):
        return run(list(args), self.repo)

    def bring_in(self):
        self.assertEqual(self.chief("init", "--canonical", "javascript", "--sources", "py")[0], 0)
        code, out = self.chief("add", "py/money.py", "--target", "js/money.mjs")
        self.assertEqual(code, 0, out)
        unit_path = self.repo / ".chief/units/money/unit.json"
        unit = json.loads(unit_path.read_text())
        unit["api"]["split"]["args"] = [{"int": [-50, 50]}, {"int": [-2, 6]}]
        unit_path.write_text(json.dumps(unit))
        code, out = self.chief("record", "money")
        self.assertEqual(code, 0, out)
        return out

    def test_unicode_line_separators_stay_inside_json_lines(self):
        # Hand-written inputs and Node's JSON.stringify keep U+0085 and U+2028 raw; neither ends a JSON line.
        (self.repo / "py/sep.py").write_text('def tag(s: str) -> str:\n    return s + "\\u2028\\u0085"\n')
        (self.repo / "js/sep.mjs").write_text('export const tag = (s) => s + "\\u2028\\u0085";\n')
        self.chief("init", "--canonical", "javascript", "--sources", "py")
        code, out = self.chief("add", "py/sep.py", "--target", "js/sep.mjs")
        self.assertEqual(code, 0, out)
        unit_dir = self.repo / ".chief/units/sep"
        (unit_dir / "inputs.jsonl").write_text('{"fn": "tag", "args": ["a\u0085b c"]}\n', encoding="utf-8")
        code, out = self.chief("record", "sep")
        self.assertEqual(code, 0, out)
        code, out = self.chief("verify", "sep")
        self.assertEqual(code, 0, out)

    def test_round_trip_and_every_way_the_gate_goes_red(self):
        out = self.bring_in()
        self.assertIn("split:", out)
        code, out = self.chief("status")
        self.assertEqual(code, 1)
        self.assertIn("chief verify money", out)
        code, out = self.chief("verify", "money")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.chief("status")[0], 0)
        code, out = self.chief("gate")
        self.assertEqual(code, 0, out)

        # 1. A wrong translation (truncating division) fails verify and gate.
        target = self.repo / "js/money.mjs"
        target.write_text(JS_TARGET.replace("Math.floor(total / parts)", "Math.trunc(total / parts)"))
        code, out = self.chief("verify", "money")
        self.assertEqual(code, 1)
        self.assertIn("cases differ", out)
        self.assertEqual(self.chief("gate")[0], 1)
        target.write_text(JS_TARGET)

        # 2. Hand-edited expectations fail the gate's integrity re-run.
        cases_path = self.repo / ".chief/units/money/cases.jsonl"
        clean = cases_path.read_text()
        rows = [json.loads(line) for line in clean.splitlines()]
        rows[1]["expect"] = {"ok": [999]}
        cases_path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        code, out = self.chief("gate")
        self.assertEqual(code, 1)
        self.assertIn("never by hand", out)
        cases_path.write_text(clean)

        # 3. A source edit makes the cases stale until re-recorded.
        src = self.repo / "py/money.py"
        src.write_text(PY_SOURCE.replace("self.n += k", "self.n += 2 * k"))
        code, out = self.chief("status")
        self.assertIn("changed since its cases were recorded", out)
        self.chief("record", "money")
        code, out = self.chief("verify", "money")
        self.assertEqual(code, 1, "old translation must not pass the new behavior")
        src.write_text(PY_SOURCE)
        self.chief("record", "money")
        self.assertEqual(self.chief("verify", "money")[0], 0)

        # 4. New source code with no unit is pending until translated or exempted.
        (self.repo / "py/extra.py").write_text("def f(x): return x\n")
        code, out = self.chief("status")
        self.assertIn("py/extra.py: python code with no translation unit", out)
        cfg_path = self.repo / ".chief/config.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["exempt"] = {"py/extra.py": "uses numpy; runs natively"}
        cfg_path.write_text(json.dumps(cfg))
        code, out = self.chief("status")
        self.assertEqual(code, 1, "an exemption nobody approved must not turn status green")
        self.assertIn("py/extra.py: exemption not approved by a person (uses numpy; runs natively)", out)
        self.assertIn("chief exempt py/extra.py --approve", out)
        code, out = self.chief("exempt", "py/extra.py", "--approve")
        self.assertEqual(code, 0, out)
        entry = json.loads(cfg_path.read_text())["exempt"]["py/extra.py"]
        self.assertEqual(entry["why"], "uses numpy; runs natively")
        self.assertTrue(entry["approved_by"])
        self.assertEqual(self.chief("status")[0], 0)

        # 5. Failing canonical tests: a port must not rewrite another team's code or tests to turn the gate green.
        cfg = json.loads(cfg_path.read_text())
        cfg.setdefault("languages", {}).setdefault("javascript", {})["test"] = "exit 1"
        cfg_path.write_text(json.dumps(cfg))
        code, out = self.chief("gate")
        self.assertEqual(code, 1, out)
        self.assertIn("javascript tests failed", out)
        self.assertIn("leave that code and its tests alone", out)

    def test_exempt_proposes_without_approving(self):
        self.bring_in()
        (self.repo / "py/extra.py").write_text("def f(x): return x\n")
        code, out = self.chief("exempt", "py/extra.py", "--why", "runs natively")
        self.assertEqual(code, 0, out)
        cfg = json.loads((self.repo / ".chief/config.json").read_text())
        self.assertEqual(cfg["exempt"]["py/extra.py"], "runs natively")
        code, out = self.chief("status")
        self.assertEqual(code, 1)
        self.assertIn("exemption not approved by a person", out)
        self.assertEqual(self.chief("exempt", "py/nope.py", "--approve")[0], 2, "approving an unknown entry is an error")

    def test_hooks(self):
        self.bring_in()

        def hook(event, payload):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), unittest.mock.patch("sys.stdin", io.StringIO(json.dumps(payload))):
                self.assertEqual(chief.main(["hook", event]), 0)
            return json.loads(out.getvalue()) if out.getvalue().strip() else None

        ctx = lambda o: o["hookSpecificOutput"]["additionalContext"]  # noqa: E731
        edit = lambda rel: {"tool_name": "Edit", "tool_input": {"file_path": str(self.repo / rel)}, "cwd": str(self.repo)}  # noqa: E731
        self.assertIn("chief verify money", ctx(hook("post-edit", edit("js/money.mjs"))))
        self.assertIn("stale", ctx(hook("post-edit", edit("py/money.py"))))
        (self.repo / "py/new.py").write_text("x = 1\n")
        self.assertIn("no javascript translation", ctx(hook("post-edit", edit("py/new.py"))))
        self.assertIsNone(hook("post-edit", {"tool_input": {"file_path": "/elsewhere/x.py"}, "cwd": "/"}))

        blocked = hook("stop", {"cwd": str(self.repo), "stop_hook_active": False})
        self.assertEqual(blocked["decision"], "block")
        self.assertIsNone(hook("stop", {"cwd": str(self.repo), "stop_hook_active": True}))
        self.assertIn("javascript is the canonical", ctx(hook("session", {"cwd": str(self.repo)})))
        self.assertIn("leave that code and its tests alone", ctx(hook("session", {"cwd": str(self.repo)})))


@unittest.skipUnless(HAS_NODE, "node not installed")
class RatchetGateTest(unittest.TestCase):
    """One of two planned units migrated: the gate stays green and reports progress."""

    setUp, tearDown, chief = WorkflowTest.setUp, WorkflowTest.tearDown, WorkflowTest.chief

    def test_with_plan_planned_files_do_not_fail(self):
        (self.repo / "py" / "other.py").write_text("def f(x): return x\n")
        self.assertEqual(self.chief("init", "--canonical", "javascript", "--sources", "py")[0], 0)
        code, out = self.chief("plan", "--apply")
        self.assertEqual(code, 0, out)
        shutil.rmtree(self.repo / ".chief/units/other")
        unit_path = self.repo / ".chief/units/money/unit.json"
        unit = json.loads(unit_path.read_text())
        unit["target"] = "js/money.mjs"
        unit["api"]["split"]["args"] = [{"int": [-50, 50]}, {"int": [-2, 6]}]
        unit_path.write_text(json.dumps(unit))
        self.assertEqual(self.chief("record", "money")[0], 0)
        self.assertEqual(self.chief("verify", "money")[0], 0)
        code, out = self.chief("status")
        self.assertEqual(code, 0, out)
        self.assertIn("progress: 1/2 units migrated", out)
        code, out = self.chief("gate")
        self.assertEqual(code, 0, out)
        self.assertIn("progress: 1/2 units migrated", out)
        self.assertEqual(chief.planned(self.repo, chief.load_config(self.repo)), ["py/other.py"])

    def test_progress_counts_exempt_units(self):
        (self.repo / "py" / "other.py").write_text("def f(x): return x\n")
        self.assertEqual(self.chief("init", "--canonical", "javascript", "--sources", "py")[0], 0)
        cfg_path = self.repo / ".chief/config.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["exempt"] = {"py/other.py": {"why": "runs natively", "approved_by": "Dana"}}
        cfg_path.write_text(json.dumps(cfg))
        code, out = self.chief("plan")
        self.assertEqual(code, 0, out)
        code, out = self.chief("status")
        self.assertIn("progress: 0/1 units migrated, 1 exempt", out)

    def test_hand_exempted_plan_unit_needs_approval(self):
        (self.repo / "py" / "other.py").write_text("def f(x): return x\n")
        self.assertEqual(self.chief("init", "--canonical", "javascript", "--sources", "py")[0], 0)
        self.assertEqual(self.chief("plan")[0], 0)
        plan_path = self.repo / ".chief/plan.json"
        p = json.loads(plan_path.read_text())
        for u in p["units"]:
            if u["files"] == ["py/other.py"]:
                u.update(status="exempt", why="too hard", keep=True)
        plan_path.write_text(json.dumps(p))
        code, out = self.chief("status")
        self.assertEqual(code, 1, out)
        self.assertIn("other: exempt in .chief/plan.json without a person's approval", out)


import unittest.mock  # noqa: E402  (used in WorkflowTest.test_hooks)

if __name__ == "__main__":
    unittest.main()
