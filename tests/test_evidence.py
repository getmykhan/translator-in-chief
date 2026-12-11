"""A changed source needs an input that shows the change. chief runs the version the last recording came from (found
in git by its hash) on the same inputs; when none answers differently, a port that never picked up the change would
still pass. chief then tries calls one value away from the recorded ones; if none answers differently either, the
gate fails until an input shows the change or someone says the behavior did not change (--same)."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_finalwave import Repo

from chieflib import core, specs

SRC = "def f(x: int) -> int:\n    return x + 1\n"
HIDDEN = "def f(x: int) -> int:\n    return x + 1 if x < 50 else x + 2\n"  # differs only past the spec's range
UNREACHABLE = "def f(x: int) -> int:\n    return x + 1 if x * x != 1369 else 0\n"  # differs at 37 alone
REFACTOR = "def f(x: int) -> int:\n    return 1 + x\n"
VISIBLE = "def f(x: int) -> int:\n    return x + 2\n"
COMMENTED = "# adds one\ndef f(x: int) -> int:\n\n    return x + 1  # the same sum\n"
DOCSTRING = 'def f(x: int) -> int:\n    """Adds one."""\n    return x + 1\n'
UNSHOWN = "no recorded input answers differently"


class CodeOnlyTest(unittest.TestCase):
    """Comments, blank lines and line-end spaces drop out; strings and everything else stay as written."""

    def same(self, lang, a, b):
        syntax = core.LANGUAGES[lang]["syntax"]
        x, y = core.code_only(a, syntax), core.code_only(b, syntax)
        return x is not None and x == y

    def test_python_comments_and_blank_lines_drop(self):
        self.assertTrue(self.same("python", "x = 1\ny = 2\n", "# set x\nx = 1  # one\n\n\ny = 2\n"))

    def test_a_hash_inside_a_string_is_text(self):
        self.assertFalse(self.same("python", 'x = "a#b"\n', 'x = "a#c"\n'))

    def test_a_long_string_stays_as_written(self):
        self.assertFalse(self.same("python", 'x = """a\n\n# b\n"""\n', 'x = """a\n# b\n"""\n'))
        self.assertFalse(self.same("python", 'x = """a  \n"""\n', 'x = """a\n"""\n'))

    def test_indentation_is_code(self):
        self.assertFalse(self.same("python", "if a:\n    b()\nc()\n", "if a:\n    b()\n    c()\n"))

    def test_javascript_comments_drop(self):
        self.assertTrue(self.same("javascript", "const a = 1\n", "/** doc\n * more */\nconst a = 1 // one\n"))

    def test_slashes_inside_strings_and_templates_are_text(self):
        self.assertFalse(self.same("javascript", "u = 'http://a'\n", "u = 'http://b'\n"))
        self.assertFalse(self.same("typescript", "t = `a\n// b`\n", "t = `a\n// c`\n"))

    def test_escaped_slashes_in_a_regex_do_not_start_a_comment(self):
        self.assertFalse(self.same("javascript", "r = /a\\/\\//.test(x)\n", "r = /a\\/\\//.test(y)\n"))

    def test_text_that_does_not_read_cleanly_gives_none(self):
        js, py = core.LANGUAGES["javascript"]["syntax"], core.LANGUAGES["python"]["syntax"]
        self.assertIsNone(core.code_only("r = /[//]/.test(x)\n", js))  # read as a comment, the [ stays open
        self.assertIsNone(core.code_only("s = 'open\n", py))
        self.assertIsNone(core.code_only("/* never closed\n", js))

    def test_a_file_without_a_syntax_entry_must_match_byte_for_byte(self):
        cfg = {"languages": core.LANGUAGES}
        self.assertFalse(core.same_code(cfg, "src/a.rs", b"fn a() {}\n", b"// a\nfn a() {}\n"))
        self.assertTrue(core.same_code(cfg, "src/a.py", b"a()\n", b"# a\na()\n"))
        self.assertFalse(core.same_code(cfg, "src/a.py", None, b"a()\n"))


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
        self.change(UNREACHABLE)
        self.assertIn(f"a: py/a.py changed, but {UNSHOWN}", self.gate())

    def test_an_input_that_shows_it_clears_it(self):
        self.change(UNREACHABLE)
        (core.unit_dir(self.root, "a") / "inputs.jsonl").write_text('{"fn": "f", "args": [37]}\n')
        out = self.chief(self.root, "record", "a").stdout
        self.assertIn("1 input answers differently from the version recorded before, e.g. f[37]", out)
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

    def test_chief_finds_an_input_one_value_away(self):  # 50 is new in the source; 50 and 51 now answer differently
        out = self.change(HIDDEN)
        self.assertIn("chief found 2 new inputs that do", out)
        recorded = [json.loads(line)["call"] for line in
                    (core.unit_dir(self.root, "a") / "cases.jsonl").read_text().splitlines()[1:]]
        self.assertIn({"fn": "f", "args": [50]}, recorded)
        self.assertIn({"fn": "f", "args": [51]}, recorded)
        self.assertNotIn(UNSHOWN, self.gate())

    def test_same_does_not_cover_a_change_chief_finds(self):
        out = self.change(HIDDEN, "--same")
        self.assertIn("--same does not apply", out)
        self.chief(self.root, "verify", "a")
        self.assertNotIn("declared unchanged", self.gate())

    def test_a_comment_only_change_needs_no_evidence(self):
        out = self.change(COMMENTED)
        self.assertIn("py/a.py changed only in comments or blank lines", out)
        self.assertNotIn(UNSHOWN, self.gate())

    def test_a_new_docstring_still_needs_evidence(self):  # a program can read its own docstrings
        self.change(DOCSTRING)
        self.assertIn(UNSHOWN, self.gate())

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


