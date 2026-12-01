"""Protocol v2 values: tables, tensors, times, maps, ignore paths."""
from __future__ import annotations

import base64
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from chieflib.values import diff_path, report_mismatches, same_answer  # noqa: E402

HAS_NODE = shutil.which("node") is not None


def ok(v):
    return {"ok": v}


F = {"fn": "f"}


def agree(call, want, got, cmp):
    """same_answer, checked against diff_path: it names a path exactly when the answers differ."""
    same = same_answer(call, want, got, cmp)
    path = diff_path(call, want, got, cmp)
    assert (path is None) == same, (want, got, cmp, path)
    return same


def match(a, b, cmp=None):
    return agree(F, ok(a), ok(b), cmp or {})


def tensor(dtype, shape, *vals):
    code = {"f32": "f", "i32": "i"}[dtype]
    data = base64.b64encode(struct.pack(f"<{len(vals)}{code}", *vals)).decode()
    return {"$tensor": {"dtype": dtype, "shape": shape, "data": data}}


def drive(driver, mod, calls):
    proc = subprocess.run(driver, input="".join(json.dumps(c) + "\n" for c in calls), capture_output=True, text=True, check=True)
    return [json.loads(line) for line in proc.stdout.splitlines()][:-1]


class ValuesTest(unittest.TestCase):
    def test_time_instants_compare_across_offsets(self):
        a = {"$time": "2026-01-01T05:00:00+05:00"}
        b = {"$time": "2026-01-01T00:00:00Z"}
        c = {"$time": "2026-01-01T00:00:00"}
        self.assertTrue(match(a, b) and match(a, c) and match(b, c))
        self.assertFalse(match(a, {"$time": "2026-01-01T00:00:01Z"}))

    def test_time_fractions_and_offsets_normalize(self):
        want = {"$time": "2026-01-01T00:00:00.100000+05:30"}
        for t in ("2026-01-01T00:00:00.1+0530", "2026-01-01T00:00:00.100000000+05:30", "2026-01-01T00:00:00.1+05:30"):
            self.assertTrue(match(want, {"$time": t}), t)
        self.assertTrue(match({"$time": "2026-01-01T00:00:00.123456789Z"}, {"$time": "2026-01-01T00:00:00.123456Z"}))
        self.assertFalse(match(want, {"$time": "2026-01-01T00:00:00.1+0500"}))

    def test_tables_are_bags_unless_ordered(self):
        t = lambda rows, cols=("n", "s"): {"$table": {"columns": list(cols), "rows": rows}}  # noqa: E731
        a, b = t([[1, "a"], [2, "b"]]), t([[2, "b"], [1, "a"]])
        self.assertTrue(match(a, b))
        self.assertFalse(match(a, b, {"ordered_tables": True}))
        self.assertFalse(match(a, t([[1, "a"], [2, "b"]], ("n", "t"))))

    def test_tensor_tolerance_and_shape(self):
        a = tensor("f32", [2, 2], 1.0, 2.0, 3.0, 4.0)
        b = tensor("f32", [2, 2], 1.0 + 1e-7, 2.0, 3.0, 4.0)
        self.assertFalse(match(a, b))
        self.assertTrue(match(a, b, {"rel_tol": 1e-5}))
        self.assertFalse(match(a, tensor("f32", [4], 1.0, 2.0, 3.0, 4.0)))
        self.assertFalse(match(a, tensor("i32", [2, 2], 1, 2, 3, 4)))

    def test_map_pairs_are_a_set(self):
        pairs = [[[1, 2], "a"], [[0, 0], "b"]]
        self.assertTrue(match({"$map": pairs}, {"$map": pairs[::-1]}))
        self.assertFalse(match({"$map": pairs}, {"$map": pairs[:1]}))

    def test_ignore_paths(self):
        want = {"body": {"created_at": "x", "n": 1}, "items": [{"id": 1, "v": 1}, {"id": 2, "v": 2}]}
        got = {"body": {"created_at": "y", "n": 1}, "items": [{"id": 7, "v": 1}, {"id": 8, "v": 2}]}
        cmp = {"ignore": ["ok.body.created_at", "$.ok.items[*].id"]}
        self.assertFalse(match(want, got))
        self.assertTrue(match(want, got, cmp))
        got["body"]["n"] = 2
        self.assertFalse(match(want, got, cmp))

    def test_star_segment_in_ignore_paths(self):
        ans = {"ok": {"dags": {"a": {"tasks": {"x": {"kind": "P", "n": 1}, "y": {"kind": "Q", "n": 1}}}}}}
        cmp = {"ignore": ["ok.dags.*.tasks.*.kind"]}
        got = {"ok": {"dags": {"a": {"tasks": {"x": {"kind": "R", "n": 1}, "y": {"kind": "S", "n": 1}}}}}}
        self.assertTrue(same_answer({}, ans, got, cmp))
        got["ok"]["dags"]["a"]["tasks"]["y"]["n"] = 2
        self.assertFalse(same_answer({}, ans, got, cmp))
        self.assertEqual(diff_path({}, ans, got, cmp), "ok.dags.a.tasks.y.n")
        self.assertTrue(same_answer({}, {"ok": [1]}, {"ok": [1]}, {"ignore": ["ok.*.kind"]}))  # no-op on a list

    def test_world_is_compared(self):
        c = {"fn": "f"}
        self.assertTrue(same_answer(c, {"ok": 1, "world": {"db": 1}}, {"ok": 1, "world": {"db": 1}}, {}))
        self.assertFalse(same_answer(c, {"ok": 1, "world": {"db": 1}}, {"ok": 1, "world": {"db": 2}}, {}))
        self.assertFalse(same_answer(c, {"ok": 1}, {"ok": 1, "world": {"db": 1}}, {}))

    def test_report_mismatches_names_calls_without_fn(self):
        bad = [({"call": {"http": "GET /"}, "expect": {"ok": 2}}, {"ok": 1}),
               ({"call": {"fn": "f"}, "expect": {"ok": 2}}, {"ok": 1})]
        out = report_mismatches(bad, 2, "x", describe=lambda c: "d", name_of=lambda c: c.get("fn") or "http")
        self.assertIn("f 1, http 1", out)
        self.assertNotIn("None", report_mismatches(bad, 2, "x", describe=lambda c: "d"))

    def test_diff_path_names_nested_dict_list_index_and_table(self):
        t = lambda rows: {"$table": {"columns": ["a"], "rows": rows}}  # noqa: E731
        self.assertIsNone(diff_path(F, {"ok": {"x": [1]}}, {"ok": {"x": [1]}}, {}))
        self.assertEqual(diff_path(F, {"ok": {"x": {"y": 1}}}, {"ok": {"x": {"y": 2}}}, {}), "ok.x.y")
        self.assertEqual(diff_path(F, {"ok": {"l": [1, 2, 3]}}, {"ok": {"l": [1, 9, 3]}}, {}), "ok.l[1]")
        want = {"ok": {"tables": {"daily": t([[1], [2]]), "o": t([])}}}
        self.assertIsNone(diff_path(F, want, {"ok": {"tables": {"daily": t([[2], [1]]), "o": t([])}}}, {}))
        self.assertEqual(diff_path(F, want, {"ok": {"tables": {"daily": t([[1], [3]]), "o": t([])}}}, {}), "ok.tables.daily")
        self.assertEqual(diff_path(F, {"ok": [1, 2.0]}, {"ok": [1, 2.05]}, {"abs_tol": 0.1}), None)
        self.assertEqual(diff_path(F, {"ok": 1, "world": {"db": 1}}, {"ok": 1, "world": {"db": 2}}, {}), "world.db")
        self.assertEqual(diff_path(F, {"ok": {"a": 1, "b": 2}}, {"ok": {"a": 1, "b": 3}}, {"ignore": ["ok.b"]}), None)

    def test_diff_path_mirrors_same_answer_for_scenarios_and_errors(self):
        any_ = {"errors": "any"}
        call = {"new": "C"}
        w = {"ok": [{"err": "a"}, {"ok": 1}, {"ok": [1, 2]}]}
        g = {"ok": [{"err": "b"}, {"ok": 1}, {"ok": [1, 3]}]}
        self.assertEqual(diff_path(call, w, g, any_), "ok[2].ok[1]")
        self.assertFalse(agree(call, w, g, any_))
        self.assertEqual(diff_path(call, w, g, {}), "ok[0].err")
        g2 = {"ok": [{"err": "b"}, {"ok": 1}, {"ok": [1, 2]}]}
        self.assertTrue(agree(call, w, g2, any_))
        self.assertEqual(diff_path(call, {"ok": [1]}, {"ok": [1, 2]}, {}), "ok")
        self.assertTrue(agree(F, {"err": "a"}, {"err": "b"}, any_))
        self.assertFalse(agree(F, {"err": "a"}, {"err": "b"}, {}))
        self.assertEqual(diff_path(F, {"err": "a"}, {"ok": 1}, {}), "err")
        self.assertEqual(diff_path(F, {"ok": 1}, {"err": "a"}, {}), "err")
        # the err short-circuit: ok differs but both erred, so they match
        self.assertTrue(agree(F, {"err": "a", "ok": 1}, {"err": "a", "ok": 2}, {}))
        # ignore applies per step
        self.assertTrue(agree(call, {"ok": [{"ok": {"t": 1, "k": 1}}]}, {"ok": [{"ok": {"t": 2, "k": 1}}]},
                              {"ignore": ["ok.t"]}))

    def test_python_driver_v2_values(self):
        with tempfile.TemporaryDirectory() as d:
            mod = Path(d) / "m.py"
            mod.write_text(
                "from datetime import date, datetime, timezone\n"
                "def f(): return [datetime(2026, 1, 1, tzinfo=timezone.utc), date(2026, 1, 1), {(1, 2): 'a'}, {1: 'a'}]\n"
                "def g(t, m): return [type(t).__name__, type(m).__name__, list(m)]\n")
            drv = [sys.executable, str(ROOT / "drivers/python_driver.py"), str(mod)]
            arg = [{"$time": "2026-01-01T00:00:00Z"}, {"$map": [[[1, 2], "a"]]}]
            got = drive(drv, mod, [{"fn": "f", "args": []}, {"fn": "g", "args": arg}])
        self.assertEqual(got[0], {"ok": [{"$time": "2026-01-01T00:00:00+00:00"}, {"$date": "2026-01-01"},
                                          {"$map": [[[1, 2], "a"]]}, {"1": "a"}]})
        self.assertEqual(got[1], {"ok": ["datetime", "dict", [[1, 2]]]})

    def test_python_driver_dataclass_with_item_field(self):
        with tempfile.TemporaryDirectory() as d:
            mod = Path(d) / "m.py"
            mod.write_text("from dataclasses import dataclass\n@dataclass\nclass Line:\n    item: str\n    qty: int\n"
                           "def f(): return Line('a', 2)\ndef g(t): return t.isoformat()\n")
            drv = [sys.executable, str(ROOT / "drivers/python_driver.py"), str(mod)]
            got = drive(drv, mod, [{"fn": "f", "args": []},
                                   {"fn": "g", "args": [{"$time": "2026-01-01T00:00:00.123456789+0530"}]}])
        self.assertEqual(got[0], {"ok": {"item": "a", "qty": 2}})
        self.assertEqual(got[1], {"ok": "2026-01-01T00:00:00.123456+05:30"})

    @unittest.skipUnless(HAS_NODE, "node not installed")
    def test_node_driver_v2_values(self):
        with tempfile.TemporaryDirectory() as d:
            mod = Path(d) / "m.mjs"
            mod.write_text("export const f = () => [new Date(0), new Map([[1, 'a']]), new Float32Array([1.5]),"
                           " new Map([['k', 1]])];\n")
            got = drive(["node", str(ROOT / "drivers/node_driver.mjs"), str(mod)], mod, [{"fn": "f", "args": []}])
        self.assertEqual(got[0]["ok"][0], {"$time": "1970-01-01T00:00:00.000Z"})
        self.assertEqual(got[0]["ok"][1], {"$map": [[1, "a"]]})
        data = base64.b64encode(struct.pack("<f", 1.5)).decode()
        self.assertEqual(got[0]["ok"][2], {"$tensor": {"dtype": "f32", "shape": [1], "data": data}})
        self.assertEqual(got[0]["ok"][3], {"k": 1})


if __name__ == "__main__":
    unittest.main()
