"""chief capture: turn the team's own test runs into inputs. It only appends inputs; `chief record` makes the cases."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path

from chieflib.capture.proxy import Recorder
from chieflib.core import (
    ChiefError,
    ServerStartError,
    kill_group,
    lang_of,
    read_jsonl,
    release_tmp,
    start_group,
    start_server,
    stop_server,
    unit_dir,
    unit_files,
)
from chieflib.specs import dedupe
from chieflib.world import World

HERE = Path(__file__).resolve().parent


def stream(f):
    """The team's command writes where we write; a stand-in without a file descriptor (a test's buffer) gets nothing."""
    try:
        f.flush()
        return f if f.fileno() >= 0 else subprocess.DEVNULL
    except (OSError, ValueError, AttributeError):
        return subprocess.DEVNULL


def run_command(cmd: list, env: dict) -> int:
    """Run the team's command where the user stands, not at the repo root."""
    if not cmd:
        raise ChiefError("nothing to run; usage: chief capture UNIT -- COMMAND...")
    proc = start_group(shlex.join(cmd), Path.cwd(), env, stream(sys.stdout), stream(sys.stderr), keep_cloud=True)
    try:
        code = proc.wait()
    finally:
        kill_group(proc)
    if code == 127:
        print(f"chief capture: `{cmd[0]}` exited 127: command not found; install it or put it on PATH", file=sys.stderr)
    return code


def merge(path: Path, new: list, cap: int, key) -> tuple[int, int, int]:
    """Append the entries of `new` that `path` does not hold yet, at most `cap`. Returns (added, duplicates, dropped)."""
    have = {key(r) for r in read_jsonl(path)}
    fresh = [r for r in dedupe(new) if key(r) not in have]
    added = fresh[:cap]
    if added:
        with open(path, "a+b") as f:  # a hand-written file may lack its final newline
            f.seek(0, os.SEEK_END)
            if f.tell():
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    f.write(b"\n")
        with open(path, "a", encoding="utf-8") as f:
            f.write("".join(json.dumps(r, sort_keys=True) + "\n" for r in added))
    return len(added), len(new) - len(fresh), len(fresh) - len(added)


def capture_module(root: Path, cfg: dict, unit: dict, cmd: list, tmp: Path) -> tuple[list, int]:
    sources = unit_files(root, unit, "source", assets=False)
    for f in sources:
        lang = lang_of(cfg, f)
        if not lang or lang["name"] != "python":
            raise ChiefError(f"capture supports python modules and services today; for {lang['name'] if lang else f.suffix} "
                             "add inputs by hand")
    out = tmp / "capture.jsonl"
    out.touch()
    old = os.environ.get("PYTHONPATH")
    entry = str(sources[0].resolve())  # the driver loads the entry file only
    env = {"PYTHONPATH": str(HERE / "py") + (os.pathsep + old if old else ""), "CHIEF_CAPTURE_FILE": str(out),
           "CHIEF_CAPTURE_SOURCES": entry}
    code = run_command(cmd, env)
    rows = read_jsonl(out)
    if not rows and code != 127:
        print("chief capture: no calls recorded; if the tests do call this unit, check that the command did not reset "
              "PYTHONPATH, run python with -I or -S, or run inside another container", file=sys.stderr)
    return rows, code


def capture_service(root: Path, unit: dict, cmd: list, tmp: Path) -> tuple[list, int]:
    name, run = unit["name"], unit.get("run", {})
    var = unit.get("capture", {}).get("env")
    if not var:
        raise ChiefError(f'{name}: unit.json has no capture.env; add {{"capture": {{"env": "API_URL"}}}} naming the '
                         "variable your test command reads as the server's base URL")
    if not run.get("source"):
        raise ChiefError(f"{name}: unit.json has no run.source command; add it under run")
    (tmp / "logs").mkdir()
    with World(root, unit, tmp / "world") if unit.get("world") else nullcontext() as w:
        try:
            proc, port = start_server(run["source"], root / run.get("source_cwd", "."), w.case(0) if w else {},
                                      run.get("ready", "/"), run.get("startup_timeout", 60), logs=tmp / "logs",
                                      owner=name, root=root)
        except ServerStartError as e:
            raise ChiefError(f"{name}: {e}\nfix: make run.source listen on {{port}} and answer run.ready "
                             f"(or raise run.startup_timeout), then run chief capture {name}") from None
        try:
            rec = Recorder(port)
            try:
                code = run_command(cmd, {var: f"http://127.0.0.1:{rec.port}"})
            finally:
                rec.stop()
        finally:
            stop_server(proc)
    return ([{"name": "captured", "requests": rec.requests}] if rec.requests else []), code


def capture(root: Path, cfg: dict, unit: dict, cmd: list, cap: int) -> tuple[int, int, int, int]:
    """Run `cmd` under capture and append what it called. Returns (added, duplicates, dropped, exit code of cmd)."""
    tmp = Path(tempfile.mkdtemp(prefix="chief-capture-"))
    try:
        if unit.get("kind", "module") == "service":
            rows, code = capture_service(root, unit, cmd, tmp)
            path, key = unit_dir(root, unit["name"]) / "sessions.jsonl", lambda s: json.dumps(s["requests"], sort_keys=True)
        elif unit.get("kind", "module") == "module":
            rows, code = capture_module(root, cfg, unit, cmd, tmp)
            path, key = unit_dir(root, unit["name"]) / "inputs.jsonl", lambda c: json.dumps(c, sort_keys=True)
        else:
            raise ChiefError(f"capture supports python modules and services today; for {unit['kind']} units add inputs by hand")
    finally:
        release_tmp(tmp)
    return (*merge(path, rows, cap, key), code)
