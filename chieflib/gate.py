from __future__ import annotations

import json
import posixpath
from pathlib import Path

from chieflib.core import (
    CHIEF_RULES,
    CLOCK_GONE,
    ChiefError,
    all_repo_files,
    all_units,
    exempt_reason,
    exempt_why,
    is_approved,
    is_test,
    is_vendored,
    lang_of,
    load_cases,
    load_plan,
    pattern_files,
    patterns,
    plural,
    repo_files,
    sha256,
    side_hash,
    todo_markers,
    unit_dir,
)
from chieflib.kinds import get_kind
from chieflib.values import scenario


def planned(root: Path, cfg: dict) -> list:
    """Files the plan covers whose unit has no unit.json yet: planned, not yet migrated."""
    plan = load_plan(root)
    if not plan:
        return []
    return sorted(f for u in plan["units"] if u["status"] != "exempt" and not (unit_dir(root, u["name"]) / "unit.json").is_file()
                  for f in u["files"])


def upstream(root: Path, files: set) -> dict:
    """sha256 of every file in the plan units that the units holding `files` depend on, transitively."""
    try:
        plan = load_plan(root)
    except ChiefError:  # a corrupt plan is reported elsewhere; recording still works
        plan = None
    if not plan:
        return {}
    units = {u["name"]: u for u in plan["units"]}
    todo = [d for u in plan["units"] if files & set(u.get("files", [])) for d in u.get("deps", [])]
    seen: set = set()
    while todo:
        n = todo.pop()
        if n not in seen and n in units:
            seen.add(n)
            todo += units[n].get("deps", [])
    deps = sorted({f for n in seen for f in units[n].get("files", [])} - files)
    return {f: sha256(root / f) for f in deps if (root / f).is_file()}


BLIND = ("chief:unencodable", "chief:missing", "chief:protocol", "chief:too-large")  # the driver never saw the code's answer
PERSON = "not approved by a person"  # marks a problem only a person can clear; live_status reads it as needs-approval


def blind(case: dict) -> list:
    """(name, err) for each answer in a recorded case that is a driver limit, not the code's behavior."""
    call, e = case.get("call"), case.get("expect")
    if not isinstance(call, dict) or not isinstance(e, dict):
        return []
    answers = [e] + (e["ok"] if scenario(call) and isinstance(e.get("ok"), list) else [])
    name = call.get("fn") or call.get("new")
    return [(name, a["err"]) for a in answers if isinstance(a, dict) and str(a.get("err", "")).startswith(BLIND)]


def never_succeed(kind, cases: list) -> list:
    """Names whose every recorded case fails: the success path never ran, so a port that breaks it still matches.
    A kind without `failed` (service, workflow) has no such names."""
    failed = getattr(kind, "failed", None)
    if failed is None:
        return []
    seen: dict = {}
    for c in cases:
        name = kind.name_of(c["call"])
        seen[name] = seen.get(name, True) and isinstance(c.get("expect"), dict) and failed(c["expect"])
    return [n for n, all_failed in seen.items() if all_failed]


def stale(root: Path, name: str, unit: dict, header: dict, source_hash: str) -> str | None:
    """Why the recorded cases are older than the source or a file it imports through the plan; None when current."""
    src = ", ".join(patterns(unit, "source", assets=False))
    if header.get("source_sha256") != source_hash:
        return f"{name}: {src} changed since its cases were recorded; run `chief record {name}`"
    moved = [f for f, h in (header.get("upstream") or {}).items() if not (root / f).is_file() or sha256(root / f) != h]
    if moved:
        return (f"{name}: {', '.join(moved[:3])} changed since its cases were recorded ({src} depends on it); "
                f"run `chief record {name}`")
    return None


def parked(name: str, why: str) -> str:
    return (f"{name}: blocked: {why}; to finish it run `chief block {name} --clear`, "
            "or propose an exemption for its files with `chief exempt FILE --why` for a person to approve")


