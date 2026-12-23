"""Objects a function hands back: public fields as values, scenarios that start from a function, steps on a step's result."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_values import ROOT, agree, drive  # noqa: E402

from chieflib.gate import blind  # noqa: E402
from chieflib.specs import gen_calls, twists  # noqa: E402
from chieflib.values import describe  # noqa: E402

PY = """
class Language:
    def __init__(self, lang, prob):
        self.lang, self.prob, self._seen = lang, prob, 0
        self.show = lambda: lang

class Point:
    __slots__ = ("x", "y", "_z")
    def __init__(self, x, y):
        self.x, self.y, self._z = x, y, 0

class Counter:
    def __init__(self, start):
        self.n = start
    def add(self, k):
        self.n += k
        return self.n
    def spawn(self):
        return Counter(self.n * 10)

def detect(text): return [Language("en", 0.5), Language(text, 0.25)]
def point(): return Point(1, 2)
def literal(): return {"_id": 1, "name": "a"}
def opaque(): return iter([1])
def fn(): return len
def make(start):
    if start < 0:
        raise ValueError("neg")
    return Counter(start)
async def amake(start): return Counter(start)
"""

JS = """
export class Language { constructor(lang, prob) { this.lang = lang; this.prob = prob; this._seen = 0; this.show = () => lang; } }
export class Point { constructor(x, y) { this.x = x; this.y = y; this._z = 0; } }
export class Counter {
  constructor(start) { this.n = start; }
  add(k) { this.n += k; return this.n; }
  spawn() { return new Counter(this.n * 10); }
}
export const detect = (text) => [new Language('en', 0.5), new Language(text, 0.25)];
export const point = () => new Point(1, 2);
export const literal = () => ({ _id: 1, name: 'a' });
export const fn = () => Math.max;
export const make = (start) => { if (start < 0) throw new ValueError('neg'); return new Counter(start); };
export const amake = async (start) => new Counter(start);
class ValueError extends Error {}
"""

KEPT = {"ok": {"$obj": True}}
CALLS = [
    {"fn": "detect", "args": ["fr"]},
    {"fn": "point", "args": []},
    {"fn": "literal", "args": []},
    {"fn": "fn", "args": []},
    {"fn": "make", "args": [2], "ops": [["add", [3]], ["add", [1]]]},
    {"fn": "make", "args": [-1], "ops": [["add", [1]]]},
    {"fn": "make", "args": [1], "ops": [["spawn", []], ["add", [5], 1], ["add", [1]], ["add", [1], 1]]},
    {"new": "Counter", "args": [1], "ops": [["spawn", []], ["add", [2], 1]]},
    {"fn": "amake", "args": [4], "ops": [["add", [1]]]},
    {"fn": "make", "args": [1], "ops": [["add", [1], 7]]},
]
WANT = [
    {"ok": [{"lang": "en", "prob": 0.5}, {"lang": "fr", "prob": 0.25}]},
    {"ok": {"x": 1, "y": 2}},
    {"ok": {"_id": 1, "name": "a"}},
    None,  # a bare function: unencodable, named per language
    {"ok": [{"ok": 5}, {"ok": 6}]},
    {"err": "ValueError"},
    {"ok": [KEPT, {"ok": 15}, {"ok": 2}, {"ok": 16}]},
    {"ok": [KEPT, {"ok": 12}]},
    {"ok": [{"ok": 5}]},
    {"ok": [{"err": "chief:protocol"}]},
]


class ObjectsTest(unittest.TestCase):
    def check(self, got, unencodable):
        for call, want, answer in zip(CALLS, WANT, got):
            with self.subTest(call=call):
                self.assertEqual(answer, want if want is not None else {"err": unencodable})

    def test_python_driver(self):
        with tempfile.TemporaryDirectory() as d:
            mod = Path(d) / "m.py"
            mod.write_text(PY)
            got = drive([sys.executable, str(ROOT / "drivers/python_driver.py"), str(mod)], mod, CALLS)
        self.check(got, "chief:unencodable:builtin_function_or_method")

    def test_python_driver_refuses_objects_without_fields(self):
        with tempfile.TemporaryDirectory() as d:
            mod = Path(d) / "m.py"
            mod.write_text(PY)
            got = drive([sys.executable, str(ROOT / "drivers/python_driver.py"), str(mod)], mod,
                        [{"fn": "opaque", "args": []}])
        self.assertEqual(got, [{"err": "chief:unencodable:list_iterator"}])

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_node_driver(self):
        with tempfile.TemporaryDirectory() as d:
            mod = Path(d) / "m.mjs"
            mod.write_text(JS)
            got = drive(["node", str(ROOT / "drivers/node_driver.mjs"), str(mod)], mod, CALLS)
        self.check(got, "chief:unencodable:function")


class ScenarioFromFunctionTest(unittest.TestCase):
    CALL = {"fn": "make", "args": [1], "ops": [["spawn", []], ["add", [2], 1]]}

    def test_steps_compare_one_by_one(self):
        want, got = {"ok": [{"err": "a"}, {"ok": 1}]}, {"ok": [{"err": "b"}, {"ok": 1}]}
        self.assertTrue(agree(self.CALL, want, got, {"errors": "any"}))
        self.assertFalse(agree(self.CALL, want, got, {}))

    def test_describe_names_the_function_and_its_steps(self):
        self.assertEqual(describe(self.CALL), "make[1] then spawn[], add[2] on step 1")

    def test_a_driver_limit_inside_a_step_is_blind(self):
        case = {"call": self.CALL, "expect": {"ok": [{"err": "chief:unencodable:Detector"}, {"ok": 1}]}}
        self.assertEqual(blind(case), [("make", "chief:unencodable:Detector")])

    def test_a_function_entry_with_methods_generates_scenarios(self):
        unit = {"name": "u", "api": {
            "make": {"args": [{"int": [0, 3]}], "methods": {"add": [{"int": [0, 3]}]}, "ops": [1, 2], "count": 5},
            "Counter": {"new": [{"int": [0, 3]}], "methods": {"add": [{"int": [0, 3]}]}, "count": 2}}}
        calls = gen_calls(unit)
        made = [c for c in calls if c.get("fn") == "make"]
        self.assertEqual(len(made), 5)
        self.assertTrue(all(1 <= len(c["ops"]) <= 2 and c["ops"][0][0] == "add" for c in made))
        self.assertEqual(len([c for c in calls if c.get("new") == "Counter"]), 2)

    def test_twists_move_step_arguments_only(self):
        out = twists([self.CALL], set(), set(), lambda c: c["fn"])
        self.assertTrue(out)
        for c in out:
            self.assertEqual([op[0] for op in c["ops"]], ["spawn", "add"])
            self.assertEqual(c["ops"][1][2], 1)


if __name__ == "__main__":
    unittest.main()
