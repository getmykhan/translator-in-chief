"""The service kind: an HTTP server. A case is a session of requests; the answer is the responses plus the world snapshot."""
from __future__ import annotations

import base64
import http.client
import json
import random
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import quote, urlencode

from chieflib.core import (
    ChiefError,
    ServerStartError,
    read_jsonl,
    refuse_impl,
    release_tmp,
    start_server,
    stop_server,
    unit_dir,
)
from chieflib.drivers import build
from chieflib.specs import dedupe, gen
from chieflib.world import World

CONN = {"err": "chief:connection"}


def calls(root: Path, cfg: dict, unit: dict) -> list:
    api = unit.get("api", {})
    rand = unit.get("random", {})
    r = random.Random(f"{rand.get('seed', 1)}:service")
    routes = sorted(api.items())
    for route, _ in routes:
        if " " not in route:
            raise ChiefError(f'{unit["name"]}: api route {route!r} must be written "METHOD /path"')
    lo, hi = rand.get("ops", [1, 6])
    made = []
    for n in range(rand.get("count", 30) if routes else 0):
        reqs = []
        for _ in range(r.randint(lo, hi)):
            route, spec = r.choice(routes)
            method, path = route.split(" ", 1)
            for k, s in spec.get("path", {}).items():
                path = path.replace("{" + k + "}", quote(str(gen(s, r)), safe=""))
            req = {"method": method, "path": path, "query": {k: gen(s, r) for k, s in spec.get("query", {}).items()},
                   "headers": {}, "route": route}
            if "json" in spec:
                req["json"] = gen(spec["json"], r)
            reqs.append(req)
        made.append({"name": f"gen{n}", "requests": reqs})
    given = read_jsonl(unit_dir(root, unit["name"]) / "sessions.jsonl")
    for n, s in enumerate(given):
        s.setdefault("name", f"session {n}")
    return dedupe(given + made)


def _response(resp: http.client.HTTPResponse, headers: list) -> dict:
    raw = resp.read()
    ctype = resp.getheader("content-type") or ""
    if not raw:
        body = ""
    elif "json" in ctype:
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError as e:  # a body that claims JSON and is not is the server's behavior: show it as a mismatch
            body = {"chief:unreadable": f"json body: {e}"}
    else:
        try:
            body = raw.decode("utf-8")
        except UnicodeDecodeError:
            body = {"$bytes": base64.b64encode(raw).decode()}
    return {"status": resp.status, "headers": {h: resp.getheader(h) for h in headers}, "body": body}


def _send(port: int, req: dict, headers: list) -> dict:
    path = req["path"] + ("?" + urlencode(req["query"], doseq=True) if req.get("query") else "")
    hdrs = dict(req.get("headers", {}))
    body = None
    if "json" in req:
        body = json.dumps(req["json"]).encode()
        hdrs.setdefault("Content-Type", "application/json")
    elif "body" in req:
        body = req["body"].encode()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request(req["method"], path, body, hdrs)
        return _response(conn.getresponse(), headers)
    finally:
        conn.close()


def _session(unit: dict, side: str, call: dict, env: dict, root: Path, work: Path) -> dict:
    run = unit.get("run", {})
    if not run.get(side):
        raise ChiefError(f"{unit['name']}: unit.json has no run.{side} command; add it under run")
    headers = [h.lower() for h in unit.get("compare", {}).get("headers", ["content-type"])]
    try:
        proc, port = start_server(run[side], root / run.get(f"{side}_cwd", "."), env, run.get("ready", "/"),
                                  run.get("startup_timeout", 60), logs=work, owner=unit["name"], root=root)
    except ServerStartError as e:
        print(f"chief: {unit['name']}: session {describe(call)}: {e}\n"
              f"fix: make run.{side} listen on {{port}} and answer run.ready (or raise run.startup_timeout)",
              file=sys.stderr)
        return {"err": "chief:startup"}
    except ChiefError as e:
        raise ChiefError(f"{e}; check run.{side} and run.{side}_cwd") from None
    try:
        out = []
        for req in call["requests"]:
            if proc.poll() is not None:
                out.append(CONN)
                continue
            try:
                out.append(_send(port, req, headers))
            except (OSError, http.client.HTTPException):  # includes timeouts
                out.append(CONN)
        return {"ok": out}
    finally:
        stop_server(proc)


def run(root: Path, cfg: dict, unit: dict, side: str, calls: list, impl: Path | None = None) -> tuple[list, int | None]:
    refuse_impl(unit, impl)
    if side == "target":
        build(root, cfg, cfg["languages"][cfg["canonical"]])
    tmp = Path(tempfile.mkdtemp(prefix="chief-service-"))
    answers = []
    try:
        with World(root, unit, tmp / "world") if unit.get("world") else nullcontext() as w:
            for i, call in enumerate(calls):
                try:
                    env = w.case(i) if w else {}
                except ChiefError as e:
                    raise ChiefError(f"{e} (session {describe(call)})") from None
                (tmp / f"c{i}").mkdir()
                try:
                    ans = _session(unit, side, call, env, root, tmp / f"c{i}")
                except (ChiefError, OSError) as e:
                    raise ChiefError(f"{unit['name']}: session {describe(call)}: {e}") from None
                if w:
                    try:
                        ans["world"] = w.snapshot(i)
                    except ChiefError as e:
                        raise ChiefError(f"{e} (session {describe(call)})") from None
                answers.append(ans)
    finally:
        release_tmp(tmp)
    return answers, None


def describe(call: dict) -> str:
    return f"{call.get('name', 'session')}: " + ", ".join(f"{r['method']} {r['path']}" for r in call["requests"][:6])


def name_of(call: dict) -> str:
    r = call["requests"][0] if call["requests"] else {"method": "-", "path": "-"}
    return r.get("route") or f"{r['method']} {r['path']}"


def coverage(root: Path, cfg: dict, unit: dict, cases: list) -> list[str]:
    hit = {r.get("route") for c in cases for r in c["call"]["requests"]}
    return [route for route in unit.get("api", {}) if route not in hit]
