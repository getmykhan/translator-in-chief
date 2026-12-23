from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from chieflib.core import (
    LANGUAGES,
    PLUGIN_ROOT,
    PORT_SCOPE,
    ChiefError,
    __version__,
    all_units,
    exempt_why,
    fill,
    find_root,
    lang_of,
    load_cases,
    load_config,
    load_plan,
    load_unit,
    pattern_files,
    patterns,
    plural,
    recorded_version,
    run_shell,
    same_code,
    shadow_tree,
    side_hash,
    tail,
    todo_markers,
    unit_dir,
    write_jsonl,
)
from chieflib.drivers import TOO_LARGE_ERR, api_from_list, list_api
from chieflib.gate import never_succeed, pending, stale, upstream, verify_stamp
from chieflib.graph import impact, live_status, lock_ecosystem, render_map, under, why
from chieflib.hooks import cmd_hook
from chieflib.kinds import get_kind
from chieflib.plan import apply_plan, block_unit, build_plan, next_unit, progress, summary
from chieflib.specs import TWISTS, literals, stretch, twists
from chieflib.values import diff, report_mismatches, same_answer, short


def label_of(unit: dict, side: str) -> str:
    return ", ".join(patterns(unit, side, assets=False))


def unhide(root: Path, dirs: list) -> list:
    """Append `!/dir/` for each of `dirs` (and each parent) that .gitignore hides, e.g. under a `/*` rule, so the cases
    and the port reach commits. Returns the lines added; outside a git repo, none."""
    ignore, added = root / ".gitignore", []
    for d in dirs:
        parts = Path(d).parts
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            try:
                hidden = subprocess.run(["git", "check-ignore", "-q", f"{prefix}/x"], cwd=root,
                                        capture_output=True).returncode == 0
            except OSError:
                return added
            if hidden:
                text = ignore.read_text() if ignore.exists() else ""
                ignore.write_text(text + ("\n" if text and not text.endswith("\n") else "") + f"!/{prefix}/\n")
                added.append(f"!/{prefix}/")
    return added


def cmd_init(root: Path, args) -> int:
    cfg_path = root / ".chief" / "config.json"
    if cfg_path.exists():
        raise ChiefError(f"{cfg_path.relative_to(root)} already exists")
    if args.canonical not in LANGUAGES:
        raise ChiefError(f"unknown language {args.canonical!r}; pick one of {', '.join(LANGUAGES)} or edit config.json")
    cfg = {"version": 1, "canonical": args.canonical, "sources": args.sources, "exempt": {}, "people": {}}
    if args.canonical_dir != ".":
        cfg["languages"] = {args.canonical: {"cwd": args.canonical_dir}}  # the built-in commands stay chief's to fix
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
    ignore = root / ".gitignore"
    lines = ignore.read_text().splitlines() if ignore.exists() else []
    extra = [p for p in (".chief/local.json", ".chief/views/", ".chief/map.html") if p not in lines]
    if extra:
        ignore.write_text("\n".join(lines + extra) + "\n")
    added = unhide(root, [".chief", args.canonical_dir])
    if added:
        print(f"chief: .gitignore hid chief's files from git; added {', '.join(added)}")
    print(f"chief: {args.canonical} is canonical; code under {', '.join(args.sources) or '(no dirs yet)'} must be translated in.")
    print("next: `chief add <source file> --target <canonical file>` for each module")
    return 0


def cmd_add(root: Path, cfg: dict, args) -> int:
    source = Path(args.source).resolve()
    if not source.is_file():
        raise ChiefError(f"no such file: {args.source}")
    if not source.is_relative_to(root):
        raise ChiefError(f"{args.source} is outside the repo at {root}")
    rel = source.relative_to(root).as_posix()
    name = args.name or source.stem.replace(".", "_")
    udir = unit_dir(root, name)
    if udir.exists():
        raise ChiefError(f"unit {name!r} already exists")
    api = api_from_list(list_api(root, cfg, source, unit=name) or {"functions": {}, "classes": {}})
    api = stretch(api, [source.read_text(errors="replace")])
    unit = {"source": rel, "target": args.target, "api": api, "random": {"seed": 1, "count": 200}}
    udir.mkdir(parents=True)
    (udir / "unit.json").write_text(json.dumps(unit, indent=2, ensure_ascii=False) + "\n")
    (udir / "inputs.jsonl").write_text("")
    todo = sum("TODO" in json.dumps(v) for v in api.values())
    print(f"chief: unit {name!r}: {rel} -> {args.target}; found {len(api)} public functions/classes")
    if todo:
        print(f"next: replace {todo} TODO input spec(s) in {(udir / 'unit.json').relative_to(root)}")
    print(f"next: add hand-picked edge cases to {(udir / 'inputs.jsonl').relative_to(root)}, then `chief record {name}`")
    lang = lang_of(cfg, args.target)
    if lang and "{chief}" not in lang.get("driver", "{chief}"):  # no bundled driver: the team writes one per language
        print(f"next: {lang['name']} has no bundled driver; for your first {lang['name']} unit, write one: "
              f"{driver_doc(lang['name'])}")
    return 0


