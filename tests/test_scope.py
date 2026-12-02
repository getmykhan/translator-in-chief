"""`sources` tells `chief plan` where to look; it does not shrink what the gate checks. Source-language code outside it
fails until a person signs an exemption, so narrowing `sources` cannot waive a file nobody approved."""
from __future__ import annotations

import shutil
import subprocess
import unittest

from test_finalwave import Repo

from chieflib import gate

SRC = "def f(x: int) -> int:\n    return x + 1\n"
SIGNED = {"why": "the CLI stays in Python", "approved_by": "Dev", "approved_on": "2026-12-01"}


class ScopeTest(Repo):
    def outside(self, root, cfg, rel):
        return [p for p in gate.pending(root, cfg) if p.startswith(rel + ":")]

    def test_code_outside_sources_fails_the_gate(self):
        root, cfg = self.repo({"py/a.py": SRC, "bin/cli.py": SRC})
        self.migrate(root, "a", "py/a.py", "js/a.js")
        [problem] = self.outside(root, cfg, "bin/cli.py")
        self.assertIn("outside `sources`", problem)
        self.assertIn("chief exempt bin/cli.py --why", problem)

    def test_a_signed_exemption_clears_it(self):
        root, cfg = self.repo({"py/a.py": SRC, "bin/cli.py": SRC}, exempt={"bin/*": SIGNED})
        self.assertEqual(self.outside(root, cfg, "bin/cli.py"), [])

    def test_chiefs_own_rules_cover_tests_and_vendored_code(self):
        root, cfg = self.repo({"py/a.py": SRC, "test/a_check.py": SRC, "vendor/lib.py": SRC, "tool_test.py": SRC})
        for rel in ("test/a_check.py", "vendor/lib.py", "tool_test.py"):
            self.assertEqual(self.outside(root, cfg, rel), [], rel)

    def test_canonical_code_and_other_files_outside_sources_pass(self):
        root, cfg = self.repo({"py/a.py": SRC, "web/app.js": "export const x = 1;\n", "notes.txt": "hi\n"})
        self.assertEqual(self.outside(root, cfg, "web/app.js") + self.outside(root, cfg, "notes.txt"), [])

    def test_gate_names_the_file_after_sources_shrink(self):
        root, _ = self.repo({"py/one/a.py": SRC, "py/two/b.py": SRC}, sources=["py/one"])
        out = self.chief(root, "gate")
        self.assertEqual(out.returncode, 1)
        self.assertIn("py/two/b.py: python code outside `sources`", out.stdout)

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_files_git_ignores_stay_out(self):
        root, cfg = self.repo({"py/a.py": SRC, "env/lib/site.py": SRC, ".gitignore": "env/\n"})
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        self.assertEqual(self.outside(root, cfg, "env/lib/site.py"), [])
