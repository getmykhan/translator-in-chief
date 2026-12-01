"""The command kind: a CLI, batch script or data job. Args, stdin and input files in; exit code, stdout, files and tables out."""
from __future__ import annotations

import csv
import fnmatch
import hashlib
import json
import random
import shlex
import shutil
import tempfile
from contextlib import nullcontext
from pathlib import Path

from chieflib.core import ChiefError, fill, read_jsonl, refuse_impl, release_tmp, run_shell, unit_dir
from chieflib.drivers import build
from chieflib.specs import dedupe, gen
from chieflib.values import Unreadable, csv_table, read_table, short
from chieflib.world import World


def calls(root: Path, cfg: dict, unit: dict) -> list:
    api = unit.get("api", {})
    made = []
    if api:
        rand = unit.get("random", {})
        r = random.Random(f"{rand.get('seed', 1)}:command")
        for _ in range(api.get("count", rand.get("count", 30))):
            made.append({"args": [str(gen(s, r)) for s in api.get("args", [])], "stdin": "",
                         "files": {n: gen(s, r) for n, s in api.get("files", {}).items()}, "env": {}})
    return dedupe(read_jsonl(unit_dir(root, unit["name"]) / "inputs.jsonl") + made)


def _under(base: Path, rel: str, unit: str) -> Path:
    p = (base / rel).resolve()
    if base.resolve() not in p.parents:
        raise ChiefError(f"{unit}: input file {rel!r} escapes the input directory; use a relative path without '..'")
    return p


def _stdout(text: str, mode: str):
    if mode == "ignore":
        return None
    if mode == "json":
        return json.loads(text)
    if mode == "jsonl":
        return [json.loads(line) for line in text.split("\n") if line.strip()]
    if mode == "csv":
        return csv_table(text)
    if mode == "text":
        return text
    raise ChiefError(f"unknown outputs.stdout {mode!r}; use text, json, jsonl, csv or ignore")


def _answer(unit: dict, proc, out: Path) -> dict:
    spec = unit.get("outputs", {})
    mode = spec.get("stdout", "text")
    try:
        stdout = _stdout(proc.stdout, mode)
    except (ValueError, csv.Error) as e:  # output that does not parse is the program's behavior: show it as a mismatch
        stdout = {"chief:unreadable": f"stdout {mode}: {e}"}
    files = {}
    for p in sorted(out.rglob("*")):
        rel = p.relative_to(out).as_posix()
        if p.is_file() and any(fnmatch.fnmatch(rel, g) for g in spec.get("files", [])):
            raw = p.read_bytes()
            try:
                files[rel] = raw.decode("utf-8")
            except UnicodeDecodeError:
                files[rel] = {"sha256": hashlib.sha256(raw).hexdigest()}
    tables = {}
    for name, t in spec.get("tables", {}).items():
        path = out / t["path"]
        # a table the program never wrote is a difference to report, not a crash
        if not path.exists():
            tables[name] = None
            continue
        fmt = t.get("format", "csv")
        try:
            tables[name] = read_table(path, fmt, t.get("header", True))
        except Unreadable as e:
            tables[name] = {"chief:unreadable": f"{fmt} {t['path']}: {e}"}
    return {"exit": proc.returncode, "stdout": stdout, "files": files, "tables": tables}


def _case(root: Path, cfg: dict, unit: dict, side: str, call: dict, env: dict, work: Path) -> dict:
    run = unit.get("run", {})
    if not run.get(side):
        raise ChiefError(f"{unit['name']}: unit.json has no run.{side} command; add it under run")
    shutil.rmtree(work, ignore_errors=True)
    (work / "in").mkdir(parents=True)
    (work / "out").mkdir()
    for rel, text in call.get("files", {}).items():
        p = _under(work / "in", rel, unit["name"])
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    cmd = fill(run[side], unit["name"], **{"in": work / "in", "out": work / "out", "work": work, "root": root})
    cmd = " ".join([cmd, *(shlex.quote(str(a)) for a in call.get("args", []))])
    cwd = root / run.get(f"{side}_cwd", ".")
    timeout = run.get("timeout", cfg.get("timeout", 600))
    try:
        proc = run_shell(cmd, cwd, call.get("stdin", ""), {**env, **call.get("env", {})}, timeout)
    except ChiefError:  # run_shell's only error is the timeout, and it has already killed the process group
        return {"err": "chief:timeout"}
    if proc.returncode == 127 and ("not found" in proc.stderr or "No such file" in proc.stderr):
        return {"err": "chief:exec"}
    return {"ok": _answer(unit, proc, work / "out")}


def run(root: Path, cfg: dict, unit: dict, side: str, calls: list, impl: Path | None = None) -> tuple[list, int | None]:
    refuse_impl(unit, impl)
    if side == "target":
        build(root, cfg, cfg["languages"][cfg["canonical"]])
    tmp = Path(tempfile.mkdtemp(prefix="chief-command-"))
    answers = []
    try:
        with World(root, unit, tmp / "world") if unit.get("world") else nullcontext() as w:
            for i, call in enumerate(calls):
                try:
                    env = w.case(i) if w else {}
                except ChiefError as e:  # every World error names the unit; add only the case
                    raise ChiefError(f"{e} (case {describe(call)})") from None
                try:
                    ans = _case(root, cfg, unit, side, call, env, tmp / f"c{i}")
                except (ChiefError, OSError) as e:
                    raise ChiefError(f"{unit['name']}: case {describe(call)}: {e}") from None
                if w:
                    try:
                        ans["world"] = w.snapshot(i)
                    except ChiefError as e:
                        raise ChiefError(f"{e} (case {describe(call)})") from None
                answers.append(ans)
    finally:
        release_tmp(tmp)
    return answers, None


def describe(call: dict) -> str:
    return short(f"{' '.join(map(str, call.get('args', [])))} files={sorted(call.get('files', {}))}")


def name_of(call: dict) -> str:
    return "command"


def failed(expect: dict) -> bool:
    """The command did not run, or exited non-zero."""
    ok = expect.get("ok")
    return "err" in expect or not isinstance(ok, dict) or ok.get("exit") != 0


def coverage(root: Path, cfg: dict, unit: dict, cases: list) -> list[str]:
    return []