def driver_doc(lang: str) -> Path:
    refs = PLUGIN_ROOT / "skills" / "chief-translate" / "references"
    return next((p for p in (refs / f"{lang}-driver.md", refs / "drivers" / f"{lang}.md") if p.is_file()), refs / "protocol.md")


def cmd_capture(root: Path, cfg: dict, args) -> int:
    from chieflib.capture import capture
    unit = load_unit(root, args.unit)
    if args.max < 1:
        raise ChiefError(f"--max must be at least 1 (got {args.max})")
    added, dups, dropped, code = capture(root, cfg, unit, args.command, args.max)
    cut = f", {dropped} dropped by --max {args.max}" if dropped else ""
    print(f"captured {added} new calls ({dups} duplicates skipped{cut}); run `chief record {args.unit}`")
    return code


STARTUP_FIX = {"chief:startup": "check run.source starts the server on {port}",
               "chief:exec": "check the command in run.source exists in source_cwd"}


UNSHOWN = ("no recorded input answers differently from the version recorded before, so a port that never picked up "
           "the change would still pass")


def added_literals(root: Path, old: dict) -> tuple[set, set]:
    """Numbers and strings the source holds now that the version `old` (see recorded_version) did not."""
    was = literals(data.decode(errors="replace") for data in old.values() if data)
    now = literals((root / rel).read_text(errors="replace") for rel in old)
    return now[0] - was[0], now[1] - was[1]


def shown_change(root: Path, cfg: dict, unit: dict, old: dict, calls: list, results: list) -> tuple | None:
    """How the source version `old` (see recorded_version) answers differently from the source now: (recorded calls
    that do, new calls that do, their answers now). The new calls come from specs.twists, tried only when no recorded
    call shows the change, and each must answer the same way twice on both versions. None when `old` does not run."""
    kind, cmp = get_kind(unit), unit.get("compare", {})
    differ = lambda cs, a, b: [i for i, (c, x, y) in enumerate(zip(cs, a, b)) if not same_answer(c, x, y, cmp)]  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        then = shadow_tree(root, old, Path(tmp) / "repo")
        try:
            before, _ = kind.run(then, cfg, unit, "source", calls)
        except ChiefError as e:
            print(f"chief: the version recorded before did not run here ({tail(str(e), 1)}); skipping the change check")
            return None
        shown = [calls[i] for i in differ(calls, before, results)]
        tries = [] if shown else twists(calls, *added_literals(root, old), kind.name_of, min(TWISTS, 2 * len(calls)))
        if not tries:
            return shown, [], []
        try:
            a, _ = kind.run(then, cfg, unit, "source", tries)
            b, _ = kind.run(root, cfg, unit, "source", tries)
            idx = differ(tries, a, b)
            hits = [tries[i] for i in idx]
            a2, _ = kind.run(then, cfg, unit, "source", hits) if hits else ([], None)
            b2, _ = kind.run(root, cfg, unit, "source", hits) if hits else ([], None)
        except ChiefError:  # a twisted call that stops a run shows nothing either way
            return [], [], []
    keep = [k for k in differ(hits, a2, b2)
            if same_answer(hits[k], a[idx[k]], a2[k], cmp) and same_answer(hits[k], b[idx[k]], b2[k], cmp)]
    return [], [hits[k] for k in keep], [b[idx[k]] for k in keep]


