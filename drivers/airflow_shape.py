#!/usr/bin/env python3
"""Print the shape of every Airflow DAG a file defines, as the last stdout line: {"dags": {id: {schedule, tasks}}}."""
from __future__ import annotations

import json
import os
import runpy
import sys


def _schedule(dag):
    tt = getattr(dag, "timetable", None)
    for v in (getattr(dag, "schedule_interval", None), getattr(dag, "schedule", None), getattr(tt, "summary", None)):
        if v is not None:
            return None if str(v) == "None" else str(v)  # NullTimetable.summary is the string "None"
    return None


def _dagbag(path):
    """Every DAG Airflow itself registers for the file (`with DAG(...):` without `as`, bare `@dag`), or None."""
    try:
        from airflow.models import DagBag
    except ImportError:
        return None
    try:
        bag = DagBag(dag_folder=path, include_examples=False)
    except Exception:  # any failure to load means: fall back to scanning the module globals
        return None
    return list(bag.dags.values()) if bag.dags and not bag.import_errors else None


def main(path: str) -> int:
    sys.path.insert(0, os.path.dirname(os.path.abspath(path)))
    found = _dagbag(path)
    if found is None:
        found = [v for v in runpy.run_path(path).values() if hasattr(v, "dag_id") and hasattr(v, "task_dict")]
    dags = {}
    for v in found:
        dags[v.dag_id] = {"schedule": _schedule(v), "tasks": {
            tid: {"upstream": sorted(t.upstream_task_ids), "retries": int(t.retries or 0), "kind": type(t).__name__}
            for tid, t in v.task_dict.items()}}
    if not dags:
        print(f"{path}: defines no Airflow DAGs (no module-level object with dag_id and task_dict)", file=sys.stderr)
        return 1
    print(json.dumps({"dags": dags}))
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: airflow_shape.py DAG_FILE")
    sys.exit(main(sys.argv[1]))
