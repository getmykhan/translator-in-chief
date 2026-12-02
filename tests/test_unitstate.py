"""One view of a unit's state: next, why, the map and the gate agree on blocked units and units waiting on a person."""
from __future__ import annotations

import json
import unittest

from test_finalwave import Repo

from chieflib import core, gate, graph, plan


class UnitStateTest(Repo):
    def ported_with_skip(self, root, name, source, target):
        """Ported and verified; the only open item is a skip nobody approved."""
        self.migrate(root, name, source, target)
        path = core.unit_dir(root, name) / "unit.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "skip": {"g": "random output"}}))

    def test_unit_waiting_on_a_skip_approval_is_not_next(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n", "py/b.py": "import a\n"})
        self.ported_with_skip(root, "a", "py/a.py", "js/a.js")
        p = self.replan(root, cfg)
        self.assertEqual(graph.live_status(root, cfg, p), {"a": "needs-approval", "b": "ready"})
        self.assertEqual(plan.next_unit(root, cfg, p)["name"], "b")
        self.assertIn("chief exempt a::g --approve", "\n".join(graph.why(root, cfg, p, "a")))

    def test_empty_queue_names_units_waiting_on_a_person(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.ported_with_skip(root, "a", "py/a.py", "js/a.js")
        self.replan(root, cfg)
        out = self.chief(root, "next").stdout
        self.assertIn("queue empty", out)
        self.assertIn("1 unit waits on a person: a", out)

    def test_gate_reports_a_blocked_unit_by_its_reason(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.replan(root, cfg)
        plan.block_unit(root, "a", "needs Flask")
        d = core.unit_dir(root, "a")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"kind": "module", "sources": ["py/a.py"], "target": "js/a.js",
                                                 "api": {"TODO": "describe the public API"}}))
        problems = [p for p in gate.pending(root, cfg) if p.startswith("a:")]
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("a: blocked: needs Flask"), problems[0])
        out = self.chief(root, "gate")
        self.assertEqual(out.returncode, 1)  # still red: a blocked unit is not migrated
        self.assertIn("FAIL a: blocked: needs Flask", out.stdout)

    def test_gate_reports_a_blocked_unit_that_has_no_unit_dir(self):
        root, cfg = self.repo({"py/a.py": "x = 1\n"})
        self.replan(root, cfg)
        plan.block_unit(root, "a", "needs Flask")
        self.assertFalse(core.unit_dir(root, "a").exists())
        problems = [p for p in gate.pending(root, cfg) if p.startswith("a:")]
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("a: blocked: needs Flask"), problems[0])
        self.assertEqual(self.chief(root, "gate").returncode, 1)


if __name__ == "__main__":
    unittest.main()