def cmd_record(root: Path, cfg: dict, args) -> int:
    if getattr(args, "repeat", None) is not None and args.repeat < 1:
        raise ChiefError(f"--repeat must be at least 1 (got {args.repeat})")
    unit = load_unit(root, args.unit)
    kind = get_kind(unit)
    todo = todo_markers(unit)
    if todo:
        raise ChiefError(f"{args.unit}: unit.json still has TODO markers at {', '.join(todo)}; "
                         f"fill them in (see references/kinds.md), then run chief record {args.unit}")
    calls = kind.calls(root, cfg, unit)
    old_header, old = load_cases(root, args.unit)
    now = {json.dumps(c, sort_keys=True) for c in calls}
    gone = [c["call"] for c in old if json.dumps(c["call"], sort_keys=True) not in now]
    fresh = len(calls)
    calls = calls + ([] if getattr(args, "drop", False) else gone)  # coverage never shrinks unless someone asks
    if not calls:
        raise ChiefError("nothing to record: add inputs.jsonl lines or api specs")
    results, elapsed = kind.run(root, cfg, unit, "source", calls)
    # a kept call to a function the source no longer has answers chief:missing; nothing is left to check there
    keep = [i < fresh or not str(r.get("err", "")).startswith("chief:missing") for i, r in enumerate(results)]
    calls = [c for c, k in zip(calls, keep) if k]
    results = [r for r, k in zip(results, keep) if k]
    kept = calls[fresh:]
    big = [c for c, r in zip(calls, results) if r.get("err") == TOO_LARGE_ERR]
    if big:  # an answer past 1 MB makes a cases file no one reads and can sink the run; leave it out, by name
        pairs = [(c, r) for c, r in zip(calls, results) if r.get("err") != TOO_LARGE_ERR]
        calls, results = [c for c, _ in pairs], [r for _, r in pairs]
        kept = [c for c in kept if c not in big]
    for c, r in zip(calls, results):
        fix = STARTUP_FIX.get(r.get("err"))
        if fix:
            raise ChiefError(f"{args.unit}: case {kind.describe(c)}: the source did not run ({r['err']}); {fix}; "
                             f"nothing was recorded. Then run chief record {args.unit}")
    again = getattr(args, "repeat", None) or (2 if unit.get("kind", "module") == "module" else 1)
    cmp = unit.get("compare", {})
    for _ in range(again - 1):
        second, _ns = kind.run(root, cfg, unit, "source", calls)
        bad = [(c, a, b) for c, a, b in zip(calls, results, second) if not same_answer(c, a, b, cmp)]
        if bad:
            lines = [f"nondeterministic: {len(bad)} cases answered differently on two runs"]
            for c, a, b in bad[:5]:
                lines.append(f"  {kind.describe(c)}\n    first  {short(a)}\n    second {short(b)}")
            lines.append("pass the clock, randomness or ids in as arguments, or add a world")
            raise ChiefError("\n".join(lines))
    src = label_of(unit, "source")
    header = {"$chief": {"version": 1, "source": src, "source_sha256": side_hash(root, unit, "source"), "elapsed_ns": elapsed}}
    since = old_header.get("unshown") or old_header.get("source_sha256")
    if old_header.get("same") and old_header.get("source_sha256") == header["$chief"]["source_sha256"]:
        header["$chief"]["same"] = old_header["same"]  # the gate names it until the source changes again
    if old and since and since != header["$chief"]["source_sha256"]:  # the source changed: does an input show it?
        before = recorded_version(root, unit, since)
        if before is None:
            print(f"chief: the version of {src} the last recording came from is not in git, so chief cannot check that "
                  "an input shows the change; commit the source together with its cases")
        elif all(same_code(cfg, rel, data, (root / rel).read_bytes()) for rel, data in before.items()):
            print(f"chief: {src} changed only in comments or blank lines since the last recording; nothing to show")
        elif (change := shown_change(root, cfg, unit, before, calls, results)) is None:
            pass  # that version did not run here; shown_change said so
        elif shown := change[0]:
            print(f"chief: {plural(len(shown), 'input')} answer{'s' if len(shown) == 1 else ''} differently from the "
                  f"version recorded before, e.g. {kind.describe(shown[0])}")
        elif found := change[1]:
            calls, results = calls + found, results + change[2]
            one = len(found) == 1
            print("chief: no recorded input answers differently from the version recorded before, but chief found "
                  f"{plural(len(found), 'new input')} that {'does' if one else 'do'}, e.g. {kind.describe(found[0])}; "
                  f"recorded {'it' if one else 'them'}" + ("; --same does not apply" if getattr(args, "same", False) else ""))
        elif getattr(args, "same", False):
            header["$chief"]["same"] = since
            print("chief: no input answers differently from the version recorded before; recorded as the same behavior, "
                  "and `chief gate` says so until the source changes again")
        else:
            header["$chief"]["unshown"] = since
            print(f"chief: {src} changed, but {UNSHOWN}; add an input that shows the change and record again, or pass "
                  "--same if the behavior did not change")
    own = {f.relative_to(root).as_posix() for pat in patterns(unit, "source", assets=False) for f in pattern_files(root, pat)}
    if big:  # the gate reads these as recorded, so it does not ask for them again
        header["$chief"]["too_large"] = big
    deps = upstream(root, own)
    if deps:  # files this unit imports through the plan graph: editing one makes these cases stale
        header["$chief"]["upstream"] = deps
    cases = [{"call": c, "expect": r} for c, r in zip(calls, results)]
    timeless = lambda h: {**h, "elapsed_ns": None}  # noqa: E731
    if old != cases or timeless(old_header) != timeless(header["$chief"]):  # same answers: keep the file byte for byte
        write_jsonl(unit_dir(root, args.unit) / "cases.jsonl", [header] + cases)
    stats: dict = {}
    for c, r in zip(calls, results):
        s = stats.setdefault(kind.name_of(c), {"n": 0, "err": 0, "outs": set()})
        s["n"] += 1
        s["err"] += "err" in r
        s["outs"].add(json.dumps(r, sort_keys=True))
    print(f"chief: recorded {plural(len(calls), 'case')} from {src}")
    if big:
        print(f"chief: left out {plural(len(big), 'input')} whose answer{'s pass' if len(big) > 1 else ' passes'} 1 MB, "
              f"e.g. {kind.describe(big[0])}")
    failing = set(never_succeed(kind, cases))
    for fn, s in sorted(stats.items()):
        flag = ("  <- every case fails, so the success path never ran; add an input that succeeds" if fn in failing else
                "  <- every case has the same answer; these cases cannot catch a wrong translation" if len(s["outs"]) < 2 else "")
        print(f"  {fn}: {plural(s['n'], 'case')}, {plural(s['err'], 'error')}, {plural(len(s['outs']), 'distinct answer')}{flag}")
    internal = [r["err"] for r in results if str(r.get("err", "")).startswith("chief:")]
    if internal:
        print(f"warning: {len(internal)} cases hit driver limits, e.g. {internal[0]}; adjust the inputs or the API")
    missing = kind.coverage(root, cfg, unit, cases)
    if missing:
        print(f"warning: no cases for {', '.join(missing)}; `chief gate` will fail until they have some")
    if kept:
        print(f"chief: kept {plural(len(kept), 'recorded call')} the inputs no longer hold, e.g. {kind.describe(kept[0])}; "
              f"`chief record {args.unit} --drop` discards them")
    elif gone and getattr(args, "drop", False):
        print(f"chief: dropped {plural(len(gone), 'recorded call')} the inputs no longer hold, e.g. {kind.describe(gone[0])}")
    return 0


