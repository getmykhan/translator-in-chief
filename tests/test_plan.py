from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from chieflib import core, gate, plan


def build(files: dict, sources=None):
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    langs = {n: {**v, "name": n} for n, v in core.LANGUAGES.items()}
    return tmp, root, {"sources": sources or ["."], "languages": langs}


class ScanTest(unittest.TestCase):
    def scan(self, files, rel, sources=None):
        tmp, root, cfg = build(files, sources)
        self.addCleanup(tmp.cleanup)
        return plan.scan_file(root, rel, cfg)

    def test_python_imports_resolve_relative_and_absolute(self):
        out = self.scan({"py/a.py": "from .b import x\nimport requests\n", "py/b.py": "x = 1\n"}, "py/a.py", ["py"])
        self.assertEqual(out["local"], ["py/b.py"])
        self.assertEqual(out["external"], ["requests"])

    def test_stdlib_is_not_external(self):
        out = self.scan({"a.py": "import json, os.path\n"}, "a.py")
        self.assertEqual(out["external"], [])

    def test_c_extension_stdlib_is_not_external(self):
        out = self.scan({"a.py": "import math, zlib, select\n"}, "a.py")
        self.assertEqual(out["external"], [])

    def test_ts_skips_node_builtins_and_aliases(self):
        src = 'import a from "node:fs";\nimport b from "fs/promises";\nimport c from "@/components/x";\nimport z from "zod";\n'
        self.assertEqual(self.scan({"a.ts": src}, "a.ts")["external"], ["zod"])

    def test_deep_nesting_does_not_raise(self):
        out = self.scan({"a.py": "x = " + "(" * 5000 + "1" + ")" * 5000 + "\n"}, "a.py")
        self.assertTrue(out["error"].startswith("could not parse imports"))

    def test_ts_imports(self):
        src = 'import {b} from "./b";\nimport u from "@acme/ui/button";\nconst z = require("zod");\n'
        out = self.scan({"ts/a.ts": src, "ts/b.ts": ""}, "ts/a.ts", ["ts"])
        self.assertEqual(out["local"], ["ts/b.ts"])
        self.assertEqual(out["external"], ["@acme/ui", "zod"])

    def test_go_external_and_other_language(self):
        src = 'package a\nimport (\n\t"fmt"\n\t"github.com/gin-gonic/gin/render"\n)\n'
        out = self.scan({"go.mod": "module acme\n", "a/a.go": src, "x.rs": ""}, "a/a.go")
        self.assertEqual(out["external"], ["github.com/gin-gonic/gin"])
        self.assertEqual(self.scan({"x.rs": ""}, "x.rs")["error"], "no import scanner for rust")


class GroupTest(unittest.TestCase):
    def group(self, files, sources=None):
        tmp, root, cfg = build(files, sources)
        self.addCleanup(tmp.cleanup)
        return plan.group_units(root, cfg, [f for f in files if f != "go.mod"])

    def test_go_packages_group_by_dir(self):
        units = self.group({
            "go.mod": "module acme\n",
            "inv/a.go": 'package inv\nimport "acme/util"\n',
            "inv/b.go": 'package inv\nimport "acme/util"\n',
            "util/u.go": "package util\n",
        })
        self.assertEqual([u["name"] for u in units], ["util", "inv"])
        self.assertEqual(units[1]["deps"], ["util"])
        self.assertEqual(units[1]["files"], ["inv/a.go", "inv/b.go"])

    def test_cycle_merges(self):
        units = self.group({"a.py": "import b\n", "b.py": "import a\n"})
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0]["files"], ["a.py", "b.py"])
        self.assertTrue(units[0]["why"].startswith("import cycle"))

    def test_syntax_error_does_not_crash(self):
        units = self.group({"bad.py": "def (\n"})
        self.assertTrue(units[0]["why"].startswith("could not parse imports"))

    def test_leaves_first_order(self):
        units = self.group({"c.py": "import b\n", "b.py": "import a\n", "a.py": ""})
        self.assertEqual([u["name"] for u in units], ["a", "b", "c"])

    def test_names_strip_source_dir_and_dedupe(self):
        units = self.group({"py/pricing/tax.py": "", "py/pricing-tax.py": ""}, ["py"])
        self.assertEqual(sorted(u["name"] for u in units), ["pricing-tax", "pricing-tax-2"])


if __name__ == "__main__":
    unittest.main()


