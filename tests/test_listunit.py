"""List mode receives the unit: coverage, `chief add` and plan apply each pass its name to the driver."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from chieflib import core, plan  # noqa: E402
from chieflib.kinds import get_kind  # noqa: E402

# A fake driver whose listing depends on the unit it is asked about, from the environment and from argv.
FAKE = '''
import json, os, sys
unit = os.environ.get("CHIEF_UNIT", "")
spec = [{"name": "x", "spec": {"int": [0, 9]}}]
print(json.dumps({"functions": {"env_" + unit: spec, "arg_" + (sys.argv[1] if len(sys.argv) > 1 else ""): spec}, "classes": {}}))
'''


class ListReceivesUnit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / ".chief").mkdir()
        (self.root / "fake.py").write_text(FAKE)
        (self.root / "a.fk").write_text("source\n")
        (self.root / "b.fk").write_text("target\n")
        self.config = {"version": 1, "canonical": "fake", "sources": ["fake"], "exempt": {}, "people": {},
                       "languages": {"fake": {"ext": [".fk"], "driver": f"{sys.executable} fake.py {{unit}}"}}}
        (self.root / ".chief" / "config.json").write_text(json.dumps(self.config))
        self.cfg = core.load_config(self.root)

    def test_coverage_passes_the_unit(self):
        u = {"name": "u1", "source": "a.fk", "target": "b.fk"}
        self.assertEqual(get_kind(u).coverage(self.root, self.cfg, u, []), ["env_u1", "arg_u1"])

    def test_add_passes_the_unit(self):
        exe = ROOT / "bin" / "chief"
        done = subprocess.run([sys.executable, str(exe), "add", "a.fk", "--target", "b.fk", "--name", "u2"],
                              cwd=self.root, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        api = json.loads((self.root / ".chief/units/u2/unit.json").read_text())["api"]
        self.assertEqual(sorted(api), ["arg_u2", "env_u2"])

    def test_plan_apply_passes_the_unit(self):
        unit = {"name": "p", "kind": "module", "files": ["a.fk"], "deps": [], "status": "ready", "target": "b.fk"}
        plan.apply_plan(self.root, self.cfg, {"units": [unit]})
        api = json.loads((self.root / ".chief/units/p/unit.json").read_text())["api"]
        self.assertEqual(sorted(api), ["arg_p", "env_p"])

    def test_plan_apply_survives_a_failing_build(self):
        (self.root / "c.fk").write_text("source\n")
        lang = {**self.cfg["languages"]["fake"], "name": "badbuild", "build": "exit 1"}
        cfg = {**self.cfg, "languages": {"fake": lang}}
        units = [{"name": n, "kind": "module", "files": [f], "deps": [], "status": "ready", "target": "b.fk"}
                 for n, f in (("p1", "a.fk"), ("p2", "c.fk"))]
        plan.apply_plan(self.root, cfg, {"units": units})
        for n in ("p1", "p2"):
            api = json.loads((self.root / f".chief/units/{n}/unit.json").read_text())["api"]
            self.assertEqual(list(api), ["TODO"])


if __name__ == "__main__":
    unittest.main()
