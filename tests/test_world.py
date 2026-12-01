"""The per-case world: sqlite, files, http fakes, clock, and the determinism check."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from chieflib.core import ChiefError, load_cases  # noqa: E402
from chieflib.world import World, find_libfaketime  # noqa: E402

CHIEF = [sys.executable, str(ROOT / "bin" / "chief")]
SQL = "CREATE TABLE items(id INTEGER PRIMARY KEY, name TEXT);\n"
ADD = """import os, sqlite3
db = sqlite3.connect(os.environ["APP_DB"])
def add(name: str) -> int:
    cur = db.execute("INSERT INTO items(name) VALUES (?)", (name,))
    db.commit()
    return cur.lastrowid
"""
ADD_JS = """import { DatabaseSync } from "node:sqlite";
const db = new DatabaseSync(process.env.APP_DB);
export function add(name) {
  const r = db.prepare("INSERT INTO items(name) VALUES (?)").run(name);
  db.prepare("INSERT INTO items(name) VALUES (?)").run(name);
  return Number(r.lastInsertRowid);
}
"""
CHARGE = """import json, os, urllib.request
def charge(amount: int) -> str:
    req = urllib.request.Request(os.environ["PAY_URL"] + "/charges", json.dumps({"amount": amount}).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.load(r)["id"]
"""
PING = """import os, urllib.request, urllib.error
def ping(x: int) -> int:
    try:
        urllib.request.urlopen(os.environ["PAY_URL"] + "/nope?x=1")
    except urllib.error.HTTPError as e:
        return e.code
"""
WRITE = """import os
def save(text: str) -> int:
    open(os.path.join(os.environ["DATA_DIR"], "out.txt"), "w").write(text)
    return len(text)
"""
PG_SQL = "CREATE TABLE items(id SERIAL PRIMARY KEY, name TEXT, note TEXT);\n"
PG_ADD = """import os, subprocess
def add(name: str) -> int:
    sql = f"INSERT INTO items(name, note) VALUES ('{name}', NULL) RETURNING id"
    out = subprocess.run(["psql", os.environ["DATABASE_URL"], "-qAt", "-c", sql], capture_output=True, text=True, check=True)
    return int(out.stdout.split()[0])
"""
PG_PUT = """import os, subprocess
def put(x: int) -> int:
    sql = "INSERT INTO items(name, note) VALUES ('007', NULL)"
    subprocess.run(["psql", os.environ["DATABASE_URL"], "-q", "-c", sql], check=True)
    return x
"""
PG_PUT_JS = """import { execFileSync } from "node:child_process";
export function put(x) {
  execFileSync("psql", [process.env.DATABASE_URL, "-q", "-c", "INSERT INTO items(name, note) VALUES ('7', NULL)"]);
  return x;
}
"""
PG_ADMIN = os.environ.get("CHIEF_PG_ADMIN_URL")
SMASH = """import os
def smash(x: int) -> int:
    open(os.environ["APP_DB"], "wb").write(b"not a database" * 100)
    return x
"""
RAND = "import random\ndef roll(x: int) -> float:\n    return random.random()\n"
NOW = "import time\ndef now(x: int) -> int:\n    return int(time.time())\n"
TXT = {"str": {"len": [1, 5]}}


class WorldTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.dir.name)
        (self.repo / ".chief").mkdir()
        (self.repo / ".chief/config.json").write_text(json.dumps({"canonical": "javascript", "sources": ["py"]}))
        (self.repo / "py").mkdir()
        (self.repo / "js").mkdir()
        (self.repo / "js/m.mjs").write_text("export const f = (x) => x;\n")

    def tearDown(self):
        self.dir.cleanup()

    def unit(self, code: str, api: dict, world: dict, inputs=None, **extra):
        (self.repo / "py/m.py").write_text(code)
        udir = self.repo / ".chief/units/m"
        udir.mkdir(parents=True, exist_ok=True)
        unit = {"source": "py/m.py", "target": "js/m.mjs", "api": api, "world": world, "random": {"count": 0}, **extra}
        (udir / "unit.json").write_text(json.dumps(unit))
        rows = [{"fn": fn, "args": a} for fn, a in (inputs or [])]
        (udir / "inputs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))

    def chief(self, *args):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run([*CHIEF, *args], cwd=self.repo, capture_output=True, text=True, env=env)

    def record(self):
        proc = self.chief("record", "m")
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        return load_cases(self.repo, "m")[1]

    def sqlite_unit(self, code=ADD):
        (self.repo / "schema.sql").write_text(SQL)
        self.unit(code, {"add": {"args": [TXT]}}, {"sqlite": {"env": "APP_DB", "seed": "schema.sql"}},
                  [("add", ["a"]), ("add", ["b"])])

    def test_sqlite_world_is_fresh_per_case_and_snapshotted(self):
        self.sqlite_unit()
        cases = self.record()
        self.assertEqual(len(cases), 2)
        for c in cases:
            self.assertEqual(c["expect"]["ok"], 1)
            rows = c["expect"]["world"]["sqlite"]["items"]["$table"]["rows"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], 1)

    def test_snapshot_failure_is_a_chief_error_naming_unit_case_and_file(self):
        (self.repo / "schema.sql").write_text(SQL)
        self.unit(SMASH, {"smash": {"args": [{"int": [1, 3]}]}}, {"sqlite": {"env": "APP_DB", "seed": "schema.sql"}},
                  [("smash", [1])])
        proc = self.chief("record", "m")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        for want in ("m: ", "smash[1]", "APP_DB.sqlite"):
            self.assertIn(want, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_http_fake_logs_and_answers(self):
        (self.repo / "routes.json").write_text(json.dumps(
            [{"method": "POST", "path": "/charges", "status": 201, "json": {"id": "ch_1"}}]))
        self.unit(CHARGE, {"charge": {"args": [{"int": [1, 9]}]}}, {"http": {"PAY_URL": "routes.json"}},
                  [("charge", [5])])
        (case,) = self.record()
        self.assertEqual(case["expect"]["ok"], "ch_1")
        self.assertEqual(case["expect"]["world"]["http"]["PAY_URL"],
                         [{"method": "POST", "path": "/charges", "query": {}, "body": {"amount": 5}}])

    def test_unmatched_route_is_599_and_logged(self):
        (self.repo / "routes.json").write_text("[]")
        self.unit(PING, {"ping": {"args": [{"int": [1, 9]}]}}, {"http": {"PAY_URL": "routes.json"}}, [("ping", [1])])
        (case,) = self.record()
        self.assertEqual(case["expect"]["ok"], 599)
        self.assertEqual(case["expect"]["world"]["http"]["PAY_URL"][0]["query"], {"x": ["1"]})
        self.assertEqual(case["expect"]["world"]["http"]["PAY_URL"][0]["path"], "/nope")

    def test_files_world_snapshot(self):
        self.unit(WRITE, {"save": {"args": [TXT]}}, {"files": {"env": "DATA_DIR"}}, [("save", ["hi"])])
        (case,) = self.record()
        self.assertEqual(case["expect"]["world"]["files"], {"out.txt": "hi"})

    def test_files_seed_is_copied_and_binary_is_hashed(self):
        (self.repo / "seed").mkdir()
        (self.repo / "seed/blob.bin").write_bytes(b"\xff\xfe\x00")
        unit = {"world": {"files": {"env": "DATA_DIR", "seed": "seed"}}}
        with World(self.repo, unit, self.repo / "w") as w:
            w.case(0)
            snap = w.snapshot(0)
        self.assertEqual(list(snap["files"]["blob.bin"]), ["sha256"])

    def test_clock_without_faketime_explains(self):
        if find_libfaketime():
            self.skipTest("libfaketime is installed")
        with World(self.repo, {"world": {"clock": "2026-01-01T00:00:00Z"}}, self.repo / "w") as w:
            with self.assertRaisesRegex(ChiefError, "needs libfaketime"):
                w.case(0)

    def test_clock_without_faketime_through_record_names_unit_once(self):
        if find_libfaketime():
            self.skipTest("libfaketime is installed")
        self.unit(NOW, {"now": {"args": [{"int": [1, 3]}]}}, {"clock": "2026-01-01T00:00:00Z"}, [("now", [1])])
        proc = self.chief("record", "m")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("m: clock needs libfaketime", proc.stderr)
        self.assertIn("case now[1]", proc.stderr)
        self.assertEqual(proc.stderr.count("m: "), 1, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_clock_freezes_time(self):
        if not find_libfaketime():
            self.skipTest("libfaketime is not installed")
        self.unit(NOW, {"now": {"args": [{"int": [1, 3]}]}}, {"clock": "2026-01-01T00:00:00Z"}, [("now", [1])])
        (case,) = self.record()
        self.assertEqual(case["expect"]["ok"], 1767225600)

    def test_nondeterminism_is_caught(self):
        self.unit(RAND, {"roll": {"args": [{"int": [1, 9]}]}}, {}, [("roll", [1]), ("roll", [2])])
        proc = self.chief("record", "m")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("nondeterministic: ", proc.stderr)
        self.assertIn("add a world", proc.stderr)
        self.assertEqual(self.chief("record", "m", "--repeat", "1").returncode, 0)

    def test_servers_stop_with_the_world(self):
        (self.repo / "routes.json").write_text("[]")
        with World(self.repo, {"world": {"http": {"U": "routes.json"}}}, self.repo / "w") as w:
            threads = [u.thread for u in w.upstreams.values()]
            self.assertTrue(all(t.is_alive() for t in threads))
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertFalse((self.repo / "w").exists())

    def test_background_child_dies_and_cannot_stall_the_case(self):
        pidfile = self.repo / "child.pid"
        code = ("import subprocess\ndef spawn(x: int) -> int:\n"
                "    p = subprocess.Popen(['sleep', '300'])\n"
                f"    open({str(pidfile)!r}, 'w').write(str(p.pid))\n    return x\n")
        self.unit(code, {"spawn": {"args": [{"int": [1, 3]}]}}, {}, [("spawn", [1])])
        start = time.time()
        self.record()
        self.assertLess(time.time() - start, 60)
        pid = int(pidfile.read_text())
        time.sleep(0.5)
        try:  # in a container nothing reaps orphans, so a killed child may linger as a zombie
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            state = "gone"
        self.assertIn(state, ("Z", "gone"))

    def test_missing_seed_names_unit_file_and_fix(self):
        self.unit(ADD, {"add": {"args": [TXT]}}, {"sqlite": {"env": "APP_DB", "seed": "nope.sql"}}, [("add", ["a"])])
        proc = self.chief("record", "m")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        for want in ("m:", "nope.sql", "fix the seed"):
            self.assertIn(want, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(proc.stderr.count("m: "), 1, proc.stderr)  # the unit is named once
        self.assertIn('case add["a"]', proc.stderr)

    def test_postgres_world_needs_psql_and_admin_url(self):
        env = {k: v for k, v in os.environ.items() if k != "CHIEF_PG_ADMIN_URL"}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ChiefError, "needs psql on PATH and CHIEF_PG_ADMIN_URL set"):
                World(self.repo, {"world": {"postgres": {"env": "DATABASE_URL", "seed": "s.sql"}}}, self.repo / "w").__enter__()

    def pg_case_dbs(self) -> set:
        out = subprocess.run(["psql", PG_ADMIN, "-qAt", "-c", "SELECT datname FROM pg_database"],
                             capture_output=True, text=True, check=True).stdout.split()
        return {d for d in out if re.fullmatch(r"chief_[0-9a-f]{8}_c\d+", d)}

    @unittest.skipUnless(shutil.which("psql") and PG_ADMIN, "needs psql and CHIEF_PG_ADMIN_URL")
    def test_postgres_world(self):
        (self.repo / "schema.sql").write_text(PG_SQL)
        self.unit(PG_ADD, {"add": {"args": [TXT]}}, {"postgres": {"env": "DATABASE_URL", "seed": "schema.sql"}},
                  [("add", ["a"]), ("add", ["b"])])
        before = self.pg_case_dbs()
        cases = self.record()
        self.assertEqual(len(cases), 2)
        for c in cases:
            self.assertEqual(c["expect"]["ok"], 1)
            table = c["expect"]["world"]["postgres"]["items"]["$table"]
            self.assertEqual(table["columns"], ["id", "name", "note"])
            self.assertEqual(len(table["rows"]), 1)
            self.assertEqual(table["rows"][0][0], 1)
            self.assertIsNone(table["rows"][0][2])
        self.assertEqual(self.pg_case_dbs(), before)

    @unittest.skipUnless(shutil.which("psql") and PG_ADMIN, "needs psql and CHIEF_PG_ADMIN_URL")
    def test_postgres_values_and_cleanup_after_failure(self):
        (self.repo / "schema.sql").write_text(
            "CREATE TABLE t(a INT, b NUMERIC, c TEXT, d TEXT, e TEXT, f TEXT, g TEXT);\n"
            "CREATE TABLE empty(p INT, q TEXT);\n"
            "INSERT INTO t VALUES (7, 1.5, 'x', NULL, '', '007', '\\N');\n")
        unit = {"name": "m", "world": {"postgres": {"env": "DATABASE_URL", "seed": "schema.sql"}}}
        before = self.pg_case_dbs()
        with self.assertRaises(RuntimeError):
            with World(self.repo, unit, self.repo / "w") as w:
                w.case(0)
                snap = w.snapshot(0)
                self.assertEqual(snap["postgres"]["t"]["$table"]["rows"], [[7, 1.5, "x", None, "", "007", "\\N"]])
                self.assertEqual(snap["postgres"]["empty"]["$table"], {"columns": ["p", "q"], "rows": []})
                self.assertEqual(len(self.pg_case_dbs() - before), 1)
                raise RuntimeError("case failed")
        self.assertEqual(self.pg_case_dbs(), before)

    @unittest.skipUnless(shutil.which("psql") and PG_ADMIN and shutil.which("node"), "needs psql, node and CHIEF_PG_ADMIN_URL")
    def test_postgres_text_007_is_not_7(self):
        (self.repo / "schema.sql").write_text(PG_SQL)
        self.unit(PG_PUT, {"put": {"args": [{"int": [1, 3]}]}},
                  {"postgres": {"env": "DATABASE_URL", "seed": "schema.sql"}}, [("put", [1])])
        (case,) = self.record()
        self.assertEqual(case["expect"]["world"]["postgres"]["items"]["$table"]["rows"], [[1, "007", None]])
        (self.repo / "js/m.mjs").write_text(PG_PUT_JS)
        proc = self.chief("verify", "m")
        self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
        self.assertIn("world", proc.stdout)

    def test_request_without_case_prefix_is_599_and_logged_in_every_case(self):
        (self.repo / "routes.json").write_text(json.dumps([{"path": "/*", "json": {}}]))
        with World(self.repo, {"world": {"http": {"U": "routes.json"}}}, self.repo / "w") as w:
            port = w.upstreams["U"].port
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/charges")
            self.assertEqual(cm.exception.code, 599)
            self.assertIn("read the upstream URL from U", cm.exception.read().decode())
            for i in (0, 1):
                self.assertEqual(w.snapshot(i)["http"]["U"][0]["path"], "/charges")

    def test_world_diff_fails_verify(self):
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        if subprocess.run(["node", "-e", "require('node:sqlite')"], capture_output=True).returncode:
            self.skipTest("this node has no node:sqlite")
        self.sqlite_unit()
        self.record()
        (self.repo / "js/m.mjs").write_text(ADD_JS)
        proc = self.chief("verify", "m")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("world", proc.stdout)


if __name__ == "__main__":
    unittest.main()