def cmd_verify(root: Path, cfg: dict, args) -> int:
    unit = load_unit(root, args.unit)
    kind = get_kind(unit)
    header, cases = load_cases(root, args.unit)
    if not cases:
        raise ChiefError(f"no cases yet; run `chief record {args.unit}`")
    impl = Path(args.impl).resolve() if args.impl else None
    results, elapsed = kind.run(root, cfg, unit, "target", [c["call"] for c in cases], impl)
    bad = diff(cases, results, unit.get("compare", {}))
    label = (impl.relative_to(root).as_posix() if impl.is_relative_to(root) else str(impl)) if impl else label_of(unit, "target")
    if bad:
        print(report_mismatches(bad, len(cases), label, describe=kind.describe, name_of=kind.name_of,
                                cmp=unit.get("compare", {})))
        return 1
    speed = ""
    if elapsed and header.get("elapsed_ns"):
        ratio = header["elapsed_ns"] / elapsed
        per_case = lambda ns: f"{ns / len(cases) / 1000:.1f} µs/case"  # noqa: E731
        speed = f"; time in calls {per_case(elapsed)} vs source {per_case(header['elapsed_ns'])} ({ratio:.1f}x)"
    print(f"chief: {label} matches all {plural(len(cases), 'recorded case')}{speed}")
    if not args.impl:
        (unit_dir(root, args.unit) / "verified.json").write_text(json.dumps(verify_stamp(root, unit), indent=2) + "\n")
    return 0


