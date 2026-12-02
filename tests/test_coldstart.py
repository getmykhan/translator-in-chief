"""What a developer new to chief tripped over when following the README cold: one message per cause, counts that
agree, records that do not churn, warnings for inputs the cases do not hold yet, and setup that does not hide chief."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest

from test_finalwave import EXE, Repo

from chieflib import core
from chieflib.core import ChiefError
from chieflib.drivers import list_api
from chieflib.kinds import workflow

SRC = "def f(x: int) -> int:\n    return x + 1\n"
CMD_SRC = "import sys\nprint(len(sys.argv))\n"


class GateMessageTest(Repo):
    canonical = "python"
    sources = ["py"]

    def module(self, root, inputs=('{"fn": "f", "args": [2]}',)):
        d = core.unit_dir(root, "a")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"source": "py/a.py", "target": "port/a.py",
                                                 "api": {"f": {"args": [{"int": [0, 9]}]}}}))
        (d / "inputs.jsonl").write_text("".join(line + "\n" for line in inputs))
        for step in ("record", "verify"):
            out = self.chief(root, step, "a")
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        return d

    def test_edited_source_fails_once_with_the_fix(self):
        root, _ = self.repo({"py/a.py": SRC, "port/a.py": SRC})
        self.module(root)
        (root / "py/a.py").write_text(SRC.replace("+ 1", "+ 2"))
        out = self.chief(root, "gate")
        fails = [line for line in out.stdout.splitlines() if line.strip().startswith("FAIL a:")]
        self.assertEqual(len(fails), 1, out.stdout)
        self.assertIn("run `chief record a`", fails[0])
        self.assertNotIn("never by hand", out.stdout)

    def test_source_whose_tool_is_missing_says_it_did_not_run(self):
        root, _ = self.repo({"jobs/src.py": CMD_SRC, "jobs/port.py": CMD_SRC,
                             "tools/run.sh": 'python3 jobs/src.py "$@"\n'})
        d = core.unit_dir(root, "job")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"kind": "command", "sources": ["jobs/src.py"], "target": "jobs/port.py",
                                                 "run": {"source": "sh tools/run.sh", "target": "python3 jobs/port.py"}}))
        (d / "inputs.jsonl").write_text(json.dumps({"args": ["x"], "stdin": "", "files": {}, "env": {}}) + "\n")
        for step in ("record", "verify"):
            self.assertEqual(self.chief(root, step, "job").returncode, 0)
        (root / "tools/run.sh").write_text('no-such-tool-xyz "$@"\n')
        out = self.chief(root, "gate")
        self.assertEqual(out.returncode, 1)
        self.assertIn("job: the source did not run (chief:exec)", out.stdout)
        self.assertNotIn("never by hand", out.stdout)

    def test_unchanged_source_that_answers_differently_names_every_cause(self):
        root, _ = self.repo({"py/a.py": SRC, "port/a.py": SRC})
        d = self.module(root)
        rows = [json.loads(line) for line in (d / "cases.jsonl").read_text().splitlines()]
        rows[1]["expect"] = {"ok": 999}
        (d / "cases.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        out = self.chief(root, "gate")
        self.assertEqual(out.returncode, 1)
        self.assertIn("has not changed since its cases were recorded", out.stdout)
        self.assertIn("never by hand", out.stdout)
        self.assertIn("dependency versions", out.stdout)

    def test_workflow_command_that_crashes_shows_its_error_not_the_shape_advice(self):
        root, cfg = self.repo({"dags/x.py": "x = 1\n"})
        unit = {"name": "w", "shape": {"source": "python3 -c 'import no_such_module_xyz'"}}
        with self.assertRaises(ChiefError) as e:
            workflow._shape(root, cfg, unit, "source")
        self.assertIn("No module named", str(e.exception))
        self.assertNotIn("print the shape JSON", str(e.exception))

    def test_summary_counts_say_one_unit_and_one_problem(self):
        root, _ = self.repo({"py/a.py": SRC, "port/a.py": SRC})
        self.module(root)
        out = self.chief(root, "gate")
        self.assertIn("(1 unit, 0 problems)", out.stdout)
        self.assertIn("pass: a (", out.stdout)
        self.assertNotIn("1 cases", out.stdout)

    def test_rerecording_unchanged_source_leaves_files_untouched(self):
        root, _ = self.repo({"py/a.py": SRC, "port/a.py": SRC})
        d = self.module(root)
        before = {f: (d / f).read_bytes() for f in ("cases.jsonl", "verified.json")}
        self.assertEqual(self.chief(root, "record", "a").returncode, 0)
        self.assertEqual({f: (d / f).read_bytes() for f in before}, before)
        self.assertEqual(self.chief(root, "status").returncode, 0)

    def test_new_inputs_fail_until_recorded(self):
        root, _ = self.repo({"py/a.py": SRC, "port/a.py": SRC})
        d = self.module(root)
        with open(d / "inputs.jsonl", "a") as f:
            f.write('{"fn": "f", "args": [100]}\n')
        for cmd, line in (("status", "pending: a: "), ("gate", "FAIL a: ")):
            out = self.chief(root, cmd)
            self.assertEqual(out.returncode, 1, out.stdout)
            self.assertIn(line + "1 input not recorded yet, e.g. f[100]; run `chief record a`", out.stdout)
        self.chief(root, "record", "a")
        self.chief(root, "verify", "a")
        self.assertEqual(self.chief(root, "gate").returncode, 0)

    def test_rerecord_keeps_calls_the_inputs_dropped(self):
        root, _ = self.repo({"py/a.py": SRC, "port/a.py": SRC})
        d = self.module(root, inputs=('{"fn": "f", "args": [100]}', '{"fn": "f", "args": [200]}'))
        (d / "inputs.jsonl").write_text('{"fn": "f", "args": [100]}\n')
        out = self.chief(root, "record", "a")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("kept 1 recorded call the inputs no longer hold, e.g. f[200]", out.stdout)
        self.assertIn("--drop", out.stdout)
        self.assertIn([200], [c["call"]["args"] for c in core.load_cases(root, "a")[1]])

    def test_rerecord_with_drop_discards_them(self):
        root, _ = self.repo({"py/a.py": SRC, "port/a.py": SRC})
        d = self.module(root, inputs=('{"fn": "f", "args": [100]}', '{"fn": "f", "args": [200]}'))
        (d / "inputs.jsonl").write_text('{"fn": "f", "args": [100]}\n')
        out = self.chief(root, "record", "a", "--drop")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("dropped 1 recorded call", out.stdout)
        self.assertNotIn([200], [c["call"]["args"] for c in core.load_cases(root, "a")[1]])

    def test_rerecord_lets_go_of_calls_to_a_removed_function(self):
        two = SRC + "\n\ndef g(x: int) -> int:\n    return x * 2\n"
        root, _ = self.repo({"py/a.py": two, "port/a.py": two})
        d = core.unit_dir(root, "a")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"source": "py/a.py", "target": "port/a.py",
                                                 "api": {"f": {"args": [{"int": [0, 9]}]}, "g": {"args": [{"int": [0, 9]}]}}}))
        self.assertEqual(self.chief(root, "record", "a").returncode, 0)
        (root / "py/a.py").write_text(SRC)
        (d / "unit.json").write_text(json.dumps({"source": "py/a.py", "target": "port/a.py",
                                                 "api": {"f": {"args": [{"int": [0, 9]}]}}}))
        out = self.chief(root, "record", "a")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual({c["call"]["fn"] for c in core.load_cases(root, "a")[1]}, {"f"})


class AddTest(Repo):
    def test_add_names_the_driver_doc_for_a_target_without_a_bundled_driver(self):
        root, _ = self.repo({"py/a.py": SRC})
        out = self.chief(root, "add", "py/a.py", "--target", "crate/src/a.rs", "--name", "a")
        self.assertEqual(out.returncode, 0, out.stderr)
        doc = core.PLUGIN_ROOT / "skills/chief-translate/references/rust-driver.md"
        self.assertTrue(doc.is_file())
        self.assertIn(str(doc), out.stdout)
        out = self.chief(root, "add", "py/a.py", "--target", "js/a.mjs", "--name", "b")
        self.assertNotIn("driver", out.stdout)


class PlanSummaryTest(Repo):
    def test_summary_counts_done_units_as_done(self):
        root, _ = self.repo({"py/a.py": SRC})
        self.migrate(root, "a", "py/a.py", "js/a.js")
        out = self.chief(root, "plan")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("  done: 1", out.stdout)
        self.assertNotIn("ready", out.stdout)


@unittest.skipUnless(shutil.which("git"), "git not installed")
class SetupTest(Repo):
    def git(self, root, *args, env=None):
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, env=env)

    def test_init_unhides_chief_from_a_gitignore_that_ignores_everything(self):
        root, _ = self.repo({"py/a.py": SRC})
        shutil.rmtree(root / ".chief")
        self.git(root, "init", "-q")
        (root / ".gitignore").write_text("/*\n!/py/\n")
        out = self.chief(root, "init", "--canonical", "rust", "--canonical-dir", "crate", "--sources", "py")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("!/.chief/", out.stdout)
        (root / "crate").mkdir()
        (root / "crate" / "lib.rs").write_text("\n")
        for path in (".chief/config.json", "crate/lib.rs"):
            self.assertEqual(self.git(root, "check-ignore", "-q", path).returncode, 1, f"{path} is still ignored")
        for path in (".chief/local.json", ".chief/map.html"):
            self.assertEqual(self.git(root, "check-ignore", "-q", path).returncode, 0, f"{path} must stay ignored")

    def test_approve_without_any_name_refuses(self):
        root, _ = self.repo({"py/a.py": SRC})
        self.git(root, "init", "-q")
        self.chief(root, "exempt", "py/a.py", "--why", "runs natively")
        env = {k: v for k, v in os.environ.items() if k not in ("USER", "LOGNAME")}
        env.update(HOME=str(root), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        out = subprocess.run([sys.executable, str(EXE), "exempt", "py/a.py", "--approve"], cwd=root, capture_output=True,
                             text=True, env=env)
        self.assertEqual(out.returncode, 2, out.stdout)
        self.assertIn("git config user.name", out.stderr)
        self.assertNotIn("unknown", (root / ".chief" / "config.json").read_text())


@unittest.skipUnless(shutil.which("node"), "node not installed")
class CommonJsListingTest(Repo):
    def test_module_exports_function_lists_once(self):
        root, cfg = self.repo({"js/one.js": "module.exports = function (a, b) { return a + b; };\n"})
        listed = list_api(root, cfg, root / "js/one.js", unit="one")
        self.assertEqual(list(listed["functions"]), ["default"])


class CaptureTest(Repo):
    def test_missing_test_command_says_not_found(self):
        root, _ = self.repo({"py/a.py": SRC})
        d = core.unit_dir(root, "a")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"source": "py/a.py", "target": "js/a.js"}))
        out = self.chief(root, "capture", "a", "--", "no-such-tool-xyz", "-q")
        self.assertIn("not found", out.stderr)
        self.assertNotIn("PYTHONPATH", out.stderr)


if __name__ == "__main__":
    unittest.main()
