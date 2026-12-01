"""Questions about the parity graph in .chief/plan.json: what a change affects, and why a unit is stuck."""
from __future__ import annotations

import fnmatch
import html
import json
import posixpath
import re
from collections import deque
from pathlib import Path

from .core import ChiefError, all_units, pattern_files, world_paths
from .gate import pending
from .plan import _waived, is_done, next_unit, progress

LOCKFILES = {
    "python": ("requirements*.txt", "poetry.lock", "uv.lock", "Pipfile.lock"),
    "npm": ("package-lock.json", "pnpm-lock.yaml", "yarn.lock"),
    "go": ("go.mod", "go.sum"),
}


def dependents(plan: dict) -> dict:
    """Reverse adjacency: unit name -> sorted names of the units that depend on it."""
    rev: dict = {u["name"]: [] for u in plan["units"]}
    for u in plan["units"]:
        for d in u["deps"]:
            rev.setdefault(d, []).append(u["name"])
    return {k: sorted(v) for k, v in rev.items()}


def lock_ecosystem(rel: str) -> str | None:
    base = posixpath.basename(rel)
    return next((eco for eco, pats in LOCKFILES.items() if any(fnmatch.fnmatch(base, p) for p in pats)), None)


def under(rel: str, folder: str) -> bool:
    return folder in ("", ".") or rel.startswith(folder + "/")


def impact(root: Path, cfg: dict, plan: dict, files: list) -> list:
    """Units that re-verify when `files` change: their owners, lockfile users, then every transitive dependent."""
    start: dict = {}
    for f in files:
        folder = posixpath.dirname(f)
        eco = lock_ecosystem(f)
        for u in plan["units"]:
            if f in u["files"]:
                start.setdefault(u["name"], f"owns {f}")
            elif eco and any(p["source"].split(":")[0] == eco for p in u.get("packages", [])) \
                    and any(under(g, folder) for g in u["files"]):
                start.setdefault(u["name"], f"lockfile {f}")
    for name, unit in all_units(root).items():
        pats = list(unit.get("assets", [])) + world_paths(unit)
        # a hand-edited absolute or empty path matches nothing instead of crashing impact and the hook
        hit = {p.relative_to(root).as_posix() for pat in pats for p in pattern_files(root, pat)}
        for f in files:
            if f in hit:
                start.setdefault(name, f"asset {f}")
    rev = dependents(plan)
    found = {n: ([n], r) for n, r in start.items()}
    queue = deque(sorted(start))
    while queue:
        n = queue.popleft()
        for m in rev.get(n, []):
            if m not in found:
                found[m] = (found[n][0] + [m], f"depends on {n}")
                queue.append(m)
    exempt = {u["name"] for u in plan["units"] if u["status"] == "exempt"}  # nothing to re-verify, but dependents still follow
    rows = [{"unit": n, "path": p, "reason": r} for n, (p, r) in found.items() if n not in exempt]
    return sorted(rows, key=lambda r: (len(r["path"]), r["unit"]))


def live_status(root: Path, cfg: dict, plan: dict, problems: list | None = None) -> dict:
    """Each unit's status now: what `chief plan` wrote, corrected by the gate's view of done, exempt and waiting.
    Done is computed here, never read from plan.json: an old plan may still carry a stale `done`."""
    if problems is None:  # the same list progress() uses, so every view agrees
        problems = pending(root, cfg, check_stamps=False)
    units = {u["name"]: u for u in plan["units"]}
    out: dict = {}

    def status(n, visiting=()):
        if n in out:
            return out[n]
        u = units[n]
        if _waived(cfg, u):
            out[n] = "exempt"
        elif is_done(root, n, problems):
            out[n] = "done"
        elif u["status"] not in ("ready", "waits", "done"):
            out[n] = u["status"]
        elif n in visiting:  # a hand-edited cycle: leave the member waiting
            return "waits"
        else:
            ok = all(d not in units or status(d, visiting + (n,)) in ("done", "exempt") for d in u["deps"])
            out[n] = "ready" if ok else "waits"
        return out[n]

    for n in units:
        status(n)
    return out


def why(root: Path, cfg: dict, plan: dict, name: str) -> list:
    units = {u["name"]: u for u in plan["units"]}
    if name not in units:
        raise ChiefError(f"no unit named {name!r} in .chief/plan.json")
    status = live_status(root, cfg, plan).__getitem__

    def open_(n):
        return status(n) not in ("done", "exempt")

    u = units[name]
    lines = [f"{name}: {status(name)}"]
    if u.get("why"):
        lines.append(f"why: {u['why']}")
    if not open_(name):
        return lines
    # the nearest open dependency whose own dependencies are all settled: the one actually holding it up
    seen, queue = {name}, deque([[name]])
    while queue:
        path = queue.popleft()
        for d in units[path[-1]]["deps"]:
            if d in seen or d not in units:
                continue
            seen.add(d)
            if open_(d) and not any(open_(x) for x in units[d]["deps"] if x in units):
                note = status(d) + (f": {units[d]['why']}" if units[d].get("why") else "")
                lines.append("path: " + " -> ".join(path + [d]) + f" ({note})")
                return lines
            queue.append(path + [d])
    return lines


def _safe_json(data) -> str:
    """JSON that cannot close a script tag: <, > and & become unicode escapes."""
    text = json.dumps(data, ensure_ascii=False)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render_map(root: Path, cfg: dict, plan: dict) -> str:
    """The migration map as one self-contained HTML document."""
    problems = pending(root, cfg, check_stamps=False)
    live = live_status(root, cfg, plan, problems)
    nxt = next_unit(root, cfg, plan)  # stamped on purpose: an unverified port stays next
    keys = ("name", "kind", "files", "deps", "edges", "why", "target", "packages", "world")
    units = [{**{k: u.get(k) for k in keys}, "status": live[u["name"]]} for u in plan["units"]]
    data = {"name": root.name, "canonical": cfg["canonical"], "next": nxt["name"] if nxt else None, "units": units}
    fill = {
        "@@TITLE@@": html.escape(f"chief map \u00b7 {root.name}"),
        "@@EYEBROW@@": html.escape(f"chief map \u00b7 .chief/plan.json \u00b7 canonical: {cfg['canonical']}"),
        "@@NAME@@": html.escape(root.name),
        "@@PROGRESS@@": html.escape(progress(root, cfg, plan, problems).removeprefix("progress: ")),
        "@@DATA@@": _safe_json(data),
    }
    template = Path(__file__).with_name("map.html").read_text(encoding="utf-8")
    return re.sub("@@[A-Z]+@@", lambda m: fill[m.group()], template)
