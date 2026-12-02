"""Fix wave after the plan 1 final review: unit identity by files, live done, multi-file modules, literal paths,
malformed tags, test files exempt, and the minors that ride along."""
from __future__ import annotations

import base64
import contextlib
import io
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_plan import build

from chieflib import cli, core, gate, graph, hooks, plan, values
from chieflib.core import ChiefError, load_plan
from chieflib.kinds import get_kind

ROOT = Path(__file__).resolve().parent.parent
EXE = ROOT / "bin" / "chief"
HAS_NODE = shutil.which("node") is not None


class Repo(unittest.TestCase):
    sources = ["py"]
    canonical = "javascript"

    def repo(self, files, **config):
        tmp, root, _ = build(files, self.sources)
        self.addCleanup(tmp.cleanup)
        (root / ".chief").mkdir(exist_ok=True)
        config = {"canonical": self.canonical, "sources": self.sources, **config}
        (root / ".chief" / "config.json").write_text(json.dumps(config))
        return root, core.load_config(root)

    def replan(self, root, cfg):
        p = plan.build_plan(root, cfg, load_plan(root))
        (root / ".chief" / "plan.json").write_text(json.dumps(p))
        return p

    def migrate(self, root, name, source, target, stamp=True):
        """A migrated unit as v0.3 `chief add` writes it: one source, recorded cases, a target, a verify stamp."""
        d = core.unit_dir(root, name)
        d.mkdir(parents=True, exist_ok=True)
        (d / "unit.json").write_text(json.dumps({"source": source, "target": target}))
        (root / target).parent.mkdir(parents=True, exist_ok=True)
        (root / target).write_text("// port\n")
        unit = core.load_unit(root, name)
        core.write_jsonl(d / "cases.jsonl", [
            {"$chief": {"version": 1, "source": source, "source_sha256": core.side_hash(root, unit, "source")}},
            {"call": {"fn": "f", "args": []}, "expect": {"ok": 1}}])
        if stamp:
            (d / "verified.json").write_text(json.dumps(gate.verify_stamp(root, unit)))

    def chief(self, root, *args):
        return subprocess.run([sys.executable, str(EXE), *args], cwd=root, capture_output=True, text=True)

    def names(self, p):
        return {u["name"]: u["files"] for u in p["units"]}


