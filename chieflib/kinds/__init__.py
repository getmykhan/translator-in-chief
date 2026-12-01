"""Unit kinds. Each kind module implements calls, run, describe, name_of and coverage."""
from __future__ import annotations

from chieflib.core import ChiefError
from chieflib.kinds import command, module, service, workflow

KINDS = {"module": module, "command": command, "service": service, "workflow": workflow}


def get_kind(unit: dict):
    k = unit.get("kind", "module")
    if k not in KINDS:
        raise ChiefError(f"{unit['name']}: unknown unit kind {k!r}; known: {', '.join(KINDS)}")
    return KINDS[k]
