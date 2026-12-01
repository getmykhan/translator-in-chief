from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from test_plan import build

from chieflib import core, graph, hooks, plan
from chieflib.core import load_plan

CHAIN = {"py/a.py": "x = 1\n", "py/b.py": "import a\n", "py/c.py": "import b\n", "py/d.py": "y = 1\n"}


class GraphTest(unittest.TestCase):
    def units(self, files, sources=None, extra=None):
        tmp, root, cfg = build(files, sources)
        self.addCleanup(tmp.cleanup)
        cfg["languages"].update(extra or {})
        fs = sorted(files)
        return {u["name"]: u for u in plan.group_units(root, cfg, fs)}

    def test_edges_carry_evidence(self):
        u = self.units({"py/a.py": "import os\nfrom .b import x\n", "py/b.py": "x = 1\n"}, ["py"])
        self.assertEqual(u["a"]["edges"], [{"to": "b", "via": "import", "evidence": "py/a.py:2 from .b import x"}])
        self.assertEqual(u["a"]["deps"], ["b"])

    def test_cycle_edges(self):
        u = self.units({"a.py": "import b\n", "b.py": "import a\n"})
        self.assertEqual(len(u), 1)
        (m,) = u.values()
        self.assertIn("a", m["why"])
        self.assertIn("b", m["why"])
        self.assertEqual([e for e in m["edges"] if e["to"] == m["name"]], [])
        self.assertEqual(m["deps"], [])

    def test_c_includes(self):
        src = '#include "b.h"\n#include <stdio.h>\n#include "missing.h"\n'
        u = self.units({"src/a.c": src, "src/b.h": "int b;\n"}, ["src"], extra={"c": {"ext": [".c", ".h"], "name": "c"}})
        self.assertEqual(u["a"]["deps"], ["b"])
        self.assertEqual(u["a"]["external"], [])
        self.assertEqual(u["a"]["edges"][0]["evidence"], 'src/a.c:1 #include "b.h"')

    def test_build_plan_keeps_edges(self):
        tmp, root, cfg = build({"a.py": "import b\n", "b.py": "x = 1\n"})
        self.addCleanup(tmp.cleanup)
        cfg["canonical"] = "rust"
        units = {u["name"]: u for u in plan.build_plan(root, cfg, None)["units"]}
        self.assertEqual(units["a"]["edges"][0]["evidence"], "a.py:1 import b")

    def test_kept_unit_gets_fresh_edges(self):
        tmp, root, cfg = build({"a.py": "x = 1\n", "b.py": "y = 1\n"})
        self.addCleanup(tmp.cleanup)
        cfg["canonical"] = "rust"
        first = plan.build_plan(root, cfg, None)
        (root / ".chief").mkdir(exist_ok=True)
        (root / ".chief" / "plan.json").write_text(json.dumps(first))
        plan.block_unit(root, "a", "needs a human")
        (root / "a.py").write_text("import b\n")
        again = plan.build_plan(root, cfg, load_plan(root))
        a = {u["name"]: u for u in again["units"]}["a"]
        self.assertEqual((a["status"], a["why"]), ("blocked", "needs a human"))
        self.assertEqual(a["deps"], ["b"])
        self.assertEqual(a["edges"][0]["evidence"], "a.py:1 import b")

    def test_form_feed_does_not_shift_evidence(self):
        u = self.units({"a.py": "x = 1\x0c\nimport b\n", "b.py": "y = 1\n"})
        self.assertEqual(u["a"]["edges"][0]["evidence"], "a.py:2 import b")


