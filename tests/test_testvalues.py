"""The values a team's own tests pass a function become calls chief records, whatever language the tests are in.
chief reads test files as plain text: the indented block around each line that names the function gives the values,
and each one lands in every argument of a matching type, even where the api spec lists other values."""
from __future__ import annotations

import json
import unittest

from test_finalwave import Repo

from chieflib import core, specs

SRC = "def before(s, other=None):\n    return isinstance(s, str) and s[:1] == '0'\n"
JS_TEST = """import before from '../py/when';

describe('before', () => {
  it('reads US dates', () => {
    expect(before('08/04/2011')).toBe(true);
  });
});

describe('after', () => {
  it('is someone else', () => {
    expect(after('zzz-not-mine')).toBe(true);
  });
});
"""
HASKELL_TEST = """module Main where

main :: IO ()
main = hspec $ do
  describe "before" $
    it "reads US dates" $
      before "07/04/2010" `shouldBe` True
  describe "after" $
    it "is someone else" $
      after "yyy-not-mine" `shouldBe` True
"""


class BlocksTest(unittest.TestCase):
    def test_the_block_around_a_mention_gives_its_values(self):
        text = specs.test_blocks(JS_TEST, ["before"])
        self.assertIn("08/04/2011", text)
        self.assertNotIn("zzz-not-mine", text)

    def test_haskell_reads_the_same_way(self):
        text = specs.test_blocks(HASKELL_TEST, ["before"])
        self.assertIn("07/04/2010", text)
        self.assertNotIn("yyy-not-mine", text)

    def test_names_match_whole_identifiers_in_any_case_style(self):
        self.assertIn("1", specs.test_blocks("func TestIsBefore() {\n  check(\"1\")\n}\n", ["isBefore"]))
        self.assertIn("2", specs.test_blocks("def test_is_before():\n    check('2')\n", ["isBefore"]))
        self.assertEqual(specs.test_blocks("it('is this email ok', () => {\n  check('3')\n})\n", ["isEmail"]), "")


class TypedPoolTest(unittest.TestCase):
    def test_a_string_argument_takes_test_strings_even_when_its_spec_lists_others(self):
        self.assertEqual(specs.typed_pool({"enum": ["2011-08-04"]}, {7}, {"08/04/2011"}), ["08/04/2011"])
        self.assertEqual(specs.typed_pool({"oneof": [{"str": {"chars": "digits"}}, "null"]}, set(), {"a b"}), ["a b"])

    def test_numbers_go_to_number_arguments_and_records_take_nothing(self):
        self.assertEqual(specs.typed_pool({"int": [0, 3]}, {7, 2.5}, {"x"}), [7])
        self.assertEqual(specs.typed_pool({"float": [0, 1]}, {7, 2.5}, set()), [2.5, 7])
        self.assertEqual(specs.typed_pool({"record": {"a": "bool"}}, {7}, {"x"}), [])


class RecordTest(Repo):
    """A Python module whose tests sit in JavaScript and Haskell files: chief records the values both test files pass."""
    canonical = "javascript"

    def test_record_holds_the_values_the_tests_pass(self):
        root, _ = self.repo({"py/when.py": SRC, "tests/when.test.js": JS_TEST, "test/Spec.hs": HASKELL_TEST})
        d = core.unit_dir(root, "when")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"source": "py/when.py", "target": "js/when.js",
                                                 "api": {"before": {"args": [{"enum": ["2011-08-04"]}], "count": 5}}}))
        out = self.chief(root, "record", "when")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        args = [json.loads(line)["call"]["args"] for line in (d / "cases.jsonl").read_text().splitlines()[1:]]
        self.assertIn(["08/04/2011"], args)
        self.assertIn(["07/04/2010"], args)
        self.assertNotIn(["zzz-not-mine"], args)
        self.assertNotIn(["yyy-not-mine"], args)


if __name__ == "__main__":
    unittest.main()


class IsTestTest(unittest.TestCase):
    def test_test_files_in_any_language(self):
        from chieflib.core import is_test
        for rel in ("tests/x.py", "test/Spec.hs", "spec/user_spec.rb", "Tests/AppTests/FooTests.swift",
                    "src/test/java/FooTest.java", "lib/foo_test.go", "lib/foo.test.js", "test_foo.py",
                    "lib/user_spec.rb", "src/test/kotlin/FooTest.kt", "Foo.Tests/BarTests.cs",
                    "lib/foo_test.exs", "conftest.py", "__tests__/a.ts"):
            self.assertTrue(is_test(rel), rel)
        for rel in ("src/latest.py", "src/contest.js", "lib/manifest.rb", "src/Protest.hs",
                    "src/attestation.go", "lib/testing.py", "src/specs.ts",
                    "pkg/validation/spec/schema.go", "src/SecretKeySpec.java"):
            self.assertFalse(is_test(rel), rel)
