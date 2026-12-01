"""The service kind: a session of HTTP requests in; responses and the world snapshot out."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from chieflib.cli import cmd_record, cmd_verify  # noqa: E402
from chieflib.core import load_cases, load_config  # noqa: E402
from chieflib.kinds import get_kind, service  # noqa: E402

APP = """import json, os, sqlite3, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

DB = os.environ["ORDERS_DB"]


def q(sql, *a):
    c = sqlite3.connect(DB)
    try:
        cur = c.execute(sql, a)
        c.commit()
        return cur.fetchall(), cur.lastrowid
    finally:
        c.close()


class H(BaseHTTPRequestHandler):
    def send(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        # ORDER-MARK
        if self.path == "/health":
            return self.send(200, {"ok": True})
        if self.path.startswith("/orders/"):
            rows = q("select id, total from orders where id = ?", self.path.split("/")[2])[0]
            row = rows[0] if rows else None
            return self.send(200, {"id": row[0], "total": row[1]}) if row else self.send(404, {"error": "no such order"})
        self.send(404, {"error": "no route"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        total = round(body["price"] * body["qty"], 2)
        new_id = q("insert into orders (total) values (?)", total)[1]
        self.send(201, {"id": new_id, "total": total})

    def log_message(self, *a):
        pass


HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), H).serve_forever()
"""
MARK = "        # ORDER-MARK\n"
SWAPPED = APP.replace(MARK, "").replace(
    '        if self.path == "/health":\n            return self.send(200, {"ok": True})\n', "").replace(
    '        self.send(404, {"error": "no route"})\n',
    '        if self.path == "/health":\n            return self.send(200, {"ok": True})\n'
    '        self.send(404, {"error": "no route"})\n')
POST = {"method": "POST", "path": "/orders", "query": {}, "headers": {}, "route": "POST /orders",
        "json": {"price": 1.25, "qty": 1}}
GET = {"method": "GET", "path": "/orders/1", "query": {}, "headers": {}, "route": "GET /orders/{id}"}
MISS = {"method": "GET", "path": "/orders/99", "query": {}, "headers": {}, "route": "GET /orders/{id}"}


class Args:
    unit = "svc"
    impl = None
    repeat = None


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.dir.name)
        (self.repo / "app").mkdir()
        (self.repo / "app/src.py").write_text(APP)
        (self.repo / "app/good.py").write_text(SWAPPED)
        rounded = 'round(body["price"] * body["qty"], 2)'
        (self.repo / "app/bad.py").write_text(APP.replace(rounded, rounded.replace("2)", "1)")))
        (self.repo / "seed.sql").write_text("create table orders (id integer primary key autoincrement, total real);")
        (self.repo / ".chief").mkdir()
        (self.repo / ".chief/config.json").write_text(json.dumps({"canonical": "python"}))
        self.cfg = load_config(self.repo)

    def tearDown(self):
        self.dir.cleanup()

    def unit(self, target="app/good.py", run=None, sessions=None, **extra):
        udir = self.repo / ".chief/units/svc"
        udir.mkdir(parents=True, exist_ok=True)
        u = {"kind": "service", "sources": ["app/src.py"], "target": target,
             "run": run or {"source": "python3 app/src.py --port {port}", "target": f"python3 {target} --port {{port}}",
                            "ready": "/health", "startup_timeout": 20},
             "world": {"sqlite": {"env": "ORDERS_DB", "seed": "seed.sql"}},
             "compare": {"headers": ["content-type"]}, **extra}
        (udir / "unit.json").write_text(json.dumps(u))
        if sessions is None:
            sessions = [{"name": "make-and-read", "requests": [POST, GET]}, {"name": "missing", "requests": [MISS]}]
        (udir / "sessions.jsonl").write_text("".join(json.dumps(s) + "\n" for s in sessions))
        return {**u, "name": "svc"}

    def test_service_round_trip(self):
        self.unit()
        self.assertEqual(cmd_record(self.repo, self.cfg, Args), 0)
        self.assertEqual(cmd_verify(self.repo, self.cfg, Args), 0)
        _, cases = load_cases(self.repo, "svc")
        made, missing = cases[0]["expect"], cases[1]["expect"]
        self.assertEqual(made["ok"][0]["status"], 201)
        self.assertEqual(made["ok"][1]["body"], {"id": 1, "total": 1.25})
        self.assertEqual(made["ok"][1]["headers"], {"content-type": "application/json"})
        self.assertEqual(made["world"]["sqlite"]["orders"]["$table"]["rows"], [[1, 1.25]])
        self.assertEqual(missing["ok"][0]["status"], 404)
        self.assertEqual(missing["world"]["sqlite"]["orders"]["$table"]["rows"], [])  # fresh world per session

    def test_service_mismatch_names_request(self):
        self.unit()
        cmd_record(self.repo, self.cfg, Args)
        self.unit(target="app/bad.py")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertNotEqual(cmd_verify(self.repo, self.cfg, Args), 0)
        out = buf.getvalue()
        self.assertIn("make-and-read: POST /orders, GET /orders/1", out)
        self.assertIn("differs at:", out)
        self.assertIn('"total": 1.25', out)
        self.assertIn('"total": 1.2}', out)

    def test_crashing_server_fails_fast(self):
        marker = "sleep 307"
        u = self.unit(run={"source": f"{marker} & echo boom-from-server >&2; exit 1", "target": "x", "startup_timeout": 20})
        err = io.StringIO()
        start = time.monotonic()
        with contextlib.redirect_stderr(err):
            got, _ = service.run(self.repo, self.cfg, u, "source", [{"name": "s", "requests": [GET]}])
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(got[0]["err"], "chief:startup")
        self.assertIn("svc", err.getvalue())
        self.assertIn("server exited with code 1", err.getvalue())
        self.assertIn("boom-from-server", err.getvalue())
        self.assertEqual(self.lingering(marker), [])

    def lingering(self, marker: str) -> list:
        left: list = []
        for _ in range(20):
            left = []
            for p in Path("/proc").glob("[0-9]*/cmdline"):
                try:
                    if marker.encode() in p.read_bytes():
                        left.append(p)
                except OSError:  # the process exited between the glob and the read
                    pass
            if not left:
                break
            time.sleep(0.1)
        return left

    def test_server_that_never_listens_times_out_with_the_fix(self):
        u = self.unit(run={"source": "exec sleep 307", "target": "x", "startup_timeout": 1})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            got, _ = service.run(self.repo, self.cfg, u, "source", [{"name": "s", "requests": [GET]}])
        self.assertEqual(got[0]["err"], "chief:startup")
        self.assertIn("did not answer within 1s", err.getvalue())
        self.assertIn("make run.source listen on {port}", err.getvalue())
        self.assertEqual(self.lingering("sleep 307"), [])

    def test_connection_loss_answers_err_for_the_rest(self):
        (self.repo / "app/dies.py").write_text(
            "import sys\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n"
            "class H(BaseHTTPRequestHandler):\n"
            "    def do_GET(self):\n"
            "        self.send_response(200)\n        self.send_header('Content-Length', '2')\n"
            "        self.send_header('Content-Type', 'text/plain')\n        self.end_headers()\n"
            "        self.wfile.write(b'ok')\n        self.wfile.flush()\n"
            "        if self.path == '/die':\n            import os\n            os._exit(0)\n"
            "    def log_message(self, *a):\n        pass\n"
            "HTTPServer(('127.0.0.1', int(sys.argv[2])), H).serve_forever()\n")
        u = self.unit(run={"source": "exec python3 app/dies.py --port {port}", "target": "x",
                                "ready": "/up", "startup_timeout": 20})
        die = {"method": "GET", "path": "/die", "query": {}, "headers": {}}
        again = {"method": "GET", "path": "/again", "query": {}, "headers": {}}
        got, _ = service.run(self.repo, self.cfg, u, "source", [{"name": "s", "requests": [die, again, again]}])
        conn = {"err": "chief:connection"}
        self.assertEqual(got[0]["ok"][0]["body"], "ok")
        self.assertEqual(got[0]["ok"][1:], [conn, conn])
        self.assertEqual(self.lingering("app/dies.py"), [])

    def test_unreadable_json_body_shows_as_value(self):
        (self.repo / "app/liar.py").write_text(
            "import sys\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n"
            "class H(BaseHTTPRequestHandler):\n"
            "    def do_GET(self):\n"
            "        self.send_response(200)\n        self.send_header('Content-Length', '8')\n"
            "        self.send_header('Content-Type', 'application/json')\n        self.end_headers()\n"
            "        self.wfile.write(b'not json!')\n"
            "    def log_message(self, *a):\n        pass\n"
            "HTTPServer(('127.0.0.1', int(sys.argv[2])), H).serve_forever()\n")
        u = self.unit(run={"source": "exec python3 app/liar.py --port {port}", "target": "x",
                                "ready": "/up", "startup_timeout": 20})
        got, _ = service.run(self.repo, self.cfg, u, "source", [{"name": "s", "requests": [GET]}])
        self.assertIn("json body:", got[0]["ok"][0]["body"]["chief:unreadable"])

    def test_headers_default_to_content_type(self):
        # the body still parses as JSON, so only the header differs
        as_text = SWAPPED.replace('"Content-Type", "application/json"', '"Content-Type", "application/vnd.api+json"')
        (self.repo / "app/text.py").write_text(as_text)
        self.unit()
        upath = self.repo / ".chief/units/svc/unit.json"

        def drop_compare(**fields):
            u = json.loads(upath.read_text())
            u.pop("compare")
            u.update(fields)
            upath.write_text(json.dumps(u))

        drop_compare()
        cmd_record(self.repo, self.cfg, Args)
        _, cases = load_cases(self.repo, "svc")
        self.assertEqual(cases[0]["expect"]["ok"][0]["headers"], {"content-type": "application/json"})
        self.unit(target="app/text.py")
        drop_compare()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertNotEqual(cmd_verify(self.repo, self.cfg, Args), 0)
        self.assertIn("differs at: ok[0].headers.content-type", buf.getvalue())

    def test_uncovered_route_fails_gate(self):
        api = {"POST /orders": {"json": {"const": {"price": 1, "qty": 1}}},
               "DELETE /orders/{id}": {"path": {"id": {"int": [1, 2]}}}}
        u = self.unit(api=api)
        cases = [{"call": {"name": "s", "requests": [POST]}, "expect": {}}]
        self.assertEqual(get_kind(u).coverage(self.repo, self.cfg, u, cases), ["DELETE /orders/{id}"])

    def test_generated_sessions_carry_routes(self):
        api = {"POST /orders": {"json": {"const": {"price": 1, "qty": 1}}},
               "GET /orders/{id}": {"path": {"id": {"int": [1, 3]}}}}
        u = self.unit(api=api, random={"seed": 3, "count": 5, "ops": [2, 3]}, sessions=[])
        made = service.calls(self.repo, self.cfg, u)
        self.assertEqual(len(made), 5)
        for s in made:
            self.assertTrue(2 <= len(s["requests"]) <= 3)
            for r in s["requests"]:
                self.assertIn(r["route"], u["api"])
                self.assertNotIn("{", r["path"])


if __name__ == "__main__":
    unittest.main()