class QueryTest(unittest.TestCase):
    def repo(self, files, canonical="javascript"):
        tmp, root, cfg = build(files, ["py"])
        self.addCleanup(tmp.cleanup)
        cfg["canonical"] = canonical
        (root / ".chief").mkdir(exist_ok=True)
        (root / ".chief" / "config.json").write_text(json.dumps({"canonical": canonical, "sources": ["py"]}))
        p = plan.build_plan(root, cfg, load_plan(root))
        (root / ".chief" / "plan.json").write_text(json.dumps(p))
        return root, cfg, p

    def chief(self, root, *args):
        exe = Path(core.__file__).resolve().parent.parent / "bin" / "chief"
        return subprocess.run([sys.executable, str(exe), *args], cwd=root, capture_output=True, text=True)

    def test_impact_walks_dependents_with_paths(self):
        root, cfg, p = self.repo(CHAIN)
        rows = graph.impact(root, cfg, p, ["py/a.py"])
        self.assertEqual([(r["unit"], len(r["path"]) - 1) for r in rows], [("a", 0), ("b", 1), ("c", 2)])
        self.assertEqual(rows[2]["path"], ["a", "b", "c"])
        out = self.chief(root, "impact", "py/a.py").stdout
        self.assertIn("a (planned)  <- owns py/a.py\n", out)  # no unit dir yet: nothing to verify
        self.assertIn("c (planned)  <- a <- b <- c\n", out)
        self.assertEqual((rows[0]["reason"], rows[1]["reason"]), ("owns py/a.py", "depends on a"))
        self.assertEqual(graph.dependents(p)["a"], ["b"])

    def test_impact_skips_exempt_units(self):
        root, cfg, p = self.repo(CHAIN)
        for u in p["units"]:
            if u["name"] == "b":
                u["status"] = "exempt"
        rows = graph.impact(root, cfg, p, ["py/a.py"])
        self.assertEqual([r["unit"] for r in rows], ["a", "c"])  # b has nothing to re-verify; c still depends through it

    def test_impact_names_exempt_owner(self):
        root, cfg, p = self.repo(CHAIN)
        for u in p["units"]:
            if u["name"] == "d":
                u["status"] = "exempt"
        (root / ".chief" / "plan.json").write_text(json.dumps(p))
        out = self.chief(root, "impact", "py/d.py").stdout
        self.assertIn("py/d.py: owned by exempt unit d, nothing to re-verify\n", out)
        self.assertNotIn("not in any unit", out)
        self.assertTrue(out.endswith("0 units re-verify\n"), out)
        self.assertEqual(self.chief(root, "impact", "--names", "py/d.py").stdout, "")

    def test_impact_skips_bad_asset_paths(self):
        root, cfg, p = self.repo(CHAIN)
        unit = {"kind": "module", "sources": ["py/a.py"], "assets": ["/etc/passwd", "", "py/w.json"]}
        (root / ".chief" / "units" / "a").mkdir(parents=True)
        (root / ".chief" / "units" / "a" / "unit.json").write_text(json.dumps(unit))
        (root / "py" / "w.json").write_text("{}")
        self.assertEqual([r["unit"] for r in graph.impact(root, cfg, p, ["py/w.json"])], ["a", "b", "c"])
        self.assertEqual(self.chief(root, "impact", "--names", "py/w.json").stdout, "a\n")  # b and c are only planned

    def test_impact_lockfile_reaches_package_users(self):
        root, cfg, p = self.repo({"py/a.py": "import requests\n", "py/b.py": "import a\n", "py/c.py": "x = 1\n",
                                  "py/requirements.txt": "requests\n"})
        rows = graph.impact(root, cfg, p, ["py/requirements.txt"])
        self.assertEqual([r["unit"] for r in rows], ["a", "b"])
        self.assertEqual(rows[0]["reason"], "lockfile py/requirements.txt")
        self.assertEqual(graph.impact(root, cfg, p, ["elsewhere/requirements.txt"]), [])

    def test_asset_edit_reaches_unit(self):
        root, cfg, p = self.repo(CHAIN)
        unit = {"kind": "module", "sources": ["py/a.py"], "assets": ["py/w.json"], "world": {"sqlite": {"seed": "db/schema.sql"}}}
        (root / ".chief" / "units" / "a").mkdir(parents=True)
        (root / ".chief" / "units" / "a" / "unit.json").write_text(json.dumps(unit))
        for f in ("py/w.json", "db/schema.sql"):
            (root / f).parent.mkdir(exist_ok=True)
            (root / f).write_text("{}")
            rows = graph.impact(root, cfg, p, [f])
            self.assertEqual([r["unit"] for r in rows], ["a", "b", "c"])
            self.assertEqual(rows[0]["reason"], f"asset {f}")
            out = self.chief(root, "impact", f).stdout
            self.assertNotIn("not in any unit", out)
            self.assertEqual(self.chief(root, "impact", "--names", f).stdout, "a\n")

    def test_impact_cli_git_base(self):
        root, cfg, p = self.repo(CHAIN)
        (root / ".chief" / "units" / "b").mkdir(parents=True)
        (root / ".chief" / "units" / "b" / "unit.json").write_text('{"source": "py/b.py", "target": "js/b.js"}')
        ident = ["-c", "user.name=t", "-c", "user.email=t@t"]
        git = lambda *a: subprocess.run(["git", *ident, *a], cwd=root, check=True, capture_output=True)  # noqa: E731
        git("init", "-q")
        git("add", "-A")
        git("commit", "-qm", "x")
        (root / "py" / "b.py").write_text("import a\n# edit\n")
        (root / "py" / "new.py").write_text("z = 1\n")
        (root / "README.md").write_text("hi\n")
        out = self.chief(root, "impact", "--git", "HEAD")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("\nb  <- owns py/b.py\n", out.stdout)
        self.assertIn("\nc (planned)  <- b <- c\n", out.stdout)
        self.assertTrue(out.stdout.endswith("2 units re-verify\n"), out.stdout)
        self.assertIn("py/new.py: not in any unit\n", out.stdout)
        self.assertNotIn("README", out.stdout)
        self.assertEqual(self.chief(root, "impact", "--git", "HEAD", "--names").stdout, "b\n")
        self.assertIn("nope.py: not in any unit", self.chief(root, "impact", "nope.py").stdout)
        bad = self.chief(root, "impact", "--git", "no-such-ref")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("chief: error: git", bad.stderr)

    def test_impact_git_outside_a_repo_is_a_chief_error(self):
        root, cfg, p = self.repo(CHAIN)
        out = self.chief(root, "impact", "--git", "HEAD")
        self.assertEqual(out.returncode, 2)
        self.assertIn("chief: error: git", out.stderr)
        self.assertNotIn("Traceback", out.stderr)

    def test_why_shows_blocking_path(self):
        root, cfg, p = self.repo(CHAIN)
        plan.block_unit(root, "a", "needs a human")
        p = plan.build_plan(root, cfg, load_plan(root))
        lines = graph.why(root, cfg, p, "c")
        self.assertEqual(lines[0], "c: waits")
        self.assertIn("path: c -> b -> a (blocked: needs a human)", lines)
        self.assertEqual(graph.why(root, cfg, p, "d"), ["d: ready"])
        with self.assertRaises(core.ChiefError):
            graph.why(root, cfg, p, "zzz")
        (root / ".chief" / "plan.json").write_text(json.dumps(p))
        self.assertIn("path: c -> b -> a", self.chief(root, "why", "c").stdout)

    def test_post_edit_note_names_impact(self):
        root, cfg, p = self.repo(CHAIN)
        payload = {"tool_input": {"file_path": str(root / "py/a.py")}, "cwd": str(root)}
        out = hooks.hook_output("post-edit", payload, root)
        self.assertIn("Impact: 2 dependent units re-verify: b, c", out["hookSpecificOutput"]["additionalContext"])
        payload["tool_input"]["file_path"] = str(root / "py/c.py")
        self.assertNotIn("Impact", hooks.hook_output("post-edit", payload, root)["hookSpecificOutput"]["additionalContext"])
        (root / ".chief" / "plan.json").write_text("{")
        payload["tool_input"]["file_path"] = str(root / "py/a.py")
        self.assertNotIn("Impact", hooks.hook_output("post-edit", payload, root)["hookSpecificOutput"]["additionalContext"])

    def test_graphify_edges_keep_extracted_code_links(self):
        files = {"Sources/A.swift": "struct A {}\n", "Sources/B.swift": "struct B {}\n"}
        tmp, root, cfg = build(files, ["Sources"])
        self.addCleanup(tmp.cleanup)
        cfg["canonical"] = "rust"
        cfg["languages"]["swift"] = {"ext": [".swift"], "name": "swift"}
        node = lambda i, f: {"id": i, "source_file": f}  # noqa: E731
        link = lambda s, t, rel, conf: {"source": s, "target": t, "relation": rel, "confidence": conf}  # noqa: E731
        graph_json = root / "graph.json"

        def run(links):
            graph_json.write_text(json.dumps({"nodes": [node("a1", "Sources/A.swift"), node("b1", "Sources/B.swift"),
                                                        node("z", None), node("o", "/else/where/C.swift")],
                                              "links": links}))
            return {u["name"]: u for u in plan.build_plan(root, cfg, None, "graph.json")["units"]}

        u = run([link("a1", "b1", "calls", "EXTRACTED")])
        self.assertEqual(u["A"]["deps"], ["B"])
        self.assertEqual(u["A"]["edges"], [{"to": "B", "via": "graphify", "evidence": "graphify calls"}])
        for bad in (link("a1", "b1", "calls", "INFERRED"), link("a1", "b1", "semantically_similar_to", "EXTRACTED"),
                    link("a1", "z", "calls", "EXTRACTED"), link("a1", "o", "calls", "EXTRACTED"),
                    link("a1", "a1", "calls", "EXTRACTED")):
            self.assertEqual(run([bad])["A"]["deps"], [])
        loop = [link("a1", "a1", "calls", "EXTRACTED")]
        graph_json.write_text(json.dumps({"nodes": [node("a1", "Sources/A.swift")], "edges": loop}))
        plan.build_plan(root, cfg, None, "graph.json")
        graph_json.write_text("[")
        with self.assertRaises(core.ChiefError) as cm:
            plan.build_plan(root, cfg, None, "graph.json")
        self.assertIn("graph.json", str(cm.exception))

    def test_graphify_survives_replan(self):
        files = {"Sources/A.swift": "struct A {}\n", "Sources/B.swift": "struct B {}\n"}
        tmp, root, cfg = build(files, ["Sources"])
        self.addCleanup(tmp.cleanup)
        (root / ".chief").mkdir()
        (root / ".chief" / "config.json").write_text(json.dumps(
            {"canonical": "rust", "sources": ["Sources"], "languages": {"swift": {"ext": [".swift"]}}}))
        (root / "graph.json").write_text(json.dumps({
            "nodes": [{"id": "a", "source_file": "Sources/A.swift"}, {"id": "b", "source_file": "Sources/B.swift"}],
            "links": [{"source": "a", "target": "b", "relation": "calls", "confidence": "EXTRACTED"}]}))
        exe = Path(core.__file__).resolve().parent.parent / "bin" / "chief"

        def chief(*a):
            return subprocess.run([sys.executable, str(exe), *a], cwd=root, capture_output=True, text=True)

        self.assertEqual(chief("plan", "--edges", "graph.json").returncode, 0)
        out = chief("plan")
        self.assertEqual(out.returncode, 0, out.stderr)
        p = load_plan(root)
        self.assertEqual(p["graphify"], "graph.json")
        self.assertEqual({u["name"]: u["deps"] for u in p["units"]}["A"], ["B"])
        (root / "graph.json").unlink()
        out = chief("plan")
        self.assertIn("graphify: graph.json missing; its edges were dropped", out.stdout)
        p = load_plan(root)
        self.assertNotIn("graphify", p)
        self.assertEqual({u["name"]: u["deps"] for u in p["units"]}["A"], [])

    def test_graphify_does_not_second_guess_scanned_languages(self):
        tmp, root, cfg = build({"py/a.py": "x = 1\n", "py/b.py": "y = 1\n"}, ["py"])
        self.addCleanup(tmp.cleanup)
        cfg["canonical"] = "rust"
        (root / "graph.json").write_text(json.dumps({
            "nodes": [{"id": "a", "source_file": "py/a.py"}, {"id": "b", "source_file": "py/b.py"}],
            "links": [{"source": "a", "target": "b", "relation": "calls", "confidence": "EXTRACTED"}]}))
        u = {u["name"]: u for u in plan.build_plan(root, cfg, None, "graph.json")["units"]}
        self.assertEqual(u["a"]["deps"], [])


