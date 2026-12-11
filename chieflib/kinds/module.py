"""The module kind: public functions and classes of a source file, driven by a per-language driver.
A multi-file source names each api entry's file (`"file": "py/b.py"`), and each call runs against that file."""
from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

from chieflib.core import ChiefError, all_repo_files, is_test, lang_of, read_jsonl, release_tmp, unit_dir, unit_files
from chieflib.drivers import list_api, run_driver
from chieflib.specs import dedupe, gen_calls, test_blocks
from chieflib.values import describe
from chieflib.world import World


def entry(root: Path, unit: dict, side: str) -> Path:
    # the first matched file is the one the language driver loads; assets only count toward the hash
    return unit_files(root, unit, side, assets=False)[0]


def owner(root: Path, unit: dict, call: dict) -> Path | None:
    """The source file an api entry names for this call, or None for a single-file unit."""
    spec = unit.get("api", {}).get(name_of(call))
    f = spec.get("file") if isinstance(spec, dict) else None
    return root / f if isinstance(f, str) and f else None


def calls(root: Path, cfg: dict, unit: dict) -> list:
    own = unit_files(root, unit, "source", assets=False)
    texts = [f.read_text(errors="replace") for f in own]
    return dedupe(read_jsonl(unit_dir(root, unit["name"]) / "inputs.jsonl") + gen_calls(unit, texts, test_texts(root, unit, own)))


def test_texts(root: Path, unit: dict, own: list) -> list:
    """The parts of the team's test files, in any language, that name this unit's files or functions."""
    names = {f.stem for f in own} | {n for n in unit.get("api", {}) if n not in ("default", "TODO")}
    mine = {f.relative_to(root).as_posix() for f in own}
    out = []
    for rel in all_repo_files(root):
        f = root / rel
        if is_test(rel) and rel not in mine and not rel.startswith(".chief/") and f.stat().st_size < 2_000_000:
            # ponytail: rereads every test file per unit; read them once per run if big repos get slow
            text = test_blocks(f.read_text(errors="replace"), names)
            if text:
                out.append(text)
    return out


def run(root: Path, cfg: dict, unit: dict, side: str, calls: list, impl: Path | None = None) -> tuple[list, int | None]:
    first = impl or entry(root, unit, side)
    files = [first if impl or side != "source" else owner(root, unit, c) or first for c in calls]
    home = lang_of(cfg, entry(root, unit, "source"))  # both sides run where the original runs
    where = root / home.get("cwd", ".") if home else None
    if not unit.get("world"):
        if len(set(files)) <= 1:
            return run_driver(root, cfg, files[0] if files else first, unit["name"], calls, where=where)
        answers: list = [None] * len(calls)
        total = 0
        for f in dict.fromkeys(files):  # one driver per file, answers back in call order
            idx = [i for i, g in enumerate(files) if g == f]
            got, elapsed = run_driver(root, cfg, f, unit["name"], [calls[i] for i in idx], where=where)
            for i, a in zip(idx, got):
                answers[i] = a
            total += elapsed or 0
        return answers, total or None
    # a world means one driver process per case: code that opens its database at import time sees only its own
    answers, total = [], 0
    tmp = Path(tempfile.mkdtemp(prefix="chief-world-"))
    try:
        with World(root, unit, tmp) as w:
            for i, call in enumerate(calls):
                try:
                    env = w.case(i)
                except ChiefError as e:  # every World error names the unit; add only the case
                    raise ChiefError(f"{e} (case {describe(call)})") from None
                try:
                    got, elapsed = run_driver(root, cfg, files[i], unit["name"], [call], env, where)
                except (ChiefError, OSError, sqlite3.Error) as e:
                    raise ChiefError(f"{unit['name']}: case {describe(call)}: {e}") from None
                try:
                    got[0]["world"] = w.snapshot(i)
                except ChiefError as e:
                    raise ChiefError(f"{e} (case {describe(call)})") from None
                answers.append(got[0])
                total += elapsed or 0
    finally:
        release_tmp(tmp)
    return answers, total or None


def name_of(call: dict) -> str:
    return call.get("fn") or call.get("new")


def failed(expect: dict) -> bool:
    """The call raised (a class scenario: its constructor raised)."""
    return "err" in expect


def coverage(root: Path, cfg: dict, unit: dict, cases: list) -> list[str]:
    multi = any(isinstance(s, dict) and s.get("file") for s in unit.get("api", {}).values())
    sources = unit_files(root, unit, "source", assets=False) if multi else [entry(root, unit, "source")]
    if unit.get("world"):  # code that reads its settings at import needs the world to be listed
        tmp = Path(tempfile.mkdtemp(prefix="chief-world-"))
        try:
            with World(root, unit, tmp) as w:
                listed = [list_api(root, cfg, s, w.case(0), unit["name"]) for s in sources]
        finally:
            release_tmp(tmp)
    else:
        listed = [list_api(root, cfg, s, unit=unit["name"]) for s in sources]
    covered = {name_of(c["call"]) for c in cases}
    names = [n for one in listed if one for n in [*one["functions"], *one["classes"]]]
    return [n for n in dict.fromkeys(names) if n not in covered]
