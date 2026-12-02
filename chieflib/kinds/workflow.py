"""The workflow kind: an orchestration DAG. The answer is its shape (tasks, upstream edges, retries, schedule)."""
from __future__ import annotations

import json
from pathlib import Path

from chieflib.core import ChiefError, fill, refuse_impl, run_shell, tail, unit_dir
from chieflib.drivers import build

FIX = "make the command print the shape JSON as its last stdout line"


def calls(root: Path, cfg: dict, unit: dict) -> list:
    return [{"shape": True}]


def _shape(root: Path, cfg: dict, unit: dict, side: str) -> dict:
    name = unit["name"]
    spec = unit.get("shape", {})
    if not spec.get(side):
        raise ChiefError(f"{name}: unit.json has no shape.{side} command; add it under shape")
    cmd = fill(spec[side], name, root=root)
    timeout = spec.get("timeout", cfg.get("timeout", 600))
    proc = run_shell(cmd, root / spec.get(f"{side}_cwd", "."), "", None, timeout)
    why = f"{name}: shape.{side} `{cmd}` exited {proc.returncode}" if proc.returncode else None
    shape = None
    if not why:
        lines = proc.stdout.strip().splitlines()
        try:
            shape = json.loads(lines[-1]) if lines else None
        except ValueError:
            pass
        dags = shape.get("dags") if isinstance(shape, dict) else None
        if not isinstance(dags, dict) or not all(
                isinstance(d, dict) and isinstance(d.get("tasks", {}), dict)
                and all(isinstance(t, dict) and isinstance(t.get("upstream", []), list) for t in d.get("tasks", {}).values())
                for d in dags.values()):
            why = f"{name}: shape.{side} `{cmd}` did not print a shape ({{\"dags\": {{...}}}})"
    if why:  # a crash is the command's own problem: its stderr says what, not the shape advice
        fix = "make the command run here; its stderr above names what failed" if proc.returncode else FIX
        raise ChiefError(f"{why}\n{tail(proc.stderr)}\nfix: {fix}")
    return shape


def _normal(shape: dict) -> dict:
    dags = {}
    for dag, d in shape["dags"].items():
        tasks = {t: {**v, "upstream": sorted(v.get("upstream", []), key=str)} for t, v in sorted(d.get("tasks", {}).items())}
        dags[dag] = {**d, "tasks": tasks}
    return {"dags": dict(sorted(dags.items()))}


def run(root: Path, cfg: dict, unit: dict, side: str, calls: list, impl: Path | None = None) -> tuple[list, int | None]:
    refuse_impl(unit, impl)
    if side == "target":
        build(root, cfg, cfg["languages"][cfg["canonical"]])
    return [{"ok": _normal(_shape(root, cfg, unit, side))} for _ in calls], None


def describe(call: dict) -> str:
    return "workflow shape"


def name_of(call: dict) -> str:
    return "shape"


def coverage(root: Path, cfg: dict, unit: dict, cases: list) -> list[str]:
    mapped = unit.get("tasks", {})
    out = []
    for dag, d in _shape(root, cfg, unit, "source")["dags"].items():
        out += [f'task {dag}.{t} has no parity unit in "tasks"' for t in sorted(d.get("tasks", {})) if t not in mapped]
    out += [f"task {t} maps to unit {n}, which does not exist"
            for t, n in sorted(mapped.items()) if not unit_dir(root, n).is_dir()]
    return out