class MapTest(QueryTest):
    def html(self, root, cfg, p):
        return graph.render_map(root, cfg, p)

    def data(self, text):
        raw = text.split('<script id="plan" type="application/json">')[1].split("</script>")[0]
        return json.loads(raw)

    def test_map_is_self_contained(self):
        root, cfg, p = self.repo({**CHAIN, "py/e.py": "z = 1\n"})
        out = self.html(root, cfg, p)
        self.assertNotIn("http://", out)
        self.assertNotIn("https://", out)
        for n in "abcde":
            self.assertIn(f'"name": "{n}"', out)
        self.assertIn("0/5 units migrated", out)
        self.assertIn('<div class="eyebrow">chief map \u00b7 .chief/plan.json \u00b7 canonical: javascript</div>', out)

    def test_map_escapes_script_close(self):
        root, cfg, p = self.repo(CHAIN)
        p["units"][0]["why"] = "</script><b>x"
        out = self.html(root, cfg, p)
        template = Path(graph.__file__).with_name("map.html").read_text()
        self.assertEqual(out.count("</script>"), template.count("</script>"))
        self.assertNotIn("<b>x", out)
        self.assertEqual(self.data(out)["units"][0]["why"], "</script><b>x")

    def test_map_uses_live_status(self):
        root, cfg, p = self.repo({**CHAIN, "js/a.js": "export const x = 1;\n"})
        for u in p["units"]:  # plan.json written before a was migrated: everything above a waits
            u["status"] = "waits" if u["name"] in "bc" else u["status"]
        (root / ".chief/units/a").mkdir(parents=True)
        (root / ".chief/units/a/unit.json").write_text('{"source": "py/a.py", "target": "js/a.js"}')
        sha = core.side_hash(root, core.load_unit(root, "a"), "source")
        core.write_jsonl(root / ".chief/units/a/cases.jsonl", [
            {"$chief": {"version": 1, "source": "py/a.py", "source_sha256": sha}},
            {"call": {"fn": "f", "args": []}, "expect": {"ok": 1}}])
        out = self.html(root, cfg, p)
        status = {u["name"]: u["status"] for u in self.data(out)["units"]}
        self.assertEqual((status["a"], status["b"], status["c"]), ("done", "ready", "waits"))
        self.assertIn("1/4 units migrated", out)
        self.assertEqual(self.data(out)["next"], plan.next_unit(root, cfg, p)["name"])

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_map_script_parses(self):
        root, cfg, p = self.repo(CHAIN)
        out = self.html(root, cfg, p)
        scripts = [b for a, b in re.findall(r"<script(\s[^>]*)?>(.*?)</script>", out, flags=16) if "json" not in (a or "")]
        self.assertEqual(len(scripts), 1)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "map.js"
            f.write_text(scripts[0])
            run = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_map_cli_default_and_out(self):
        root, cfg, p = self.repo(CHAIN)
        out = self.chief(root, "map")
        self.assertEqual(out.returncode, 0, out.stderr)
        want = (root / ".chief" / "map.html")
        self.assertEqual(Path(out.stdout.strip()).resolve(), want.resolve())
        self.assertIn("<title>chief map", want.read_text())
        out = self.chief(root, "map", "--out", "sub/m.html")
        self.assertEqual(Path(out.stdout.strip()).resolve(), (root / "sub" / "m.html").resolve())
        self.assertTrue((root / "sub" / "m.html").is_file())

    def test_impact_without_files_is_usage_error(self):
        root, cfg, p = self.repo(CHAIN)
        out = self.chief(root, "impact")
        self.assertEqual(out.returncode, 2)
        self.assertIn("chief impact: give FILE... or --git BASE", out.stderr)

    def test_impact_git_skips_canonical_files(self):
        root, cfg, p = self.repo(CHAIN, canonical="rust")
        (root / "dest" / "src").mkdir(parents=True)
        (root / "dest" / "src" / "lib.rs").write_text("// x\n")
        (root / "py" / "new.py").write_text("z = 1\n")
        ident = ["-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", *ident, "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", *ident, "add", "-A"], cwd=root, check=True)
        subprocess.run(["git", *ident, "commit", "-qm", "x"], cwd=root, check=True, capture_output=True)
        (root / "dest" / "src" / "lib.rs").write_text("// y\n")
        (root / "py" / "new2.py").write_text("z = 1\n")
        out = self.chief(root, "impact", "--git", "HEAD").stdout
        self.assertNotIn("lib.rs", out)
        self.assertIn("py/new2.py: not in any unit", out)

    def test_graphify_path_outside_repo_rejected(self):
        root, cfg, p = self.repo(CHAIN)
        with self.assertRaisesRegex(core.ChiefError, "graphify path must be inside the repo: ../graph.json"):
            plan.build_plan(root, cfg, None, "../graph.json")
        out = self.chief(root, "plan", "--edges", "../graph.json")
        self.assertEqual(out.returncode, 2)
        self.assertIn("graphify path must be inside the repo", out.stderr)