def cmd_status(root: Path, cfg: dict, args) -> int:
    units = all_units(root)
    for name, u in units.items():
        _, cases = load_cases(root, name)
        print(f"  {name}: {label_of(u, 'source')} -> {label_of(u, 'target')} ({plural(len(cases), 'case')})")
    problems = pending(root, cfg)
    for p in problems:
        print(f"  pending: {p}")
    plan = load_plan(root)
    if plan:
        print(progress(root, cfg, plan))
    state = f"{len(problems)} pending" if problems else "all clear"
    print(f"chief: {cfg['canonical']} is canonical; {plural(len(units), 'unit')}; {state}")
    return 1 if problems else 0


def cmd_gate(root: Path, cfg: dict, args) -> int:
    fails = pending(root, cfg, check_stamps=False)
    units = all_units(root)
    for name, u in units.items():
        header, cases = load_cases(root, name)
        kind = get_kind(u)
        src, dst = label_of(u, "source"), label_of(u, "target")
        calls = [c["call"] for c in cases]
        cmp = u.get("compare", {})
        try:
            if not cases:
                continue  # already reported by pending()
            source_hash, _ = side_hash(root, u, "source"), side_hash(root, u, "target")
        except ChiefError:
            continue  # missing files already reported by pending()
        if stale(root, name, u, header, source_hash):
            continue  # pending() already said to re-record; replaying old cases would only repeat it
        try:
            honest, _ = kind.run(root, cfg, u, "source", calls)
            down = next((r["err"] for r in honest if r.get("err") in STARTUP_FIX), None)
            if down:  # never recorded (cmd_record refuses it), so the source cannot run on this machine
                fails.append(f"{name}: the source did not run ({down}); {STARTUP_FIX[down]}")
                continue
            bad = diff(cases, honest, cmp)
            if bad:
                fails.append(f"{name}: recorded cases no longer match {src}, which has not changed since its cases were "
                             "recorded: cases.jsonl was edited (record with `chief record`, never by hand), the code is "
                             "nondeterministic, or this machine runs it differently (dependency versions, OS)\n"
                             + report_mismatches(bad, len(cases), src, 3, kind.describe, kind.name_of, cmp))
                continue
            missing = kind.coverage(root, cfg, u, cases)
            skip = list(u.get("skip") or {})  # unapproved skips already fail in pending()
            missing = [m for m in missing if m not in skip]
            if missing:
                fails.append(f"{name}: no cases cover {', '.join(missing)}")
            results, _ = kind.run(root, cfg, u, "target", calls)
            bad = diff(cases, results, cmp)
            if bad:
                fails.append(report_mismatches(bad, len(cases), f"{name}: {dst}", 5, kind.describe, kind.name_of, cmp))
            else:
                notes = [plural(len(cases), "case")] + ([f"skips {', '.join(skip)}"] if skip else []) \
                    + (["behavior declared unchanged with --same"] if header.get("same") else [])
                print(f"  pass: {name} ({'; '.join(notes)})")
        except ChiefError as e:
            fails.append(f"{name}: {e}")
    lang = cfg["languages"][cfg["canonical"]]
    if lang.get("test") and not fails:
        proc = run_shell(fill(lang["test"], root=root), root / lang.get("cwd", "."), timeout=cfg.get("timeout", 600),
                         keep_cloud=True)
        if proc.returncode:
            fails.append(f"{cfg['canonical']} tests failed: {lang['test']}\n{tail(proc.stderr + proc.stdout)}\n{PORT_SCOPE}")
    for f in fails:
        print(f"  FAIL {f}")
    plan = load_plan(root)
    if plan:
        print(progress(root, cfg, plan))
    print(f"chief gate: {'FAIL' if fails else 'pass'} ({plural(len(units), 'unit')}, {plural(len(fails), 'problem')})")
    return 1 if fails else 0


def cmd_me(root: Path, cfg: dict, args) -> int:
    path = root / ".chief" / "local.json"
    if args.lang:
        if args.lang not in cfg["languages"]:
            raise ChiefError(f"unknown language {args.lang!r}; known: {', '.join(cfg['languages'])}")
        path.write_text(json.dumps({"lang": args.lang}) + "\n")
    lang = json.loads(path.read_text())["lang"] if path.is_file() else None
    print(f"chief: you work in {lang or '(unset; `chief me --lang <language>`)'}; canonical is {cfg['canonical']}")
    return 0



