from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from chieflib.core import (
    PORT_SCOPE,
    ChiefError,
    all_units,
    exempt_reason,
    find_root,
    lang_of,
    load_config,
    load_plan,
    patterns,
    unit_owns,
)
from chieflib.gate import pending
from chieflib.graph import impact

STOP_NOTE = ("Translator in Chief: the gate is red. Fix what you can (chief-translate skill). In a migration, keep "
             "taking units from `chief next` and park one you cannot finish with `chief block UNIT --why`. Stop only "
             "when nothing you can fix is left, then tell the developer what needs them:\n- ")


def hook_output(event: str, payload: dict, root: Path | None) -> dict | None:
    if root is None:
        return None
    cfg = load_config(root)
    canonical = cfg["canonical"]
    if event == "session":
        local = root / ".chief" / "local.json"
        mine = json.loads(local.read_text())["lang"] if local.is_file() else None
        problems = pending(root, cfg)
        note = (f"This repo uses Translator in Chief: {canonical} is the canonical language and code under "
                f"{', '.join(cfg.get('sources', [])) or 'the source dirs'} is translated into it. "
                f"The developer works in {mine or 'an unset language'}. `chief status` lists pending work; "
                f"the chief-translate skill brings code in. {PORT_SCOPE}")
        if problems:
            note += f" Pending now: {'; '.join(problems[:5])}"
        return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": note}}
    if event == "post-edit":
        path = Path(payload.get("tool_input", {}).get("file_path") or "")
        if not path.is_absolute() or not path.is_relative_to(root):
            return None
        rel = path.relative_to(root).as_posix()
        lang = lang_of(cfg, rel)
        units = all_units(root)
        note = None
        owner = lambda side: next((n for n, u in units.items() if unit_owns(root, u, side, rel)), None)  # noqa: E731
        target = owner("target")
        source = None if target else owner("source")
        try:
            plan = load_plan(root) or {"units": []}
        except ChiefError:  # a bad plan must not hide the main note
            plan = {"units": []}
        held = next((u for u in plan["units"] if rel in u.get("files", [])), None)
        if target:
            note = f"{rel} is the {canonical} translation of unit {target}. Run `chief verify {target}` before you finish."
        elif source:
            targets = ", ".join(patterns(units[source], "target"))
            note = (f"{rel} is the source of unit {source}; its recorded behavior is now stale. "
                    f"Use the chief-translate skill: `chief record {source}`, update {targets}, `chief verify {source}`.")
        elif lang and lang["name"] != canonical and any(rel.startswith(d.rstrip("/") + "/") for d in cfg.get("sources", [])) \
                and not exempt_reason(cfg, rel):
            if held is None:
                note = (f"{rel} is new {lang['name']} code with no {canonical} translation yet. When it is ready, use the "
                        f"chief-translate skill to bring it in, or exempt it in .chief/config.json with a reason.")
            elif held.get("status") != "exempt":
                note = (f"{rel} is in planned unit {held['name']}, not migrated yet. `chief next` says which unit to "
                        "migrate next.")
        try:
            hit = [r["unit"] for r in impact(root, cfg, plan, [rel]) if len(r["path"]) > 1]
        except Exception:  # the impact line is a bonus; a bad plan must not hide the main note
            hit = []
        if hit:
            line = f"Impact: {len(hit)} dependent units re-verify: {', '.join(hit[:5])}"
            note = f"{note} {line}" if note else line
        return note and {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": note}}
    if event == "stop":
        if payload.get("stop_hook_active") or not cfg.get("block_stop", True):
            return None
        problems = pending(root, cfg)
        if problems:
            return {"decision": "block", "reason": STOP_NOTE + "\n- ".join(problems[:10])}
    return None


def cmd_hook(args) -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        start = Path(payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
        file_path = payload.get("tool_input", {}).get("file_path")
        root = find_root(Path(file_path).parent) if file_path else None
        out = hook_output(args.event, payload, root or find_root(start))
    except Exception as e:  # a broken hook must never break the developer's session
        print(f"chief hook {args.event}: {e}", file=sys.stderr)
        return 0
    if out:
        print(json.dumps(out))
    return 0