@unittest.skipUnless(shutil.which("git"), "git not installed")
class ShadowTreeTest(unittest.TestCase):
    """The version recorded before runs in a copy of the repo. Files git tracks are real copies there, so a runtime
    that follows a symlink to its real path (Node does) still imports the old version; untracked folders stay links."""

    def test_tracked_files_are_copies_and_untracked_folders_are_links(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "repo"
        for rel, text in {"src/a.js": "a", "src/b.js": "new", "tools/run.mjs": "r", "node_modules/m/index.js": "m",
                          ".gitignore": "node_modules\n"}.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text)
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
        into = core.shadow_tree(root, {"src/b.js": b"old"}, Path(tmp.name) / "shadow")
        self.assertFalse((into / "tools/run.mjs").is_symlink())
        self.assertEqual((into / "tools/run.mjs").read_text(), "r")
        self.assertFalse((into / "src/a.js").is_symlink())
        self.assertEqual((into / "src/b.js").read_text(), "old")
        self.assertTrue((into / "node_modules").is_symlink())
        self.assertEqual((root / "src/b.js").read_text(), "new")


@unittest.skipUnless(shutil.which("git") and shutil.which("node"), "git or node not installed")
class NodeShadowTest(Repo):
    """A command whose script imports the source by a relative path: Node resolves the script to its real path, and
    the check must still run the version recorded before, not the source as it is now."""
    canonical = "python"
    sources = ["src"]

    def test_a_script_that_imports_the_source_shows_the_change(self):
        root, _ = self.repo({"src/a.mjs": "export const v = 1;\n",
                             "tools/dump.mjs": "import { v } from '../src/a.mjs';\nconsole.log(JSON.stringify({ v }));\n",
                             "port/a.py": "print('{\"v\": 1}')\n"})
        d = core.unit_dir(root, "dump")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"kind": "command", "sources": ["src/a.mjs"], "target": "port/a.py",
                                                 "run": {"source": "node tools/dump.mjs", "target": "python3 port/a.py"},
                                                 "outputs": {"stdout": "json"}}))
        (d / "inputs.jsonl").write_text(json.dumps({"args": [], "stdin": "", "files": {}, "env": {}}) + "\n")
        for step in ("record", "verify"):
            self.assertEqual(self.chief(root, step, "dump").returncode, 0)
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
        (root / "src/a.mjs").write_text("export const v = 2;\n")
        out = self.chief(root, "record", "dump")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("1 input answers differently from the version recorded before", out.stdout)
        self.assertNotIn(UNSHOWN, out.stdout)


class TwistTest(unittest.TestCase):
    """Calls one value away from a recorded one: the call's function and shape stay, one value moves."""

    def test_each_twist_moves_one_value(self):
        call = {"fn": "f", "args": ["a b", 3, True]}
        out = specs.twists([call], {50}, {"release"}, lambda c: c["fn"], cap=100)
        for want in (" a b", "a b ", "a  b", "a\tb", "release"):
            self.assertIn({"fn": "f", "args": [want, 3, True]}, out)
        for want in (2, 4, 49, 50, 51):
            self.assertIn({"fn": "f", "args": ["a b", want, True]}, out)
        self.assertNotIn(call, out)
        self.assertTrue(all(c["fn"] == "f" and c["args"][2] is True for c in out))

    def test_twists_stop_at_the_cap_and_repeat_for_the_same_calls(self):
        calls = [{"fn": n, "args": [i, "x"]} for n in "fg" for i in range(50)]
        one = specs.twists(calls, set(), set(), lambda c: c["fn"], cap=30)
        self.assertEqual(len(one), 30)
        self.assertEqual({c["fn"] for c in one}, {"f", "g"})
        self.assertEqual(one, specs.twists(calls, set(), set(), lambda c: c["fn"], cap=30))