def cmd_plan(root: Path, cfg: dict, args) -> int:
    path = root / ".chief" / "plan.json"
    if args.apply and args.dry_run:
        raise ChiefError("--apply and --dry-run cannot go together")
    old = load_plan(root)
    if args.edges:
        p = (Path.cwd() / args.edges).resolve()
        if not p.is_relative_to(root):
            raise ChiefError(f"graphify path must be inside the repo: {args.edges}")
        edges = p.relative_to(root).as_posix()
    else:
        edges = (old or {}).get("graphify")
        if edges and not (root / edges).is_file():
            print(f"graphify: {edges} missing; its edges were dropped")
            edges = None
    plan = build_plan(root, cfg, old, edges)
    if not args.dry_run:
        path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n")
    print(summary(plan, wrote=not args.dry_run, live=live_status(root, cfg, plan)))
    if args.apply:
        created = apply_plan(root, cfg, plan)
        print(f"created {len(created)} units: {', '.join(created) or '(none)'}")
        print("commit one unit at a time: the gate checks every unit dir in full")
    return 0


NEXT_STEPS = {
    "needs-world": "needs-world: fill the world block in .chief/units/{name}/unit.json",
    "ready": "ready: translate it into {target}, then `chief record {name}` and `chief verify {name}`",
    "waits": "waits: `chief why {name}` shows what it waits on",
    "done": "done for the gate, not verified here: run `chief verify {name}`",
}


def cmd_next(root: Path, cfg: dict, args) -> int:
    plan = load_plan(root)
    if plan is None:
        raise ChiefError("no .chief/plan.json; run `chief plan` first")
    u = next_unit(root, cfg, plan)
    live = live_status(root, cfg, plan)
    if u is not None:
        u = {**u, "status": live[u["name"]]}
    if u is None:
        print("queue empty")
        waiting = [n for n, s in live.items() if s == "needs-approval"]
        if waiting:
            print(f"{len(waiting)} unit{'s wait' if len(waiting) > 1 else ' waits'} on a person: {', '.join(waiting)} "
                  "(`chief why UNIT` names what to approve)")
    elif args.json:
        print(json.dumps(u, indent=2, ensure_ascii=False))
    else:
        print(f"next: {u['name']} ({u['kind']}): {', '.join(u['files'])} -> {u['target']}")
        if not (unit_dir(root, u["name"]) / "unit.json").is_file():
            print(f"run `chief plan --apply` to create .chief/units/{u['name']}/unit.json")
        if u.get("why"):
            print(f"why: {u['why']}")
        step = NEXT_STEPS.get(u["status"], "{status}: `chief why {name}` explains it")
        print(step.format(name=u["name"], target=u["target"], status=u["status"]))
    return 0


def _git_files(root: Path, base: str) -> list:
    found = []
    for cmd in (["diff", "--name-only", "--relative", f"{base}...HEAD"], ["diff", "--name-only", "--relative", "HEAD"],
                ["ls-files", "--others", "--exclude-standard"]):
        try:
            proc = subprocess.run(["git", *cmd], cwd=root, capture_output=True, text=True)
        except OSError as e:
            raise ChiefError(f"git failed: {e}") from None
        if proc.returncode:
            raise ChiefError(f"git {' '.join(cmd[:2])} failed: {(proc.stderr or proc.stdout).strip()}")
        found += proc.stdout.split("\n")
    return [f for f in dict.fromkeys(found) if f]


def cmd_impact(root: Path, cfg: dict, args) -> int:
    if not args.files and not args.git:
        print("chief impact: give FILE... or --git BASE", file=sys.stderr)
        return 2
    plan = load_plan(root)
    if plan is None:
        raise ChiefError("no .chief/plan.json; run `chief plan` first")
    asked = []
    for f in args.files:
        p = (Path.cwd() / f).resolve()
        asked.append(p.relative_to(root).as_posix() if p.is_relative_to(root) else f)
    git = _git_files(root, args.git) if args.git else []
    rows = impact(root, cfg, plan, list(dict.fromkeys(asked + git)))
    owned = {f for u in plan["units"] for f in u["files"]}
    reached = {r["reason"] for r in rows}
    seen = lambda f: f"lockfile {f}" in reached or f"asset {f}" in reached  # noqa: E731
    lost = [f for f in asked if f not in owned and not seen(f)]
    # changed files from git: only lockfiles and source-language files under sources are worth a warning
    sources = cfg.get("sources", [])
    foreign = lambda f: (lang_of(cfg, f) or {}).get("name") not in (None, cfg["canonical"]) and any(under(f, d) for d in sources)  # noqa: E731
    lost += [f for f in git if f not in owned and not seen(f) and f not in lost and (lock_ecosystem(f) or foreign(f))]
    migrated = {r["unit"] for r in rows if (unit_dir(root, r["unit"]) / "unit.json").is_file()}
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    elif args.names:  # what `xargs -n1 chief verify` can run: units with a unit dir
        print("".join(r["unit"] + "\n" for r in rows if r["unit"] in migrated), end="")
    else:
        for f in lost:
            print(f"{f}: not in any unit")
        for f in dict.fromkeys(asked + git):
            for u in plan["units"]:
                if u["status"] == "exempt" and f in u["files"]:
                    print(f"{f}: owned by exempt unit {u['name']}, nothing to re-verify")
        for r in rows:
            name = r["unit"] if r["unit"] in migrated else f"{r['unit']} (planned)"
            print(f"{name}  <- " + (r["reason"] if len(r["path"]) == 1 else " <- ".join(r["path"])))
        print(f"{plural(len(rows), 'unit')} re-verify")
    return 0