def unrecorded(root: Path, cfg: dict, unit: dict, cases: list, header: dict | None = None) -> list:
    """Calls the unit's inputs and specs hold that its recorded cases do not, as after `chief capture` or a new
    number in the source. Calls `chief record` left out for answering past 1 MB count as recorded."""
    try:
        calls = get_kind(unit).calls(root, cfg, unit)
    except ChiefError:  # a broken spec fails elsewhere, with its own message
        return []
    have = {json.dumps(c, sort_keys=True) for c in [x["call"] for x in cases] + (header or {}).get("too_large", [])}
    return [c for c in calls if json.dumps(c, sort_keys=True) not in have]


def pending(root: Path, cfg: dict, check_stamps: bool = True) -> list:
    """Everything that blocks a merge without running any code."""
    units = all_units(root)
    problems = []
    covered = set()
    plan = None if cfg.get("strict") else load_plan(root)
    blocked = {u["name"]: u.get("why") or "no reason given" for u in plan["units"] if u["status"] == "blocked"} if plan else {}
    for name, u in units.items():
        header, cases = load_cases(root, name)
        src_label, dst_label = ", ".join(patterns(u, "source", assets=False)), ", ".join(patterns(u, "target"))
        for pat in patterns(u, "source"):  # a glob that matches nothing must not hide the ones that do
            covered.update(f.relative_to(root).as_posix() for f in pattern_files(root, pat))
        if name in blocked:  # parked on purpose: its TODOs and missing target are expected, the reason is the news
            problems.append(parked(name, blocked[name]))
            continue
        todo = todo_markers(u)
        try:
            source_hash = side_hash(root, u, "source")
        except ChiefError:
            source_hash = None
        if todo:  # checked first: an unfilled world names "TODO" as its seed path, which reads as a missing source
            problems.append(f"{name}: unit.json still has TODO markers at {', '.join(todo[:3])}; fill them in "
                            f"(chief-translate references/kinds.md and world.md), then run `chief record {name}`")
        elif isinstance(u.get("world"), dict) and "clock" in u["world"]:
            problems.append(f"{name}: {CLOCK_GONE}")
        elif source_hash is None:
            problems.append(f"{name}: source {src_label} is missing")
        elif not cases:
            problems.append(f"{name}: no recorded cases; run `chief record {name}`")
        elif why := stale(root, name, u, header, source_hash):
            problems.append(why)
        elif header.get("unshown"):
            problems.append(f"{name}: {src_label} changed, but no recorded input answers differently from the version "
                            f"recorded before, so a port that never picked up the change still passes; add an input "
                            f"that shows the change and run `chief record {name}`, or `chief record {name} --same` if "
                            f"the behavior did not change")
        elif new := unrecorded(root, cfg, u, cases, header):  # a port that breaks on them would pass
            problems.append(f"{name}: {plural(len(new), 'input')} not recorded yet, e.g. {get_kind(u).describe(new[0])}; "
                            f"run `chief record {name}`")
        elif thin := [n for n in never_succeed(get_kind(u), cases) if n not in (u.get("skip") or {})]:
            problems.append(f"{name}: every recorded case of {', '.join(thin)} fails, so the success path never ran and a "
                            f"port that breaks it still passes; add an input that succeeds, then `chief record {name}`. "
                            f"If it never succeeds by design, propose `chief exempt {name}::{thin[0]} --why TEXT` for a "
                            f"person to approve")
        try:
            target_hash = side_hash(root, u, "target")
        except ChiefError:
            problems.append(f"{name}: target {dst_label} does not exist yet")
        else:
            if check_stamps and cases:
                stamp = unit_dir(root, name) / "verified.json"
                ok = stamp.is_file() and json.loads(stamp.read_text()) == verify_stamp(root, u, target_hash)
                if not ok:
                    problems.append(f"{name}: {dst_label} or its cases changed since the last pass; run `chief verify {name}`")
        hits = [h for c in cases for h in blind(c)]
        if hits:  # a port that fails the same way would match, so these cases prove nothing
            fn, err = hits[0]
            problems.append(f"{name}: {len(hits)} recorded answers are driver limits, e.g. {fn} -> {err}; "
                            f"make {fn} return plain data or drop those inputs, then run `chief record {name}`")
        for key in ("run", "shape"):  # command, service and workflow units name a folder per side
            block = u.get(key) if isinstance(u.get(key), dict) else {}
            here, there = (posixpath.normpath(str(block.get(f"{side}_cwd", "."))) for side in ("source", "target"))
            if here != there:
                problems.append(f"{name}: {key}.target_cwd is {there} but {key}.source_cwd is {here}; code that reads "
                                f"the working directory or a relative path answers differently from another folder. "
                                f"Set {key}.target_cwd to {here} and point {key}.target at the port from there")
        for fn, entry in (u.get("skip") or {}).items():
            if not is_approved(entry):
                problems.append(f"{name}: skipping {fn} is {PERSON} ({exempt_why(entry)}); "
                                f"the developer approves it with `chief exempt {name}::{fn} --approve`")
    problems += [parked(n, why) for n, why in blocked.items() if n not in units]  # blocked before it got a unit dir
    canonical = cfg["canonical"]
    # waived: planned-not-migrated files and files of plan-exempt units; nothing else
    exempt = {f for u in plan["units"] if u["status"] == "exempt" for f in u["files"]} if plan else set()
    in_plan = set(planned(root, cfg)) | exempt
    scope = set(repo_files(root, cfg.get("sources", [])))
    for rel in all_repo_files(root):  # the whole repo: narrowing `sources` must not waive what nobody signed
        lang = lang_of(cfg, rel)
        if lang and lang["name"] != canonical and rel not in covered and not exempt_reason(cfg, rel):
            if plan and rel in in_plan:
                continue  # planned, not yet migrated: see planned()
            if rel not in scope:
                if not (is_test(rel) or is_vendored(rel)):  # chief's own rules, as in the plan
                    problems.append(f"{rel}: {lang['name']} code outside `sources`, so the gate never checks it; add "
                                    f"its folder to `sources` in .chief/config.json and plan it, or propose "
                                    f"`chief exempt {rel} --why TEXT` for a person to approve")
                continue
            owner = next((u["name"] for u in plan["units"] if rel in u["files"]), None) if plan else None
            if owner:
                problems.append(f"{rel}: not in unit {owner}'s sources; add it to .chief/units/{owner}/unit.json or exempt it")
            elif plan:
                problems.append(f"{rel}: not in .chief/plan.json; run `chief plan` or exempt it")
            else:
                problems.append(f"{rel}: {lang['name']} code with no translation unit; translate it in or exempt it")
    # An exemption waives the gate, so a person signs it; an agent only proposes one (`chief exempt FILE --why`).
    for pat, entry in cfg.get("exempt", {}).items():
        if not is_approved(entry):
            problems.append(f"{pat}: exemption {PERSON} ({exempt_why(entry)}); "
                            f"the developer approves it with `chief exempt {pat} --approve`")
    for u in plan["units"] if plan else []:
        if u["status"] == "exempt" and u.get("why") not in CHIEF_RULES \
                and not all(exempt_reason(cfg, f) for f in u["files"]):
            problems.append(f"{u['name']}: exempt in .chief/plan.json without a person's approval; propose it with "
                            "`chief exempt FILE --why TEXT` and ask the developer")
    return problems


def verify_stamp(root: Path, unit: dict, target_hash: str | None = None) -> dict:
    return {
        "target_sha256": target_hash or side_hash(root, unit, "target"),
        "cases_sha256": sha256(unit_dir(root, unit["name"]) / "cases.jsonl"),
    }
