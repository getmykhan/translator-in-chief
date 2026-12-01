"""Unit kinds, multi-file sources and targets, assets."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from chieflib.cli import cmd_record  # noqa: E402
from chieflib.core import ChiefError, load_config, sha256, side_hash, unit_files  # noqa: E402
from chieflib.gate import pending  # noqa: E402
from chieflib.kinds import get_kind  # noqa: E402

A = "def a(x: int) -> int:\n    return x + 1\n"
B = "def b(x: int) -> int:\n    return x * 2\n"
JS = "export const a = (x) => x + 1;\nexport const b = (x) => x * 2;\n"


class KindsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.dir.name)
        (self.repo / "py/pkg").mkdir(parents=True)
        (self.repo / "js").mkdir()
        (self.repo / "py/pkg/a.py").write_text(A)
        (self.repo / "py/pkg/b.py").write_text(B)
        (self.repo / "py/weights.json").write_text("[1]")
        (self.repo / "js/m.mjs").write_text(JS)
        (self.repo / ".chief").mkdir()
        (self.repo / ".chief/config.json").write_text(json.dumps({"canonical": "javascript", "sources": ["py"]}))

    def tearDown(self):
        self.dir.cleanup()

    def unit(self, **fields):
        udir = self.repo / ".chief/units/m"
        udir.mkdir(parents=True, exist_ok=True)
        fields.setdefault("target", "js/m.mjs")
        fields["api"] = {"a": {"args": [{"int": [0, 9]}]}}
        fields["random"] = {"seed": 1, "count": 5}
        (udir / "unit.json").write_text(json.dumps(fields))
        (udir / "inputs.jsonl").write_text("")
        return {**fields, "name": "m"}

    def record(self):
        cfg = load_config(self.repo)
        class Args: unit = "m"  # noqa: E701
        self.assertEqual(cmd_record(self.repo, cfg, Args), 0)
        return cfg

    def test_sources_glob_hash_goes_stale_when_any_file_changes(self):
        self.unit(sources=["py/pkg/*.py"])
        cfg = self.record()
        self.assertFalse([p for p in pending(self.repo, cfg, check_stamps=False) if "changed since" in p])
        (self.repo / "py/pkg/b.py").write_text(B + "# edit\n")
        self.assertTrue(any("changed since its cases were recorded" in p for p in pending(self.repo, cfg, check_stamps=False)))

    def test_upstream_edit_makes_dependent_stale(self):
        # m's source depends on b.py through the plan's graph; editing b.py must turn status red for m,
        # even though m's own source is unchanged (the Stop hook and pre-commit read pending()).
        (self.repo / ".chief/plan.json").write_text(json.dumps({"version": 1, "units": [
            {"name": "m", "files": ["py/pkg/a.py"], "deps": ["dep"], "status": "ready"},
            {"name": "dep", "files": ["py/pkg/b.py"], "deps": [], "status": "ready"}]}))
        self.unit(source="py/pkg/a.py")
        cfg = self.record()
        self.assertFalse([p for p in pending(self.repo, cfg, check_stamps=False) if "b.py" in p])
        (self.repo / "py/pkg/b.py").write_text(B + "# edit\n")
        stale = [p for p in pending(self.repo, cfg, check_stamps=False) if p.startswith("m: ")]
        self.assertEqual(len(stale), 1)
        self.assertIn("py/pkg/b.py changed since its cases were recorded", stale[0])
        self.assertIn("chief record m", stale[0])

    def test_assets_count_toward_the_source_hash(self):
        self.unit(source="py/pkg/a.py", assets=["py/weights.json"])
        cfg = self.record()
        (self.repo / "py/weights.json").write_text("[2]")
        self.assertTrue(any("changed since its cases were recorded" in p for p in pending(self.repo, cfg, check_stamps=False)))

    def test_single_source_hash_is_unchanged(self):
        u = {"name": "m", "source": "py/pkg/a.py"}
        self.assertEqual(side_hash(self.repo, u, "source"), sha256(self.repo / "py/pkg/a.py"))

    def test_glob_matching_nothing_names_the_glob(self):
        with self.assertRaisesRegex(ChiefError, r"py/missing/\*\.py matches no files"):
            unit_files(self.repo, {"name": "m", "sources": ["py/missing/*.py"]}, "source")

    def test_unknown_kind_is_refused(self):
        with self.assertRaisesRegex(ChiefError, "unknown unit kind 'lambda'"):
            get_kind({"name": "x", "kind": "lambda"})


if __name__ == "__main__":
    unittest.main()