def cmd_map(root: Path, cfg: dict, args) -> int:
    plan = load_plan(root)
    if plan is None:
        raise ChiefError("no .chief/plan.json; run `chief plan` first")
    out = (Path.cwd() / args.out).resolve() if args.out else root / ".chief" / "map.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_map(root, cfg, plan), encoding="utf-8")
    print(out)
    return 0


def cmd_why(root: Path, cfg: dict, args) -> int:
    plan = load_plan(root)
    if plan is None:
        raise ChiefError("no .chief/plan.json; run `chief plan` first")
    print("\n".join(why(root, cfg, plan, args.unit)))
    return 0


def cmd_exempt(root: Path, cfg: dict, args) -> int:
    if not args.why and not args.approve:
        print("chief exempt: give --why TEXT to propose an exemption, or --approve to sign one", file=sys.stderr)
        return 2
    who = None
    if args.approve:
        name = subprocess.run(["git", "config", "user.name"], cwd=root, capture_output=True, text=True).stdout.strip()
        who = name or os.environ.get("USER")
        if not who:  # an approval names a person; "unknown" would sign for nobody
            raise ChiefError('an approval carries your name; set it with `git config user.name "Your Name"` and run again')
    docs: dict = {}  # json file -> parsed content, written once every argument checks out
    done = []
    for f in args.paths:
        if "::" in f:  # UNIT::NAME: one function, class or route the unit's cases may leave uncovered
            unit, key = f.split("::", 1)
            path, field = unit_dir(root, unit) / "unit.json", "skip"
            if not path.is_file():
                raise ChiefError(f"no unit {unit}; `chief status` lists the units")
        else:
            p = (Path.cwd() / f).resolve()
            key = p.relative_to(root).as_posix() if p.is_relative_to(root) else f
            path, field = root / ".chief" / "config.json", "exempt"
        table = docs.setdefault(path, json.loads(path.read_text())).setdefault(field, {})
        if key not in table and not args.why:
            print(f"chief exempt: no exemption for {f}; propose it first with --why", file=sys.stderr)
            return 2
        why = args.why or exempt_why(table[key])
        table[key] = {"why": why, "approved_by": who, "approved_on": datetime.date.today().isoformat()} if who else why
        done.append(f"{'approved' if who else 'proposed'}: {f} ({why})")
    for path, raw in docs.items():
        path.write_text(json.dumps(raw, indent=2) + "\n")
    print("\n".join(done))
    if not who:
        print("the gate stays red until a person approves it with `chief exempt PATH --approve`")
    return 0


