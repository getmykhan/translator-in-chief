"""The per-case world: SQLite, files, fake HTTP upstreams, env and a frozen clock, plus its snapshot."""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import uuid
from datetime import timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlunsplit

from chieflib.core import ChiefError
from chieflib.values import _parse

LIBFAKETIME = [
    "/usr/lib/x86_64-linux-gnu/faketime/libfaketime.so.1",
    "/usr/lib/aarch64-linux-gnu/faketime/libfaketime.so.1",
    "/usr/lib/faketime/libfaketime.so.1",
]
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
PREFIX = re.compile(r"^/c(\d+)(/.*)?$")
PSQL_TIMEOUT = 60


def read_body(headers, rfile) -> bytes:
    """A request body, whether it comes with a Content-Length or chunked."""
    if "chunked" not in (headers.get("Transfer-Encoding") or "").lower():
        return rfile.read(int(headers.get("Content-Length") or 0))
    out = b""
    while True:
        try:
            size = int(rfile.readline().split(b";")[0].strip() or b"0", 16)
        except ValueError:
            return out  # a malformed chunk header ends the body; the case still logs what arrived
        if not size:
            while rfile.readline().strip():  # skip trailers
                pass
            return out
        out += rfile.read(size)
        rfile.readline()


def _qi(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def find_libfaketime() -> str | None:
    found = os.environ.get("CHIEF_LIBFAKETIME")
    if found and Path(found).is_file():
        return found
    return next((p for p in LIBFAKETIME if Path(p).is_file()), None)


def _faketime(iso: str) -> str:
    t = _parse(iso)
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class Upstream:
    """One fake HTTP upstream: serves a routes file and logs every request per case."""

    def __init__(self, routes: list, env: str = ""):
        self.routes, self.env = routes, env
        self.log: dict = {}  # case index -> requests
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        if self.thread.is_alive():
            self.server.shutdown()
            self.thread.join(5)
        self.server.server_close()

    def _answer(self, method: str, path: str) -> tuple[int, dict, bytes]:
        for r in self.routes:
            if r.get("method", method).upper() == method and fnmatch.fnmatch(path, r["path"]):
                headers = dict(r.get("headers", {}))
                if "json" in r:
                    headers.setdefault("Content-Type", "application/json")
                    body = json.dumps(r["json"]).encode()
                else:
                    body = str(r.get("body", "")).encode()
                return r.get("status", 200), headers, body
        return 599, {"Content-Type": "text/plain"}, f"chief: no route for {method} {path}".encode()

    def _handler(self):
        up = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                split = urlsplit(self.path)
                data = read_body(self.headers, self.rfile)
                try:
                    raw = data.decode("utf-8")
                except UnicodeDecodeError:
                    raw = ""
                body = raw if raw or not data else {"$bytes": base64.b64encode(data).decode()}
                if "json" in (self.headers.get("Content-Type") or "") and raw:
                    try:
                        body = json.loads(raw)
                    except ValueError:
                        pass
                m = PREFIX.match(split.path)
                path = (m.group(2) or "/") if m else split.path
                # a request without a case prefix is logged for every case (key None) so it cannot pass silently
                up.log.setdefault(int(m.group(1)) if m else None, []).append({
                    "method": self.command, "path": path,
                    "query": parse_qs(split.query, keep_blank_values=True), "body": body})
                if m:
                    status, headers, data = up._answer(self.command, path)
                else:
                    status, headers, data = 599, {"Content-Type": "text/plain"}, (
                        f"chief: request without a case prefix; read the upstream URL from {up.env}").encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            def log_message(self, *args):
                pass

        for m in HTTP_METHODS:
            setattr(Handler, "do_" + m, Handler.handle_any)
        return Handler


class World:
    def __init__(self, root: Path, unit: dict, base: Path):
        self.root, self.base, self.spec = root, Path(base), unit.get("world", {})
        self.name = unit.get("name", "unit")
        self.upstreams: dict = {}
        self.run_id = uuid.uuid4().hex[:8]
        self.dbs: list = []  # case databases this world created, dropped in __exit__
        self.admin = os.environ.get("CHIEF_PG_ADMIN_URL", "")
        self.tpl = ""

    def __enter__(self) -> World:
        try:
            if "postgres" in self.spec:
                self._pg_template()
            for env, routes_file in self.spec.get("http", {}).items():
                path = self.root / routes_file
                if not path.is_file():
                    raise ChiefError(f"{self.name}: world http {env}: routes file {routes_file} not found; "
                                 "fix the path in the unit's world block")
                try:
                    routes = json.loads(path.read_text())
                except (OSError, ValueError) as e:
                    raise ChiefError(f"{self.name}: world http {env}: cannot read routes file {routes_file}: {e}; "
                                     "fix the JSON list of routes") from None
                self._check_routes(routes, env, routes_file)
                up = Upstream(routes, env)
                up.start()
                self.upstreams[env] = up
        except BaseException:
            self.__exit__()
            raise
        return self

    def _check_routes(self, routes, env: str, routes_file: str) -> None:
        where = f"{self.name}: world http {env}: routes file {routes_file}"
        if not isinstance(routes, list):
            raise ChiefError(f"{where} must hold a JSON list of routes; fix the file")
        for i, r in enumerate(routes):
            why = None
            if not isinstance(r, dict) or not isinstance(r.get("path"), str):
                why = 'is not an object with a string "path"'
            elif "method" in r and str(r["method"]).upper() not in HTTP_METHODS:
                why = f"has method {r['method']!r}; use one of {', '.join(HTTP_METHODS)}"
            elif not isinstance(r.get("status", 200), int) or not isinstance(r.get("headers", {}), dict):
                why = 'has a "status" that is not an int or "headers" that is not an object'
            elif not ({"json", "body", "status"} & set(r)):
                why = 'has no response: add "json", "body" or "status"'
            if why:
                raise ChiefError(f"{where}, route {i} {why}; fix the route")
        return None

    def __exit__(self, *exc) -> None:
        for up in self.upstreams.values():
            up.stop()
        for db in self.dbs:
            try:
                self._psql(self.admin, f"DROP DATABASE IF EXISTS {_qi(db)} WITH (FORCE)", "drop case database", "drop it by hand")
            except ChiefError as e:
                print(f"chief: {e}", file=sys.stderr)
        if os.environ.get("CHIEF_KEEP_WORLD") != "1":
            shutil.rmtree(self.base, ignore_errors=True)

    def _dir(self, i: int) -> Path:
        return self.base / f"c{i}"

    def case(self, i: int) -> dict:
        spec, env = self.spec, {}
        if "clock" in spec and not find_libfaketime():
            raise ChiefError(f"{self.name}: clock needs libfaketime (Linux): run chief in the e2e image (docker/e2e.Dockerfile), "
                             "or pass the time in as an argument")
        try:
            self._dir(i).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise ChiefError(f"{self.name}: world cannot create {self._dir(i)}: {e}; "
                             "check that the temp directory is writable") from None
        if "sqlite" in spec:
            s = spec["sqlite"]
            db = self._dir(i) / f"{s['env']}.sqlite"
            try:
                conn = sqlite3.connect(db)
                try:
                    conn.executescript((self.root / s["seed"]).read_text())
                finally:
                    conn.close()
            except (OSError, sqlite3.Error) as e:
                raise ChiefError(f"{self.name}: world sqlite seed {s['seed']} failed: {e}; "
                                 "fix the seed SQL file path or its statements") from None
            env[s["env"]] = str(db)
        if "files" in spec:
            s = spec["files"]
            dest = self._dir(i) / "files"
            try:
                if s.get("seed"):
                    shutil.copytree(self.root / s["seed"], dest)
                else:
                    dest.mkdir()
            except OSError as e:
                raise ChiefError(f"{self.name}: world files seed {s.get('seed')} failed: {e}; "
                                 "fix the seed directory path in the unit's world block") from None
            env[s["env"]] = str(dest)
        if "postgres" in spec:
            db = f"chief_{self.run_id}_c{i}"
            self._psql(self.admin, f"CREATE DATABASE {_qi(db)} TEMPLATE {_qi(self.tpl)}", "create the case database",
                       "check that nothing else is connected to the template database")
            self.dbs.append(db)
            env[spec["postgres"]["env"]] = self._pg_url(db)
        for name, up in self.upstreams.items():
            env[name] = f"http://127.0.0.1:{up.port}/c{i}"
        env.update(spec.get("env", {}))
        if "clock" in spec:
            env.update(FAKETIME=_faketime(spec["clock"]), FAKETIME_DONT_FAKE_MONOTONIC="1", TZ="UTC",
                       LD_PRELOAD=find_libfaketime())
        return env

    def snapshot(self, i: int) -> dict:
        snap: dict = {}
        if "sqlite" in self.spec:
            db = self._dir(i) / f"{self.spec['sqlite']['env']}.sqlite"
            try:
                tables = self._sqlite(db)
            except (OSError, sqlite3.Error) as e:
                raise ChiefError(f"{self.name}: world sqlite snapshot of {db.name} failed: {e}; "
                                 "the code under test may have damaged the database file") from None
            if tables:
                snap["sqlite"] = tables
        if "files" in self.spec:
            try:
                files = self._files(self._dir(i) / "files")
            except OSError as e:
                raise ChiefError(f"{self.name}: world files snapshot of {self._dir(i) / 'files'} failed: {e}; "
                                 "the code under test may have removed or locked the directory") from None
            if files:
                snap["files"] = files
        if "postgres" in self.spec:
            tables = self._pg_tables(self._pg_url(f"chief_{self.run_id}_c{i}"))
            if tables:
                snap["postgres"] = tables
        logs = {n: up.log.get(i, []) + up.log.get(None, []) for n, up in self.upstreams.items()}
        logs = {n: v for n, v in logs.items() if v}
        if logs:
            snap["http"] = logs
        return snap

    def _pg_url(self, db: str) -> str:
        return urlunsplit(urlsplit(self.admin)._replace(path="/" + db))

    def _psql(self, url: str, sql: str = "", what: str = "", fix: str = "", file: Path | None = None) -> str:
        cmd = ["psql", url, "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", *(["-f", str(file)] if file else ["-c", sql])]
        env = {**os.environ, "PGCONNECT_TIMEOUT": "10"}
        try:  # subprocess.run waits for psql, and kills it on timeout
            r = subprocess.run(cmd, capture_output=True, env=env, timeout=PSQL_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ChiefError(f"{self.name}: world postgres: could not {what}: {e}; {fix}") from None
        if r.returncode:
            err = r.stderr.decode("utf-8", "replace").strip()
            raise ChiefError(f"{self.name}: world postgres: could not {what}: {err}; {fix}")
        return r.stdout.decode("utf-8", "replace")

    def _pg_has_tpl(self) -> bool:
        sql = f"SELECT 1 FROM pg_database WHERE datname = '{self.tpl}'"
        return bool(self._psql(self.admin, sql, "look for the template database", "check CHIEF_PG_ADMIN_URL").strip())

    def _pg_template(self) -> None:
        if not (shutil.which("psql") and self.admin):
            raise ChiefError(f"{self.name}: postgres world needs psql on PATH and CHIEF_PG_ADMIN_URL set")
        seed = self.spec["postgres"]["seed"]
        try:
            text = (self.root / seed).read_bytes()
        except OSError as e:
            raise ChiefError(f"{self.name}: world postgres seed {seed} not readable: {e}; "
                             "fix the seed path in the unit's world block") from None
        self.tpl = "chief_tpl_" + hashlib.sha256(text).hexdigest()[:8]
        fix = "check CHIEF_PG_ADMIN_URL and the seed SQL"
        if self._pg_has_tpl():
            return
        # build under a private name, then rename: a failed or concurrent build never leaves a half-seeded template
        tmp = f"chief_tmp_{self.run_id}"
        self._psql(self.admin, f"CREATE DATABASE {_qi(tmp)}", "create the template database", fix)
        try:
            self._psql(self._pg_url(tmp), what=f"run the seed {seed}", fix="fix the statements in the seed SQL file",
                       file=self.root / seed)
            try:
                self._psql(self.admin, f"ALTER DATABASE {_qi(tmp)} RENAME TO {_qi(self.tpl)}", "name the template", fix)
            except ChiefError:
                if not self._pg_has_tpl():
                    raise  # lost a race to another run that built the same template: use theirs
        finally:
            self._psql(self.admin, f"DROP DATABASE IF EXISTS {_qi(tmp)} WITH (FORCE)", "drop the temporary database", fix)

    def _pg_tables(self, url: str) -> dict:
        fix = "the code under test may have dropped the database"
        names = self._psql(url, "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
                           "AND table_type = 'BASE TABLE' ORDER BY 1", "list tables for the snapshot", fix).split("\n")
        out = {}
        for n in filter(None, names):
            lit = n.replace("'", "''")
            cols = self._psql(url, "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
                              f"AND table_name = '{lit}' ORDER BY ordinal_position", f"list columns of {n}", fix).split("\n")
            cols = [c for c in cols if c]
            raw = self._psql(url, f"SELECT row_to_json(t) FROM {_qi(n)} t", f"read table {n} for the snapshot", fix)
            try:  # row_to_json keeps types: text stays a string, numbers stay numbers, NULL is null
                rows = [[r.get(c) for c in cols] for r in map(json.loads, filter(None, raw.split("\n")))]
            except ValueError as e:
                raise ChiefError(f"{self.name}: world postgres: table {n} returned unreadable JSON: {e}; "
                                 "check that the table's column types can be written as JSON") from None
            out[n] = {"$table": {"columns": cols, "rows": rows}}
        return out

    @staticmethod
    def _sqlite(db: Path) -> dict:
        conn = sqlite3.connect(db)
        try:
            names = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            out = {}
            for n in names:
                cur = conn.execute('SELECT * FROM "' + n.replace('"', '""') + '"')
                rows = [[{"$bytes": base64.b64encode(v).decode()} if isinstance(v, bytes) else v for v in row]
                        for row in cur]
                out[n] = {"$table": {"columns": [d[0] for d in cur.description], "rows": rows}}
            return out
        finally:
            conn.close()

    @staticmethod
    def _files(top: Path) -> dict:
        out = {}
        for p in sorted(top.rglob("*")):
            if p.is_file():
                raw = p.read_bytes()
                try:
                    out[p.relative_to(top).as_posix()] = raw.decode("utf-8")
                except UnicodeDecodeError:
                    out[p.relative_to(top).as_posix()] = {"sha256": hashlib.sha256(raw).hexdigest()}
        return out
