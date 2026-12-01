"""The command kind: args, stdin and files in; exit code, stdout, files and tables out."""
from __future__ import annotations

import contextlib
import io
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from chieflib.cli import cmd_record, cmd_verify  # noqa: E402
from chieflib.core import ChiefError, load_cases, load_config  # noqa: E402
from chieflib.kinds import command  # noqa: E402
from chieflib.specs import gen  # noqa: E402
from chieflib.values import read_table  # noqa: E402

SRC = """import csv, os, sys
tot = {}
for r in csv.DictReader(open(sys.argv[sys.argv.index("--in") + 1] + "/orders.csv")):
    tot[r["day"]] = tot.get(r["day"], 0) + int(r["amount"])
out = sys.argv[sys.argv.index("--out") + 1] + "/daily"
os.makedirs(out)
w = open(out + "/part-00000.csv", "w")
w.write("day,total\\n")
for d, t in tot.items():
    w.write(f"{d},{t}\\n")
w.close()
open(out + "/_SUCCESS", "w").close()
open(out + "/.part-00000.csv.crc", "w").write("x")
print("done")
"""
CASE = {"args": [], "stdin": "", "files": {"orders.csv": "day,amount\na,1\nb,2\na,3\n"}, "env": {}}


class Args:
    unit = "job"
    impl = None
    repeat = None


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.dir.name)
        (self.repo / "jobs").mkdir()
        (self.repo / "jobs/src.py").write_text(SRC)
        (self.repo / "jobs/good.py").write_text(SRC.replace("tot.items()", "reversed(list(tot.items()))"))
        (self.repo / "jobs/bad.py").write_text(SRC.replace('+ int(r["amount"])', "+ 1"))
        (self.repo / ".chief").mkdir()
        (self.repo / ".chief/config.json").write_text(json.dumps({"canonical": "python"}))
        self.cfg = load_config(self.repo)

    def tearDown(self):
        self.dir.cleanup()

    def unit(self, target="jobs/good.py", run=None, **extra):
        udir = self.repo / ".chief/units/job"
        udir.mkdir(parents=True, exist_ok=True)
        u = {"kind": "command", "sources": ["jobs/src.py"], "target": target,
             "run": run or {"source": "python3 jobs/src.py --in {in} --out {out}",
                            "target": f"python3 {target} --in {{in}} --out {{out}}"},
             "outputs": {"tables": {"daily": {"path": "daily", "format": "csv"}}}, **extra}
        (udir / "unit.json").write_text(json.dumps(u))
        (udir / "inputs.jsonl").write_text(json.dumps(CASE) + "\n")
        return {**u, "name": "job"}

    def test_command_round_trip_with_tables(self):
        self.unit()
        self.assertEqual(cmd_record(self.repo, self.cfg, Args), 0)
        self.assertEqual(cmd_verify(self.repo, self.cfg, Args), 0)
        _, cases = load_cases(self.repo, "job")
        daily = cases[0]["expect"]["ok"]["tables"]["daily"]["$table"]
        self.assertEqual(daily["columns"], ["day", "total"])
        self.assertEqual(sorted(daily["rows"]), [["a", 4], ["b", 2]])
        self.unit(target="jobs/bad.py")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertNotEqual(cmd_verify(self.repo, self.cfg, Args), 0)
        self.assertIn("differs at: ok.tables.daily", buf.getvalue())

    def test_spark_style_dir_reads_as_one_table(self):
        d = self.repo / "t"
        d.mkdir()
        (d / "part-00000.csv").write_text("a,b\n1,x\n")
        (d / "part-00001.csv").write_text("a,b\n2,\n")
        (d / "_SUCCESS").write_text("")
        (d / "part-00000.csv.crc").write_text("junk")
        t = read_table(d, "csv", True)["$table"]
        self.assertEqual(t, {"columns": ["a", "b"], "rows": [[1, "x"], [2, None]]})
        (self.repo / "empty").mkdir()
        self.assertEqual(read_table(self.repo / "empty", "csv", True)["$table"], {"columns": [], "rows": []})

    def test_jsonl_parts_map_rows_by_key_of_the_first_object(self):
        d = self.repo / "j"
        d.mkdir()
        (d / "part-0.jsonl").write_text('{"a": 1, "b": 2}\n')
        (d / "part-1.jsonl").write_text('{"b": 4, "a": 3}\n{"a": 5}\n')
        t = read_table(d, "jsonl", True)["$table"]
        self.assertEqual(t, {"columns": ["a", "b"], "rows": [[1, 2], [3, 4], [5, None]]})
        (d / "part-2.jsonl").write_text('{"a": 1, "z": 9}\n')
        with self.assertRaisesRegex(ChiefError, "key 'z'"):
            read_table(d, "jsonl", True)

    def test_broken_tables_and_stdout_show_as_unreadable_values(self):
        (self.repo / "jobs/broken.py").write_text(
            "import sys, os\nout = sys.argv[1]\nos.makedirs(out + '/j')\nos.makedirs(out + '/k')\n"
            "open(out + '/j/part-0.jsonl', 'w').write('{nope\\n')\n"
            "open(out + '/k/part-0.jsonl', 'w').write('[1]\\n')\nprint('not json')\n")
        outputs = {"stdout": "json", "tables": {"j": {"path": "j", "format": "jsonl"}, "k": {"path": "k", "format": "jsonl"}}}
        u = self.unit(run={"source": "python3 jobs/broken.py {out}", "target": ""}, outputs=outputs)
        ok = command.run(self.repo, self.cfg, u, "source", [CASE])[0][0]["ok"]
        self.assertIn("stdout json", ok["stdout"]["chief:unreadable"])
        self.assertIn("jsonl j:", ok["tables"]["j"]["chief:unreadable"])
        self.assertIn("not a JSON object", ok["tables"]["k"]["chief:unreadable"])

    def test_parquet_without_pyarrow_is_a_clear_error(self):
        try:
            import pyarrow  # noqa: F401
            self.skipTest("pyarrow installed")
        except ImportError:
            pass
        f = self.repo / "x.parquet"
        f.write_bytes(b"")
        with self.assertRaisesRegex(ChiefError, "need pyarrow"):
            read_table(f, "parquet", True)

    def test_exit_code_and_stdout_are_behavior(self):
        (self.repo / "jobs/fail.py").write_text("import sys\nprint('bad')\nsys.exit(3)\n")
        u = self.unit(run={"source": "python3 jobs/fail.py", "target": "python3 jobs/fail.py"}, outputs={})
        got, _ = command.run(self.repo, self.cfg, u, "source", [CASE])
        self.assertEqual(got[0]["ok"]["exit"], 3)
        self.assertEqual(got[0]["ok"]["stdout"], "bad\n")

    def test_args_stdin_env_and_files_reach_the_process(self):
        (self.repo / "jobs/echo.py").write_text(
            "import sys, os\nprint(sys.argv[2:], sys.stdin.read(), os.environ['K'])\n"
            "open(os.path.join(sys.argv[1], 'o.txt'), 'w').write('hi')\n")
        u = self.unit(run={"source": "python3 jobs/echo.py {out}", "target": ""}, outputs={"files": ["*.txt"]})
        call = {"args": ["a b", "$x"], "stdin": "in", "files": {"d/f.txt": "z"}, "env": {"K": "v"}}
        got, _ = command.run(self.repo, self.cfg, u, "source", [call])
        self.assertIn("['a b', '$x'] in v", got[0]["ok"]["stdout"])
        self.assertEqual(got[0]["ok"]["files"], {"o.txt": "hi"})

    def test_timeout_answers_err(self):
        u = self.unit(run={"source": "sleep 5", "target": "sleep 5", "timeout": 1})
        got, _ = command.run(self.repo, self.cfg, u, "source", [CASE])
        self.assertEqual(got[0], {"err": "chief:timeout"})

    def test_missing_executable_answers_err(self):
        u = self.unit(run={"source": "no-such-chief-binary", "target": "x"})
        got, _ = command.run(self.repo, self.cfg, u, "source", [CASE])
        self.assertEqual(got[0], {"err": "chief:exec"})

    def test_missing_table_is_null_not_a_crash(self):
        u = self.unit(run={"source": "true", "target": "true"})
        got, _ = command.run(self.repo, self.cfg, u, "source", [CASE])
        self.assertEqual(got[0]["ok"]["tables"], {"daily": None})

    def test_table_spec_generates_csv(self):
        spec = {"table": {"columns": {"id": {"int": [1, 99]}, "amount": {"float": [0, 500]}}, "rows": [2, 5]}}
        for seed in range(20):
            lines = gen(spec, random.Random(seed)).split("\n")
            self.assertEqual(lines[0], "id,amount")
            self.assertEqual(lines[-1], "")
            self.assertTrue(2 <= len(lines) - 2 <= 5)

    def test_api_generates_cases(self):
        cols = {"day": {"enum": ["a"]}, "amount": {"int": [1, 5]}}
        u = self.unit(api={"args": [{"int": [1, 9]}], "count": 4, "files": {"orders.csv": {"table": {"columns": cols}}}})
        got = command.calls(self.repo, self.cfg, u)
        self.assertGreater(len(got), 1)
        self.assertTrue(all(c["files"]["orders.csv"].startswith("day,amount\n") for c in got))


if __name__ == "__main__":
    unittest.main()
