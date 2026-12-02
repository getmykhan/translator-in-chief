"""Inputs at the edges the code itself names: each number in the source, one below and one above, and its short
strings, tried in every argument whose spec allows them. Read as plain text, so it works for any source language."""
from __future__ import annotations

import json
import unittest

from test_finalwave import Repo

from chieflib import core
from chieflib.kinds import module
from chieflib.specs import gen_calls

SHIP = 'def fee(weight: int, zone: str) -> int:\n    if weight > 1000 and zone == "EU":\n        return 7\n    return 2\n'


def args_of(calls, fn="fee"):
    return [c["args"] for c in calls if c.get("fn") == fn]


class LiteralTest(unittest.TestCase):
    unit = {"name": "u", "random": {"count": 5},
            "api": {"fee": {"args": [{"int": [0, 5000]}, {"str": {"chars": "ascii", "max": 4}}]}}}

    def test_each_number_and_its_neighbours_reach_an_int_argument(self):
        weights = {a[0] for a in args_of(gen_calls(self.unit, [SHIP]))}
        self.assertLessEqual({999, 1000, 1001}, weights)

    def test_a_string_the_code_compares_against_reaches_a_str_argument(self):
        self.assertIn("EU", {a[1] for a in args_of(gen_calls(self.unit, [SHIP]))})

    def test_literal_calls_pair_literals_across_arguments(self):
        self.assertIn([1001, "EU"], args_of(gen_calls(self.unit, [SHIP])))

    def test_values_the_spec_rules_out_stay_out(self):
        unit = {**self.unit, "api": {"fee": {"args": [{"int": [0, 10]}, {"str": {"chars": "digits", "max": 4}}]}}}
        for w, z in args_of(gen_calls(unit, [SHIP])):
            self.assertTrue(0 <= w <= 10, w)
            self.assertTrue(z == "" or z.isdigit(), z)

    def test_integer_width_limits_reach_an_argument_wide_enough_for_them(self):
        unit = {**self.unit, "api": {"fee": {"args": [{"int": [-2**63, 2**63 - 1]}, "bool"]}}}
        weights = {a[0] for a in args_of(gen_calls(unit, [SHIP]))}
        self.assertLessEqual({2**31 - 1, 2**31, -2**31 - 1, 2**53 + 1, 2**63 - 1, -2**63}, weights)

    def test_width_limits_stay_inside_the_spec(self):
        weights = {a[0] for a in args_of(gen_calls(self.unit, [SHIP]))}
        self.assertLessEqual(max(weights), 5000)

    def test_count_zero_turns_off_literal_calls_too(self):
        self.assertEqual(gen_calls({**self.unit, "random": {"count": 0}}, [SHIP]), [])

    def test_no_source_text_means_the_random_calls_alone(self):
        self.assertEqual(gen_calls(self.unit), gen_calls(self.unit, []))
        self.assertEqual(len(gen_calls(self.unit)), 5)


class ModuleLiteralTest(Repo):
    canonical = "python"

    def test_a_module_units_calls_hold_its_sources_literals(self):
        root, cfg = self.repo({"py/a.py": SHIP, "port/a.py": SHIP})
        d = core.unit_dir(root, "a")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"source": "py/a.py", "target": "port/a.py", **LiteralTest.unit}))
        weights = {a[0] for a in args_of(module.calls(root, cfg, core.load_unit(root, "a")))}
        self.assertLessEqual({999, 1000, 1001}, weights)


class AddRangeTest(Repo):
    canonical = "python"

    def test_add_stretches_number_ranges_past_the_codes_largest_number(self):
        root, _ = self.repo({"py/a.py": SHIP.replace("1000", "5000")})
        out = self.chief(root, "add", "py/a.py", "--target", "port/a.py")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        spec = json.loads((core.unit_dir(root, "a") / "unit.json").read_text())["api"]["fee"]["args"][0]
        lo, hi = spec["int"]
        self.assertLessEqual(lo, -5001)
        self.assertGreaterEqual(hi, 5001)
