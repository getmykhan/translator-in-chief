from __future__ import annotations

import json
from pathlib import Path

from chieflib.core import ChiefError, fill, lang_of, run_shell, tail

_built: set = set()


def build(root: Path, cfg: dict, lang: dict) -> None:
    if not lang.get("build") or lang["name"] in _built:
        return
    proc = run_shell(fill(lang["build"], root=root), root / lang.get("cwd", "."), timeout=cfg.get("timeout", 600),
                     keep_cloud=True)
    if proc.returncode:
        raise ChiefError(f"{lang['name']} build failed: {lang['build']}\n{tail(proc.stderr + proc.stdout)}")
    _built.add(lang["name"])


TOO_LARGE, TOO_LARGE_ERR = 1 << 20, "chief:too-large"  # chief records no answer past 1 MB of JSON


def run_driver(root: Path, cfg: dict, impl: Path, unit: str, calls: list,
               env: dict | None = None, where: Path | None = None) -> tuple[list, int | None]:
    """Answers to `calls` from impl's driver. The driver runs from `where` (the original's folder, so both sides see
    the same working directory) and reaches its own language folder through {cwd}."""
    lang = lang_of(cfg, impl)
    if not lang or not lang.get("driver"):
        raise ChiefError(f"no driver configured for {impl.name}; add one under languages in .chief/config.json")
    build(root, cfg, lang)
    home = root / lang.get("cwd", ".")
    cmd = fill(lang["driver"], file=impl.resolve(), unit=unit, root=root, cwd=home)
    stdin = "".join(json.dumps(c) + "\n" for c in calls)
    where = where or home
    proc = run_shell(cmd, where, stdin, env={**(env or {}), "CHIEF_UNIT": unit}, timeout=cfg.get("timeout", 600))
    results, elapsed = [], None
    for line in proc.stdout.split("\n"):
        if not line.strip():
            continue
        if len(line) > TOO_LARGE:  # a driver without its own size check
            results.append({"err": TOO_LARGE_ERR})
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            raise ChiefError(f"driver wrote a non-JSON line to stdout (does the code print?): {line[:200]}") from None
        if isinstance(row, dict) and "$elapsed_ns" in row:
            elapsed = row["$elapsed_ns"]
        else:
            results.append(row)
    if proc.returncode or len(results) != len(calls):
        stuck = f"\nfirst unanswered call: {json.dumps(calls[len(results)])[:200]}" if len(results) < len(calls) else ""
        raise ChiefError(
            f"driver failed ({len(results)}/{len(calls)} answers, exit {proc.returncode}): {cmd}{stuck}\n{tail(proc.stderr)}"
            + (f"\nthe driver ran from {where.relative_to(root).as_posix() or '.'}, the original's folder, so both sides "
               f"see the same working directory; reach {lang['name']}'s own folder with {{cwd}} in its driver command"
               if where.resolve() != home.resolve() else "")
        )
    return results, elapsed


def list_api(root: Path, cfg: dict, source: Path, env: dict | None = None, unit: str = "") -> dict | None:
    lang = lang_of(cfg, source)
    if not lang or not lang.get("driver"):
        return None
    build(root, cfg, lang)  # a prebuilt-binary driver has nothing to run on a fresh checkout
    cmd = fill(lang["driver"], file=source.resolve(), unit=unit, root=root, cwd=root / lang.get("cwd", "."))
    proc = run_shell(cmd, root / lang.get("cwd", "."), env={**(env or {}), "CHIEF_MODE": "list", "CHIEF_UNIT": unit}, timeout=120)
    if proc.returncode:
        return None
    try:
        return json.loads(proc.stdout.strip().split("\n")[-1])
    except (json.JSONDecodeError, IndexError):
        return None


def api_from_list(listed: dict) -> dict:
    """A unit.json api block from what list_api found."""
    api = {}
    for fn, params in listed["functions"].items():
        api[fn] = {"args": [p["spec"] for p in params]}
    for cls, info in listed["classes"].items():
        api[cls] = {
            "new": [p["spec"] for p in info["new"]],
            "methods": {m: [p["spec"] for p in ps] for m, ps in info["methods"].items()},
            "ops": [1, 12],
        }
    return api