class DetectTest(unittest.TestCase):
    def plan(self, files, canonical="rust", extra=None, old=None):
        tmp, root, cfg = build(files)
        self.addCleanup(tmp.cleanup)
        cfg["canonical"] = canonical
        cfg.update(extra or {})
        return root, cfg, plan.build_plan(root, cfg, old)

    def one(self, src, name="a.py"):
        _, _, p = self.plan({name: src})
        return p["units"][0]

    def test_detects_service_with_sqlite_and_http(self):
        u = self.one("import fastapi, sqlite3\nimport requests\n")
        self.assertEqual((u["kind"], u["status"]), ("service", "needs-world"))
        self.assertIn("sqlite", u["world"])
        self.assertIn("http", u["world"])
        fa = next(p for p in u["packages"] if p["source"] == "python:fastapi")
        self.assertEqual(fa["dest"]["crate"], "axum")
        self.assertEqual(u["target"], "src/bin/a.rs")

    def test_uvicorn_is_mapped(self):
        u = self.one("import fastapi, uvicorn\n")
        uv = next(p for p in u["packages"] if p["source"] == "python:uvicorn")
        self.assertIn("axum", uv["dest"]["note"])

    def test_training_is_exempt_with_reason(self):
        u = self.one("import torch\nloss.backward()\n")
        self.assertEqual(u["status"], "exempt")
        self.assertIn("export weights", u["why"])

    def test_pyspark_is_command(self):
        self.assertEqual(self.one("import pyspark\n")["kind"], "command")

    def test_airflow_is_workflow(self):
        self.assertEqual(self.one("from airflow import DAG\n")["kind"], "workflow")

    def test_unmapped_package_is_listed(self):
        u = self.one("import leftpadx\n")
        self.assertEqual(u["packages"], [{"source": "python:leftpadx", "dest": None}])
        self.assertIn("leftpadx", plan.summary({"units": [u]}))

    def test_summary_without_unmapped_has_no_empty_list(self):
        u = self.one("import fastapi\n")
        self.assertIn("packages: 1 mapped, 0 unmapped\n", plan.summary({"units": [u]}) + "\n")

    def test_clock_is_an_argument_not_a_world(self):
        u = self.one("import random\nimport time\nopen('x', 'w')\ntime.time()\n")
        self.assertEqual(u["warnings"], ["nondeterministic: clock; pass it in as an argument",
                                         "nondeterministic: random; pass it in as an argument"])
        self.assertEqual(sorted(u["world"]), ["files"])

    def test_clock_only_unit_is_ready(self):
        u = self.one("import datetime\nprint(datetime.datetime.now())\n")
        self.assertEqual((u["status"], u["world"]), ("ready", {}))

    def test_clock_reads_in_every_source_language(self):
        for name, src in (("a.go", 'package a\nimport "time"\nfunc F() int64 { return time.Now().Unix() }\n'),
                          ("a.ts", "export const f = () => new Date().getTime();\n"),
                          ("a.py", "import datetime\nd = datetime.date.today()\n")):
            with self.subTest(name):
                self.assertIn("nondeterministic: clock; pass it in as an argument", self.one(src, name)["warnings"])

    def test_browser_vendored_glue_and_test_dirs_are_exempt_by_chief(self):
        _, _, p = self.plan({"app/static/js/vue@2.js": "export const v = 1;\n",
                             "lib/prism.min.js": "var p = 1;\n",
                             "pkg/__init__.py": '"""Pkg."""\nimport os\nfrom .main import main\n__all__ = ["main"]\n',
                             "pkg/main.py": "def main():\n    return 1\n",
                             "pkg/tests/__init__.py": "\n"})
        why = {u["files"][0]: (u["status"], u["why"]) for u in p["units"]}
        self.assertEqual(why["app/static/js/vue@2.js"], ("exempt", core.VENDOR_WHY))
        self.assertEqual(why["lib/prism.min.js"], ("exempt", core.VENDOR_WHY))
        self.assertEqual(why["pkg/__init__.py"], ("exempt", core.GLUE_WHY))
        self.assertEqual(why["pkg/tests/__init__.py"], ("exempt", core.TEST_WHY))
        self.assertEqual(why["pkg/main.py"][0], "ready")

    def test_cloud_sdks_need_a_world(self):
        for src, name, sdk in [("import boto3\n", "a.py", "boto3"),
                               ("from google.cloud import storage\n", "a.py", "google.cloud"),
                               ('import { S3Client } from "@aws-sdk/client-s3";\n', "a.ts", "@aws-sdk"),
                               ('import "github.com/aws/aws-sdk-go-v2/service/s3"\n', "a.go", "github.com/aws/aws-sdk-go")]:
            u = self.one(src, name)
            self.assertEqual(u["status"], "needs-world", src)
            self.assertIn("TODO_CLOUD_ENDPOINT", u["world"]["env"], src)
            self.assertIn(f"cloud: {sdk} reaches a live account", " ".join(u["warnings"]), src)

    def test_dependent_waits_on_needs_world(self):
        _, _, p = self.plan({"a.py": "import sqlite3\n", "b.py": "import a\n", "c.py": "x = 1\n"})
        self.assertEqual({u["name"]: u["status"] for u in p["units"]}, {"a": "needs-world", "b": "waits", "c": "ready"})

    def test_dependent_of_exempt_is_not_waiting(self):
        _, _, p = self.plan({"t.py": "import torch\nloss.backward()\n", "m.py": "import t\n"})
        self.assertEqual({u["name"]: u["status"] for u in p["units"]}, {"t": "exempt", "m": "ready"})

    def test_go_canonical_targets_and_missing_table(self):
        root, cfg, p = self.plan({"a.py": "import requests\n"}, canonical="go")
        self.assertEqual(p["units"][0]["target"], "a/a.go")
        self.assertEqual(p["units"][0]["packages"][0]["dest"], {"module": "net/http"})
        root, cfg, p = self.plan({"a.py": "import requests\n"}, canonical="typescript")
        self.assertIsNone(p["units"][0]["packages"][0]["dest"])
        self.assertEqual(p["units"][0]["target"], "a.ts")

    def test_keep_survives_replan(self):
        root, cfg, p = self.plan({"a.py": "x = 1\n"})
        p["units"][0].update(keep=True, target="src/custom.rs")
        self.assertEqual(plan.build_plan(root, cfg, p)["units"][0]["target"], "src/custom.rs")

    def test_unit_dir_with_pending_problem_is_not_done(self):
        files = {"a.py": "x = 1\n", ".chief/units/a/unit.json": '{"source": "a.py", "target": "a.rs"}\n'}
        _, _, p = self.plan(files)
        self.assertEqual(p["units"][0]["status"], "ready")  # dir exists but no cases yet: pending reports it

    def test_cli_plan_summary(self):
        tmp, root, _ = build({"a.py": "import requests\n", "b.py": "import a\n"})
        self.addCleanup(tmp.cleanup)
        (root / ".chief").mkdir()
        (root / ".chief" / "config.json").write_text(json.dumps({"canonical": "rust", "sources": ["."]}))
        chief = Path(core.__file__).resolve().parent.parent / "bin" / "chief"
        out = subprocess.run([sys.executable, str(chief), "plan"], cwd=root, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("units, ordered leaves first", out.stdout)
        self.assertIn("wrote .chief/plan.json", out.stdout)
        self.assertEqual(len(json.loads((root / ".chief" / "plan.json").read_text())["units"]), 2)
        dry = subprocess.run([sys.executable, str(chief), "plan", "--dry-run"], cwd=root, capture_output=True, text=True)
        self.assertIn("dry run: nothing written", dry.stdout)


class RatchetTest(unittest.TestCase):
    """plan --apply, next, block, the ratchet gate and the parked review findings."""

    def repo(self, files, canonical="javascript", **extra):
        tmp, root, cfg = build(files, ["py"])
        self.addCleanup(tmp.cleanup)
        cfg["canonical"] = canonical
        cfg.update(extra)
        (root / ".chief").mkdir(exist_ok=True)
        return root, cfg

    def write_plan(self, root, cfg):

        p = plan.build_plan(root, cfg, plan.load_plan(root))
        (root / ".chief" / "plan.json").write_text(json.dumps(p))
        return p

    def chief(self, root, *args, cfg=None):

        (root / ".chief" / "config.json").write_text(json.dumps(cfg or {"canonical": "javascript", "sources": ["py"]}))
        exe = Path(core.__file__).resolve().parent.parent / "bin" / "chief"
        return subprocess.run([sys.executable, str(exe), *args], cwd=root, capture_output=True, text=True)

    def test_without_plan_untranslated_files_still_fail(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.assertIn("code with no translation unit", "\n".join(gate.pending(root, cfg)))

    def test_new_file_outside_plan_fails(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.write_plan(root, cfg)
        self.assertEqual(gate.pending(root, cfg), [])
        self.assertEqual(gate.planned(root, cfg), ["py/a.py"])
        (root / "py" / "new.py").write_text("y = 2\n")
        self.assertEqual(gate.pending(root, cfg), ["py/new.py: not in .chief/plan.json; run `chief plan` or exempt it"])

    def test_strict_restores_full_gating(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.write_plan(root, cfg)
        cfg["strict"] = True
        self.assertIn("py/a.py: python code with no translation unit; translate it in or exempt it", gate.pending(root, cfg))

    def test_next_respects_deps_and_blocked(self):

        root, cfg = self.repo({"py/a.py": "x = 1\n", "py/b.py": "import a\n"})
        self.assertEqual([u["name"] for u in self.write_plan(root, cfg)["units"]], ["a", "b"])
        self.assertEqual(plan.next_unit(root, cfg, plan.load_plan(root))["name"], "a")
        out = self.chief(root, "next", "--json")
        self.assertEqual(json.loads(out.stdout)["name"], "a")
        self.assertIn("next: a (module): py/a.py -> a.js", self.chief(root, "next").stdout)
        self.assertEqual(self.chief(root, "block", "a", "--why", "needs a human").stdout.strip(), "blocked: a")
        saved = plan.load_plan(root)["units"][0]
        self.assertEqual((saved["status"], saved["why"], saved["keep"]), ("blocked", "needs a human", True))
        self.assertIsNone(plan.next_unit(root, cfg, plan.load_plan(root)))
        out = self.chief(root, "next")
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "queue empty"))

    def test_next_prints_world_instruction(self):
        root, cfg = self.repo({"py/a.py": "import sqlite3\n"})
        self.write_plan(root, cfg)
        self.assertIn("needs-world: fill the world block in .chief/units/a/unit.json", self.chief(root, "next").stdout)

    def test_status_names_todo_markers_not_a_missing_source(self):
        # An unfilled world names "TODO" as its seed path; that used to read as "source is missing".
        no_driver = {"languages": {"python": {"ext": [".py"], "driver": "false"}}}
        root, cfg = self.repo({"py/a.py": "import sqlite3\n"}, **no_driver)
        c = {"canonical": "javascript", "sources": ["py"], **no_driver}
        self.assertEqual(self.chief(root, "plan", "--apply", cfg=c).returncode, 0)
        out = self.chief(root, "status", cfg=c).stdout
        self.assertIn("a: unit.json still has TODO markers at api.TODO, world.sqlite.env", out)
        self.assertNotIn("is missing", out)
        self.assertNotIn("no recorded cases", out)

    def test_apply_creates_units_with_todo(self):

        no_driver = {"languages": {"python": {"ext": [".py"], "driver": "false"}}}
        root, cfg = self.repo({"py/a.py": "x = 1\n", "py/s.py": "import fastapi\n"}, **no_driver)
        out = self.chief(root, "plan", "--apply", cfg={"canonical": "javascript", "sources": ["py"], **no_driver})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("created 2 units: a, s", out.stdout)
        unit = json.loads((root / ".chief/units/a/unit.json").read_text())
        self.assertEqual((unit["kind"], unit["sources"], unit["target"], unit["notes"]),
                         ("module", ["py/a.py"], "a.js", ["from chief plan"]))
        self.assertEqual(unit["api"], {"TODO": "describe the public API"})
        self.assertEqual(json.loads((root / ".chief/units/s/unit.json").read_text())["api"], {"TODO": "see references/kinds.md"})
        out = self.chief(root, "record", "a", cfg={"canonical": "javascript", "sources": ["py"], **no_driver})
        self.assertEqual(out.returncode, 2)
        self.assertIn("still has TODO markers at api.TODO", out.stderr)
        again = self.chief(root, "plan", "--apply", cfg={"canonical": "javascript", "sources": ["py"], **no_driver})
        self.assertIn("created 0 units", again.stdout)

    def test_apply_lists_the_api_when_there_is_a_driver(self):

        root, cfg = self.repo({"py/a.py": "def f(x: int) -> int:\n    return x\n"})
        plan.apply_plan(root, cfg, self.write_plan(root, cfg))
        self.assertIn("f", json.loads((root / ".chief/units/a/unit.json").read_text())["api"])

    # --- parked findings

    def test_stray_unit_dir_without_unit_json_is_not_done(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n", ".chief/units/a/notes.txt": "stray\n"})
        self.assertEqual(self.write_plan(root, cfg)["units"][0]["status"], "ready")

    def test_unreadable_file_gives_a_why_and_the_plan_still_writes(self):

        root, cfg = self.repo({"py/ok.py": "x = 1\n"})
        os.symlink(root / "nowhere", root / "py" / "broken.py")
        p = self.write_plan(root, cfg)
        broken = next(u for u in p["units"] if u["files"] == ["py/broken.py"])
        self.assertIn("could not read py/broken.py", broken["why"])

    def test_corrupt_plan_json_is_a_chief_error(self):
        root, _ = self.repo({"py/a.py": "x = 1\n"})
        for bad in ("{not json", "[]", '{"units": 3}'):
            (root / ".chief" / "plan.json").write_text(bad)
            for cmd in ("plan", "next", "status"):
                out = self.chief(root, cmd)
                self.assertEqual(out.returncode, 2, (bad, cmd, out.stderr))
                self.assertIn("plan.json", out.stderr)
                self.assertNotIn("Traceback", out.stderr)

    def test_one_failing_glob_keeps_the_files_that_match(self):
        unit = '{"sources": ["py/a.py", "py/gone.py"], "target": "a.js"}'
        root, cfg = self.repo({"py/a.py": "x = 1\n", ".chief/units/u/unit.json": unit})
        problems = "\n".join(gate.pending(root, cfg))
        self.assertIn("u: source py/a.py, py/gone.py is missing", problems)
        self.assertNotIn("py/a.py: python code", problems)

    def test_progress_counts_a_migrated_unit_without_a_stamp(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n", "js/a.js": "export const x = 1;\n",
                               ".chief/units/a/unit.json": '{"source": "py/a.py", "target": "js/a.js"}'})
        sha = core.side_hash(root, core.load_unit(root, "a"), "source")
        core.write_jsonl(root / ".chief/units/a/cases.jsonl", [
            {"$chief": {"version": 1, "source": "py/a.py", "source_sha256": sha}},
            {"call": {"fn": "f", "args": []}, "expect": {"ok": 1}}])
        p = self.write_plan(root, cfg)
        self.assertFalse((root / ".chief/units/a/verified.json").exists())
        self.assertEqual(plan.progress(root, cfg, p), "progress: 1/1 units migrated")

    def test_config_exempt_added_after_plan_leaves_queue_and_progress(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n", "py/b.py": "y = 2\n", "js/b.js": "export const y = 2;\n",
                               ".chief/units/b/unit.json": '{"source": "py/b.py", "target": "js/b.js"}'})
        sha = core.side_hash(root, core.load_unit(root, "b"), "source")
        core.write_jsonl(root / ".chief/units/b/cases.jsonl", [
            {"$chief": {"version": 1, "source": "py/b.py", "source_sha256": sha}},
            {"call": {"fn": "f", "args": []}, "expect": {"ok": 1}}])
        p = self.write_plan(root, cfg)
        self.assertEqual(plan.next_unit(root, cfg, p)["name"], "a")
        self.assertEqual(plan.progress(root, cfg, p), "progress: 1/2 units migrated")
        cfg["exempt"] = {"py/a.py": "driver"}
        self.assertEqual(plan.next_unit(root, cfg, p)["name"], "b")  # b has no stamp yet; a is skipped
        self.assertEqual(plan.progress(root, cfg, p), "progress: 1/1 units migrated, 1 exempt")
        kept = {**p, "units": [{**u, "keep": True} for u in p["units"]]}
        again = plan.build_plan(root, cfg, kept)["units"][0]
        self.assertEqual((again["name"], again["status"], again["why"]), ("a", "exempt", "driver"))

    def test_unit_json_that_omits_a_planned_file_is_reported(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n", "py/b.py": "import a\n"})
        self.write_plan(root, cfg)
        for name in ("a", "b"):
            d = root / ".chief" / "units" / name
            d.mkdir(parents=True)
            (d / "unit.json").write_text(json.dumps({"sources": ["py/a.py"], "target": "a.js"}))
        problems = "\n".join(gate.pending(root, cfg))
        self.assertIn("py/b.py: not in unit b's sources", problems)
        self.assertNotIn("py/a.py:", problems)

    def test_file_outside_the_plan_still_says_plan(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.write_plan(root, cfg)
        (root / "py/new.py").write_text("y = 2\n")
        self.assertIn("py/new.py: not in .chief/plan.json", "\n".join(gate.pending(root, cfg)))

    def test_partial_api_listing_keeps_a_todo(self):
        root, cfg = self.repo({"py/a.py": "def f(x: int) -> int:\n    return x\n", "py/b.py": "def (\n"})
        p = self.write_plan(root, cfg)
        self.assertEqual(len(p["units"]), 2)
        merged = {"name": "m", "kind": "module", "files": ["py/a.py", "py/b.py"], "deps": [], "status": "ready", "target": "m.js"}
        plan.apply_plan(root, cfg, {"units": [merged]})
        api = json.loads((root / ".chief/units/m/unit.json").read_text())["api"]
        self.assertIn("f", api)
        self.assertEqual(api["TODO"], "describe the public API of py/b.py")
