"""A function or command whose every recorded case fails never runs its success path, so a port that breaks it
would pass: the gate fails until an input succeeds or a person approves skipping it."""
from __future__ import annotations

import json
import shutil
import unittest

from test_finalwave import Repo

from chieflib import core, gate
from chieflib.kinds import command, module

RAISES = "def f(x):\n    raise ValueError(x)\n\n\ndef g(x):\n    return x + 1\n"


class SuccessPathTest(Repo):
    def test_names_whose_every_case_fails(self):
        cases = [{"call": {"fn": "f", "args": [1]}, "expect": {"err": "ValueError"}},
                 {"call": {"fn": "f", "args": [2]}, "expect": {"err": "KeyError"}},
                 {"call": {"fn": "g", "args": [1]}, "expect": {"err": "ValueError"}},
                 {"call": {"fn": "g", "args": [2]}, "expect": {"ok": 3}}]
        self.assertEqual(gate.never_succeed(module, cases), ["f"])
        run = lambda code: {"ok": {"exit": code, "stdout": "", "files": {}, "tables": {}}}  # noqa: E731
        self.assertEqual(gate.never_succeed(command, [{"call": {"args": []}, "expect": run(1)},
                                                     {"call": {"args": ["x"]}, "expect": run(2)}]), ["command"])
        self.assertEqual(gate.never_succeed(command, [{"call": {"args": []}, "expect": run(1)},
                                                     {"call": {"args": ["x"]}, "expect": run(0)}]), [])

    def unit(self, root):
        (root / "py" / "a.py").write_text(RAISES)
        d = core.unit_dir(root, "a")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"source": "py/a.py", "target": "js/a.js", "compare": {"errors": "any"},
                                                 "api": {"f": {"args": [{"int": [1, 3]}]}, "g": {"args": [{"int": [1, 3]}]}}}))

    def test_record_warns_when_every_case_fails(self):
        root, cfg = self.repo({"py/a.py": RAISES})
        self.unit(root)
        out = self.chief(root, "record", "a")
        self.assertEqual(out.returncode, 0, out.stderr)
        f_line = next(line for line in out.stdout.splitlines() if line.strip().startswith("f:"))
        self.assertIn("every case fails", f_line)
        self.assertNotIn("every case fails", next(line for line in out.stdout.splitlines() if line.strip().startswith("g:")))

    def test_status_fails_until_a_case_succeeds(self):
        root, cfg = self.repo({"py/a.py": RAISES})
        self.unit(root)
        self.assertEqual(self.chief(root, "record", "a").returncode, 0)
        out = self.chief(root, "status")
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertIn("pending: a: every recorded case of f fails", out.stdout)
        self.assertIn("chief exempt a::f", out.stdout)

    def test_an_approved_skip_clears_it(self):
        root, cfg = self.repo({"py/a.py": RAISES})
        self.unit(root)
        self.assertEqual(self.chief(root, "record", "a").returncode, 0)
        path = core.unit_dir(root, "a") / "unit.json"
        unit = json.loads(path.read_text())
        unit["skip"] = {"f": {"why": "raises by design", "approved_by": "Dana", "approved_on": "2026-12-01"}}
        path.write_text(json.dumps(unit))
        self.assertNotIn("every recorded case", self.chief(root, "status").stdout)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_gate_fails_until_a_case_succeeds(self):
        root, cfg = self.repo({"py/a.py": RAISES, "js/a.js": "export function f(x) { throw new Error(String(x)); }\n"
                                                              "export function g(x) { return x + 1; }\n"})
        self.unit(root)
        self.assertEqual(self.chief(root, "record", "a").returncode, 0)
        self.assertEqual(self.chief(root, "verify", "a").returncode, 0)
        out = self.chief(root, "gate")
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("FAIL a: every recorded case of f fails", out.stdout)

if __name__ == "__main__":
    unittest.main()