class IdentityTest(Repo):
    """C1: a plan unit takes the name of the unit dir that covers its files, then of the old plan unit with the same files."""

    def test_upgrade_path_keeps_the_add_name(self):
        root, cfg = self.repo({"py/pricing/tax.py": "x = 1\n", "py/other.py": "y = 2\n"})
        self.assertIn("pricing-tax", self.names(self.replan(root, cfg)))  # the old plan, before the unit existed
        self.migrate(root, "tax", "py/pricing/tax.py", "js/tax.js")  # v0.3 `chief add py/pricing/tax.py`
        p = self.replan(root, cfg)
        self.assertEqual(self.names(p), {"other": ["py/other.py"], "tax": ["py/pricing/tax.py"]})
        self.assertEqual(plan.progress(root, cfg, p), "progress: 1/2 units migrated")
        self.assertEqual(plan.next_unit(root, cfg, p)["name"], "other")
        with mock.patch.object(plan, "_listed", return_value=None):
            self.assertEqual(plan.apply_plan(root, cfg, p), ["other"])
        self.assertFalse(core.unit_dir(root, "pricing-tax").exists())
        self.assertFalse([x for x in gate.pending(root, cfg) if x.startswith("tax:")])

    def test_new_file_does_not_take_a_migrated_name(self):
        self.sources = ["py", "ts"]
        root, cfg = self.repo({"ts/pricing.ts": "export const f = () => 1;\n"})
        self.replan(root, cfg)
        self.migrate(root, "pricing", "ts/pricing.ts", "js/pricing.js")
        (root / "py").mkdir()
        (root / "py" / "pricing.py").write_text("def f():\n    return 1\n")
        p = self.replan(root, cfg)
        self.assertEqual(self.names(p), {"pricing": ["ts/pricing.ts"], "pricing-2": ["py/pricing.py"]})
        self.assertEqual(gate.pending(root, cfg), [])  # py/pricing.py is planned, not "not in unit pricing's sources"
        self.assertEqual(plan.progress(root, cfg, p), "progress: 1/2 units migrated")
        self.assertEqual(plan.next_unit(root, cfg, p)["name"], "pricing-2")

    def test_blocked_unit_and_a_new_namesake_both_land_in_the_plan(self):
        self.sources = ["py", "ts"]
        root, cfg = self.repo({"ts/pricing.ts": "export const f = () => 1;\n"})
        self.replan(root, cfg)
        plan.block_unit(root, "pricing", "needs a human")
        (root / "py").mkdir()
        (root / "py" / "pricing.py").write_text("x = 1\n")
        p = self.replan(root, cfg)
        units = {u["name"]: u for u in p["units"]}
        self.assertEqual((units["pricing"]["files"], units["pricing"]["status"]), (["ts/pricing.ts"], "blocked"))
        self.assertEqual(units["pricing-2"]["files"], ["py/pricing.py"])
        # the blocked unit is the only problem: no file is left outside the plan
        self.assertEqual([q[:len("pricing: blocked: needs a human")] for q in gate.pending(root, cfg)],
                         ["pricing: blocked: needs a human"])
        self.assertEqual(self.names(self.replan(root, cfg)), self.names(p))  # settled: a second run changes nothing

    def test_kept_record_never_keeps_a_new_file_out(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.replan(root, cfg)
        plan.block_unit(root, "a", "needs a human")
        (root / "py" / "a.py").write_text("import b\n")
        (root / "py" / "b.py").write_text("import a\n")  # a new file joins a's unit through a cycle
        (a,) = self.replan(root, cfg)["units"]
        self.assertEqual((a["name"], a["files"], a["status"]), ("a", ["py/a.py", "py/b.py"], "blocked"))
        self.assertEqual([q[:len("a: blocked: needs a human")] for q in gate.pending(root, cfg)], ["a: blocked: needs a human"])


class LiveDoneTest(Repo):
    """I2: plan.json never stores done; live_status computes it."""

    def test_plan_stores_no_done_and_an_edit_reopens_the_unit(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.migrate(root, "a", "py/a.py", "js/a.js")
        p = self.replan(root, cfg)
        self.assertEqual(p["units"][0]["status"], "ready")
        self.assertEqual(graph.live_status(root, cfg, p), {"a": "done"})
        (root / "py" / "a.py").write_text("x = 2\n")
        self.assertEqual(plan.progress(root, cfg, p), "progress: 0/1 units migrated")
        self.assertEqual(graph.live_status(root, cfg, p), {"a": "ready"})
        self.assertEqual(graph.why(root, cfg, p, "a")[0], "a: ready")

    def test_stale_done_in_an_old_plan_is_not_trusted(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n", "py/b.py": "import a\n"})
        p = self.replan(root, cfg)
        for u in p["units"]:
            u["status"] = "done"
        self.assertEqual(graph.live_status(root, cfg, p), {"a": "ready", "b": "waits"})
        (root / ".chief" / "plan.json").write_text(json.dumps({**p, "units": [{**u, "keep": True} for u in p["units"]]}))
        self.assertEqual([u["status"] for u in self.replan(root, cfg)["units"]], ["ready", "ready"])
        out = self.chief(root, "next").stdout
        self.assertTrue(out.rstrip().endswith("then `chief record a` and `chief verify a`"), out)

    def test_next_prints_the_live_status(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.migrate(root, "a", "py/a.py", "js/a.js", stamp=False)  # done for the gate, not verified here
        self.replan(root, cfg)
        out = self.chief(root, "next")
        self.assertIn("done for the gate, not verified here: run `chief verify a`", out.stdout)
        self.assertEqual(json.loads(self.chief(root, "next", "--json").stdout)["status"], "done")
        args = type("Args", (), {"json": False})
        with mock.patch.object(cli, "live_status", return_value={"a": "odd"}), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            cli.cmd_next(root, cfg, args)
        self.assertIn("\nodd: `chief why a` explains it\n", out.getvalue())  # never a bare status word


class MultiFileModuleTest(Repo):
    """I3: every file of a merged module unit records and counts toward coverage."""

    A = "import b\n\ndef f(x: int) -> int:\n    return x + 1\n"
    B = "import a\n\ndef g(x: int) -> int:\n    return b_only(x)\n\ndef b_only(x):\n    return x * 2\n"

    def test_record_and_coverage_reach_every_file(self):
        root, cfg = self.repo({"py/a.py": self.A, "py/b.py": self.B})
        (u,) = self.replan(root, cfg)["units"]
        self.assertEqual(u["files"], ["py/a.py", "py/b.py"])
        plan.apply_plan(root, cfg, load_plan(root))
        unit_json = core.unit_dir(root, "a") / "unit.json"
        api = json.loads(unit_json.read_text())["api"]
        self.assertEqual({k: v["file"] for k, v in api.items()}, {"f": "py/a.py", "g": "py/b.py", "b_only": "py/b.py"})
        for spec in api.values():
            spec["count"] = 3
        api["b_only"]["args"] = [{"int": [0, 9]}]
        unit_json.write_text(json.dumps({**json.loads(unit_json.read_text()), "api": api}))
        out = self.chief(root, "record", "a")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("driver limits", out.stdout)
        _, cases = core.load_cases(root, "a")
        self.assertTrue(cases and all("ok" in c["expect"] for c in cases), cases)
        unit = core.load_unit(root, "a")
        kind = get_kind(unit)
        self.assertEqual(kind.coverage(root, cfg, unit, []), ["f", "g", "b_only"])
        self.assertEqual(kind.coverage(root, cfg, unit, [c for c in cases if c["call"]["fn"] != "g"]), ["g"])

    def test_one_name_in_two_files_is_refused(self):
        root, cfg = self.repo({"py/a.py": "import b\n\ndef f(x: int) -> int:\n    return x\n",
                               "py/b.py": "import a\n\ndef f(x: int) -> int:\n    return -x\n"})
        self.replan(root, cfg)
        with self.assertRaisesRegex(ChiefError, r"a: f is public in both py/a.py and py/b.py"):
            plan.apply_plan(root, cfg, load_plan(root))

    def test_single_file_unit_keeps_its_api_shape(self):
        root, cfg = self.repo({"py/a.py": "def f(x: int) -> int:\n    return x\n"})
        plan.apply_plan(root, cfg, self.replan(root, cfg))
        self.assertEqual(json.loads((core.unit_dir(root, "a") / "unit.json").read_text())["api"],
                         {"f": {"args": [{"int": [-1000, 1000]}]}})


class LiteralPathTest(Repo):
    """I4: a path that exists is literal, so brackets in a route file are not a glob class."""

    sources = ["ts"]
    canonical = "rust"

    def test_bracket_path_is_literal(self):
        root, cfg = self.repo({"ts/routes/[id].ts": "export const f = () => 1;\n", "src/id.rs": "// port\n"})
        d = core.unit_dir(root, "id")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"source": "ts/routes/[id].ts", "target": "src/id.rs"}))
        self.assertEqual(core.unit_files(root, core.load_unit(root, "id"), "source"), [root / "ts/routes/[id].ts"])
        self.assertEqual(gate.pending(root, cfg), ["id: no recorded cases; run `chief record id`"])
        self.assertEqual(core.pattern_files(root, "ts/routes/*.ts"), [root / "ts/routes/[id].ts"])  # globs still glob
        self.assertEqual(core.pattern_files(root, "/etc/hostname"), [])


class MalformedTagTest(unittest.TestCase):
    """I5: a value that only looks like a v2 tag compares as a plain dict; nothing crashes."""

    STAGE = {"$map": {"input": "$items", "as": "x", "in": "$$x.qty"}}

    def test_tags_that_do_not_parse_compare_as_dicts(self):
        call = {"fn": "f"}
        bad = [self.STAGE, {"$time": "not a time"}, {"$time": 5}, {"$int": "x"}, {"$table": {"rows": 1}},
               {"$tensor": {"dtype": "f32", "shape": [3], "data": base64.b64encode(struct.pack("<2f", 1, 2)).decode()}},
               {"$tensor": {"dtype": "c64", "shape": [1], "data": "AAAA"}}, {"$map": [[1]]}]
        for v in bad:
            self.assertTrue(values.same_answer(call, {"ok": v}, {"ok": json.loads(json.dumps(v))}, {}), v)
            self.assertFalse(values.same_answer(call, {"ok": v}, {"ok": {"other": 1}}, {}), v)
            self.assertIsNotNone(values.diff_path(call, {"ok": v}, {"ok": {"other": 1}}, {}))
        good = {"$time": "2026-01-01T00:00:00Z"}
        self.assertFalse(values.same_answer(call, {"ok": good}, {"ok": {"$time": "nope"}}, {}))

    def test_malformed_ignore_path_is_a_chief_error(self):
        for path in ("ok[x]", "ok.a]b", 5):
            with self.assertRaisesRegex(ChiefError, "compare.ignore"):
                values.same_answer({}, {"ok": 1}, {"ok": 1}, {"ignore": [path]})

    def test_record_and_verify_survive_a_mongo_stage(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / ".chief").mkdir()
            (root / ".chief/config.json").write_text(json.dumps({"canonical": "python"}))
            (root / "a.py").write_text(f"def stage():\n    return {self.STAGE!r}\n")
            (root / "b.py").write_text("def stage():\n    return {'$map': {'input': '$items'}}\n")
            u = core.unit_dir(root, "u")
            u.mkdir(parents=True)
            api = {"stage": {"args": [], "count": 1}}
            (u / "unit.json").write_text(json.dumps({"source": "a.py", "target": "b.py", "api": api}))
            rec = self.run_chief(root, "record", "u")
            self.assertEqual(rec.returncode, 0, rec.stderr)
            ver = self.run_chief(root, "verify", "u")
            self.assertEqual(ver.returncode, 1, ver.stderr)
            self.assertIn("stage[]", ver.stdout)
            self.assertNotIn("Traceback", ver.stderr)

    def run_chief(self, root, *args):
        return subprocess.run([sys.executable, str(EXE), *args], cwd=root, capture_output=True, text=True)


class TestFilesTest(Repo):
    """I6: the plan exempts test files; tests stay native and capture turns them into cases."""

    sources = ["."]

    def test_test_files_are_exempt(self):
        files = {"svc/app.py": "import fastapi\n", "svc/tests/test_api.py": "from fastapi.testclient import TestClient\n",
                 "svc/conftest.py": "x = 1\n", "svc/pricing_test.py": "x = 1\n", "web/a.ts": "export const a = 1;\n",
                 "web/a.test.ts": "import './a';\n", "web/a.spec.js": "", "web/__tests__/b.ts": "",
                 "go.mod": "module acme\n", "inv/inv.go": "package inv\n", "inv/inv_test.go": "package inv\n"}
        root, cfg = self.repo(files, canonical="rust")
        p = self.replan(root, cfg)
        by_file = {f: u for u in p["units"] for f in u["files"]}
        for f in ("svc/tests/test_api.py", "svc/conftest.py", "svc/pricing_test.py", "web/a.test.ts", "web/a.spec.js",
                  "web/__tests__/b.ts", "inv/inv_test.go"):
            self.assertEqual((by_file[f]["status"], by_file[f]["why"]), ("exempt", plan.TEST_WHY), f)
        self.assertEqual(by_file["inv/inv.go"]["files"], ["inv/inv.go"])  # the package unit leaves its test file out
        self.assertEqual((by_file["svc/app.py"]["kind"], by_file["web/a.ts"]["status"]), ("service", "ready"))
        self.assertEqual(gate.pending(root, cfg), [])


class MinorsTest(Repo):
    def test_hook_names_the_planned_unit(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n", "py/test_a.py": "import a\n"})
        self.replan(root, cfg)
        note = lambda rel: hooks.hook_output(  # noqa: E731
            "post-edit", {"tool_input": {"file_path": str(root / rel)}}, root)
        text = note("py/a.py")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("py/a.py is in planned unit a, not migrated yet. `chief next`", text)
        self.assertNotIn("no javascript translation yet", text)
        self.assertIsNone(note("py/test_a.py"))  # exempt in the plan: nothing to say
        (root / "py" / "new.py").write_text("y = 1\n")
        self.assertIn("is new python code", note("py/new.py")["hookSpecificOutput"]["additionalContext"])

    def test_hook_asks_each_owner_once(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.migrate(root, "a", "py/a.py", "js/a.js")
        with mock.patch.object(hooks, "unit_owns", wraps=core.unit_owns) as owns:
            hooks.hook_output("post-edit", {"tool_input": {"file_path": str(root / "py/a.py")}}, root)
        self.assertEqual(owns.call_count, 2)  # target once, source once

    def test_map_runs_pending_once_per_view(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n", "py/b.py": "import a\n"})
        p = self.replan(root, cfg)
        with mock.patch.object(graph, "pending", wraps=gate.pending) as unstamped, \
                mock.patch.object(plan, "pending", wraps=gate.pending) as stamped:
            graph.render_map(root, cfg, p)
        self.assertEqual((unstamped.call_count, stamped.call_count), (1, 1))

    @unittest.skipUnless(HAS_NODE, "node not installed")
    def test_map_copy_command_quotes_odd_paths(self):
        line = next(x for x in (ROOT / "chieflib/map.html").read_text().split("\n") if x.strip().startswith("const shq ="))
        script = line + "\nconsole.log(JSON.stringify([shq('py/a-b_c.py'), shq('ts/routes/[id].ts'), shq(\"it's a.py\")]));\n"
        out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(json.loads(out.stdout), ["py/a-b_c.py", "'ts/routes/[id].ts'", "'it'\\''s a.py'"], out.stderr)

    def test_init_ignores_the_map(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run([sys.executable, str(EXE), "init", "--sources", "py"], cwd=d, check=True, capture_output=True)
            self.assertIn(".chief/map.html", (Path(d) / ".gitignore").read_text().split("\n"))

    def test_graphify_summary_counts_links(self):
        self.sources = ["Sources"]
        root, cfg = self.repo({"Sources/A.swift": "", "Sources/B.swift": "", "Sources/c.py": ""}, canonical="rust")
        cfg["languages"]["swift"] = {"ext": [".swift"], "name": "swift"}
        link = lambda s, t, conf="EXTRACTED": {"source": s, "target": t, "relation": "calls", "confidence": conf}  # noqa: E731
        (root / "graph.json").write_text(json.dumps({
            "nodes": [{"id": "a", "source_file": "Sources/A.swift"}, {"id": "b", "source_file": "Sources/B.swift"},
                      {"id": "c", "source_file": "Sources/c.py"}],
            "links": [link("a", "b"), link("a", "b", "INFERRED"), link("a", "zz"), link("c", "c")]}))
        p = plan.build_plan(root, cfg, None, "graph.json")
        self.assertIn("graphify: 1 links kept, 3 dropped", plan.summary(p))
        self.assertNotIn("graphify:", plan.summary(plan.build_plan(root, cfg, None)))

    def test_block_clear(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.replan(root, cfg)
        self.assertEqual(self.chief(root, "block", "a", "--why", "needs a human").returncode, 0)
        out = self.chief(root, "block", "a", "--clear")
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "unblocked: a"))
        (u,) = load_plan(root)["units"]
        self.assertEqual((u["status"], u["why"], "keep" in u), ("ready", None, False))
        again = self.chief(root, "block", "a", "--clear")
        self.assertEqual(again.returncode, 2)
        self.assertIn("a is not blocked", again.stderr)
        self.assertEqual(self.chief(root, "block", "a").returncode, 2)  # --why or --clear, one of them

    def test_replan_keeps_the_timestamp_when_nothing_changed(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        p = self.replan(root, cfg)
        p["generated"] = "2000-01-01T00:00:00Z"
        self.assertEqual(plan.build_plan(root, cfg, p)["generated"], "2000-01-01T00:00:00Z")
        (root / "py" / "b.py").write_text("y = 1\n")
        self.assertNotEqual(plan.build_plan(root, cfg, p)["generated"], "2000-01-01T00:00:00Z")

    def test_apply_says_commit_one_unit_at_a_time(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"}, languages={"python": {"ext": [".py"], "driver": "false"}})
        out = self.chief(root, "plan", "--apply")
        self.assertTrue(out.stdout.endswith("commit one unit at a time: the gate checks every unit dir in full\n"), out.stdout)


class DriverTest(unittest.TestCase):
    def drive(self, cmd, calls, env=None):
        proc = subprocess.run(cmd, input="".join(json.dumps(c) + "\n" for c in calls), capture_output=True, text=True,
                              env=env, check=True)
        return [json.loads(x) for x in proc.stdout.splitlines()][:-1]

    def test_python_driver_tensor_inputs_are_writable(self):
        # a stand-in numpy whose frombuffer is read-only, as the real one is
        fake = ("class A:\n    def __init__(self, ro=True): self.ro = ro\n    def reshape(self, s): return self\n"
                "    def copy(self): return A(False)\n    def __iadd__(self, n):\n"
                "        if self.ro: raise ValueError('assignment destination is read-only')\n        return self\n"
                "def frombuffer(raw, dtype): return A()\n")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "numpy.py").write_text(fake)
            (Path(d) / "m.py").write_text("def bump(x):\n    x += 1\n    return 'ok'\n")
            t = {"$tensor": {"dtype": "f32", "shape": [1], "data": base64.b64encode(struct.pack("<f", 1)).decode()}}
            got = self.drive([sys.executable, str(ROOT / "drivers/python_driver.py"), str(Path(d) / "m.py")],
                             [{"fn": "bump", "args": [t]}], env={"PYTHONPATH": d})
        self.assertEqual(got, [{"ok": "ok"}])

    @unittest.skipUnless(HAS_NODE, "node not installed")
    def test_node_driver_reads_a_naive_time_as_utc(self):
        with tempfile.TemporaryDirectory() as d:
            mod = Path(d) / "m.mjs"
            mod.write_text("export const iso = (d) => d.toISOString();\n")
            calls = [{"fn": "iso", "args": [{"$time": t}]} for t in ("2026-01-01T00:00:00", "2026-01-01T05:30:00+05:30")]
            got = self.drive([shutil.which("node"), str(ROOT / "drivers/node_driver.mjs"), str(mod)], calls,
                             env={"TZ": "Asia/Kolkata"})
        self.assertEqual(got, [{"ok": "2026-01-01T00:00:00.000Z"}] * 2)


if __name__ == "__main__":
    unittest.main()


class SkipTest(Repo):
    """One function a recording can't express skips coverage only with a person's approval, and the pass line says so."""

    canonical = "python"
    SRC = "def f(x: int) -> int:\n    return x + 1\n\n\ndef g(x: int) -> int:\n    return x\n"

    def test_skip_needs_approval_and_shows_on_pass(self):
        root, cfg = self.repo({"py/m.py": self.SRC, "port/m.py": self.SRC})
        d = core.unit_dir(root, "m")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"source": "py/m.py", "target": "port/m.py",
                                                 "api": {"f": {"args": [{"int": [0, 9]}], "count": 3}}}))
        self.assertEqual(self.chief(root, "record", "m").returncode, 0)
        out = self.chief(root, "gate")
        self.assertIn("no cases cover g", out.stdout)
        self.assertEqual(self.chief(root, "exempt", "m::g", "--why", "returns a library object").returncode, 0)
        out = self.chief(root, "status")
        self.assertEqual(out.returncode, 1)
        self.assertIn("m: skipping g is not approved by a person (returns a library object); "
                      "the developer approves it with `chief exempt m::g --approve`", out.stdout)
        self.assertEqual(self.chief(root, "exempt", "m::g", "--approve").returncode, 0)
        out = self.chief(root, "gate")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("pass: m (4 cases; skips g)", out.stdout)

    def test_skip_for_a_unit_that_does_not_exist_is_an_error(self):
        root, _ = self.repo({"py/m.py": self.SRC})
        out = self.chief(root, "exempt", "nope::g", "--why", "x")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("no unit nope", out.stderr)
