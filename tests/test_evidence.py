"""A changed source needs an input that shows the change. chief runs the version the last recording came from (found
in git by its hash) on the same inputs; when none answers differently, a port that never picked up the change would
still pass, so the gate fails until an input shows it or someone says the behavior did not change (--same)."""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest

from test_finalwave import Repo

from chieflib import core

SRC = "def f(x: int) -> int:\n    return x + 1\n"
HIDDEN = "def f(x: int) -> int:\n    return x + 1 if x < 50 else x + 2\n"  # differs only past the spec's range
REFACTOR = "def f(x: int) -> int:\n    return 1 + x\n"
VISIBLE = "def f(x: int) -> int:\n    return x + 2\n"
UNSHOWN = "no recorded input answers differently"


@unittest.skipUnless(shutil.which("git"), "git not installed")
class EvidenceTest(Repo):
    canonical = "python"

    def setUp(self):
        self.root, _ = self.repo({"py/a.py": SRC, "port/a.py": SRC})
        d = core.unit_dir(self.root, "a")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"source": "py/a.py", "target": "port/a.py",
                                                 "api": {"f": {"args": [{"int": [0, 9]}]}}}))
        for step in ("record", "verify"):
            self.assertEqual(self.chief(self.root, step, "a").returncode, 0)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "port")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def change(self, text, *flags):
        (self.root / "py/a.py").write_text(text)
        out = self.chief(self.root, "record", "a", *flags)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        return out.stdout

    def gate(self):
        return self.chief(self.root, "gate").stdout

    def test_a_change_no_input_shows_fails_the_gate(self):
        self.change(HIDDEN)
        self.assertIn(f"a: py/a.py changed, but {UNSHOWN}", self.gate())

    def test_an_input_that_shows_it_clears_it(self):
        self.change(HIDDEN)
        (core.unit_dir(self.root, "a") / "inputs.jsonl").write_text('{"fn": "f", "args": [60]}\n')
        out = self.chief(self.root, "record", "a").stdout
        self.assertIn("1 input answers differently from the version recorded before, e.g. f[60]", out)
        self.assertNotIn(UNSHOWN, self.gate())

    def test_same_says_behavior_did_not_change(self):
        self.change(REFACTOR)
        self.assertIn(UNSHOWN, self.gate())
        self.change(REFACTOR, "--same")
        self.assertNotIn(UNSHOWN, self.gate())

    def test_the_gate_names_a_unit_recorded_with_same_until_its_source_changes_again(self):
        self.change(REFACTOR, "--same")
        self.chief(self.root, "verify", "a")
        out = self.gate()
        self.assertIn("pass: a (10 cases; behavior declared unchanged with --same)", out)
        self.chief(self.root, "record", "a")  # same source: the note stays
        self.assertIn("--same", self.gate())
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "refactor")
        self.change(VISIBLE)
        self.chief(self.root, "verify", "a")
        self.assertNotIn("--same", self.gate())

    def test_a_change_the_inputs_show_needs_nothing_more(self):
        out = self.change(VISIBLE)
        self.assertIn("answer differently from the version recorded before", out)
        self.assertNotIn(UNSHOWN, self.gate())

    def test_a_recorded_version_git_never_saw_skips_the_check(self):
        self.change(VISIBLE)  # recorded, not committed
        out = self.change(HIDDEN.replace("x + 2", "x + 3"))
        self.assertIn("not in git", out)
        self.assertNotIn(UNSHOWN, self.gate())

    def test_the_check_leaves_the_working_tree_alone(self):
        self.change(HIDDEN)
        self.assertEqual((self.root / "py/a.py").read_text(), HIDDEN)
        self.assertEqual(subprocess.run(["git", "status", "--porcelain", "--", "py", "port"], cwd=self.root,
                                        capture_output=True, text=True).stdout.split(), ["M", "py/a.py"])