def cmd_block(root: Path, cfg: dict, args) -> int:
    block_unit(root, args.unit, None if args.clear else args.why)
    print(f"{'unblocked' if args.clear else 'blocked'}: {args.unit}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="chief", description="Record behavior in any language, replay it against the canonical translation, gate merges.")
    p.add_argument("--version", action="version", version=f"chief {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init", help="make this repo a chief repo")
    s.add_argument("--canonical", default="rust", help="destination language every module ends up in")
    s.add_argument("--canonical-dir", default=".", help="where the canonical project lives (e.g. crate)")
    s.add_argument("--sources", nargs="*", default=[], help="dirs whose non-canonical code must be translated in")
    s = sub.add_parser("add", help="register a source file as a translation unit")
    s.add_argument("source")
    s.add_argument("--target", required=True, help="canonical file the translation lives in")
    s.add_argument("--name")
    s = sub.add_parser("record", help="run the source on every input and store the answers as cases")
    s.add_argument("unit")
    s.add_argument("--repeat", type=int, metavar="N", help="runs that must agree (default 2 for module units, 1 otherwise)")
    s.add_argument("--same", action="store_true",
                   help="the source changed but its behavior did not: record without an input that shows a difference")
    s.add_argument("--drop", action="store_true",
                   help="discard recorded calls the inputs no longer hold (kept and re-recorded by default)")
    s = sub.add_parser("verify", help="build the canonical code and replay a unit's cases against it")
    s.add_argument("unit")
    s.add_argument("--impl", help="replay against another file instead, e.g. a view in your language")
    s = sub.add_parser("capture", help="turn your test run into inputs: chief capture UNIT -- COMMAND...",
                       usage="chief capture [-h] [--max N] UNIT -- COMMAND...")
    s.add_argument("unit")
    s.add_argument("--max", type=int, default=500, metavar="N", help="most new inputs to add (default 500)")
    s = sub.add_parser("plan", help="scan the whole repo and write .chief/plan.json: units, kinds, worlds, packages")
    s.add_argument("--dry-run", action="store_true", help="print the summary without writing the plan")
    s.add_argument("--apply", action="store_true", help="also create a unit dir for every planned unit that has none")
    s.add_argument("--edges", metavar="PATH", help="Graphify graph.json: add its code links for languages chief cannot scan")
    s = sub.add_parser("next", help="the next unit to migrate: leaves first, skipping blocked ones")
    s.add_argument("--json", action="store_true", help="print the plan unit as JSON")
    s = sub.add_parser("exempt", help="propose an exemption (--why); a person signs it (--approve)")
    s.add_argument("paths", nargs="+", metavar="PATH", help="file or glob, relative to the current directory")
    s.add_argument("--why", help="the reason; the gate stays red until a person approves it")
    s.add_argument("--approve", action="store_true", help="sign it with your git user.name; agents never pass this")
    s = sub.add_parser("block", help="park a unit in the plan with a reason, or --clear to unblock it")
    s.add_argument("unit")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--why")
    g.add_argument("--clear", action="store_true", help="drop the block, its reason and keep; the unit is ready again")
    s = sub.add_parser("impact", help="which units re-verify when these files change")
    s.add_argument("files", nargs="*", metavar="FILE")
    s.add_argument("--git", metavar="BASE", help="also use files changed since BASE (BASE...HEAD) and uncommitted ones")
    s.add_argument("--names", action="store_true", help="print bare names of the units that have a unit dir")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("map", help="write the migration map as one HTML file and print its path")
    s.add_argument("--out", metavar="PATH", help="where to write it (default .chief/map.html)")
    s = sub.add_parser("why", help="why a unit is not done, and what holds it up")
    s.add_argument("unit")
    sub.add_parser("status", help="list units and anything blocking a merge (runs no code)")
    sub.add_parser("gate", help="full merge check: re-run sources, replay every unit, run canonical tests")
    s = sub.add_parser("me", help="show or set the language you work in (stored outside git)")
    s.add_argument("--lang")
    s = sub.add_parser("hook", help="Claude Code hook entry point (reads hook JSON on stdin)")
    s.add_argument("event", choices=["session", "post-edit", "stop"])
    argv = list(sys.argv[1:] if argv is None else argv)
    command: list = []
    if argv[:1] == ["capture"] and "--" in argv:  # everything after the first -- is the team's command, untouched
        i = argv.index("--")
        argv, command = argv[:i], argv[i + 1:]
    args = p.parse_args(argv)
    if args.cmd == "capture":
        if not command:
            print("chief: error: usage: chief capture UNIT [--max N] -- CMD... (the command that runs your tests follows --)",
                  file=sys.stderr)
            return 2
        args.command = command
    if args.cmd == "hook":
        return cmd_hook(args)
    try:
        if args.cmd == "init":
            return cmd_init(Path.cwd(), args)
        root = find_root(Path.cwd())
        if root is None:
            raise ChiefError("not in a chief repo (no .chief/config.json above here); run `chief init`")
        cfg = load_config(root)
        return {"add": cmd_add, "record": cmd_record, "capture": cmd_capture, "verify": cmd_verify, "status": cmd_status,
                "gate": cmd_gate, "me": cmd_me, "plan": cmd_plan, "next": cmd_next, "block": cmd_block, "exempt": cmd_exempt,
                "impact": cmd_impact, "why": cmd_why, "map": cmd_map}[args.cmd](root, cfg, args)
    except ChiefError as e:
        print(f"chief: error: {e}", file=sys.stderr)
        return 2
