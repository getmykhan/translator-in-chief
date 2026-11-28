"""Tests for bin/chief and the bundled drivers. Run: python3 -m unittest discover tests"""
from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("chief", str(ROOT / "bin" / "chief"))
spec = importlib.util.spec_from_loader("chief", loader)
chief = importlib.util.module_from_spec(spec)
loader.exec_module(chief)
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
        self.assertEqual(self.chief("status")[0], 0)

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


import unittest.mock  # noqa: E402  (used in WorkflowTest.test_hooks)

if __name__ == "__main__":
    unittest.main()
