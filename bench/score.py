#!/usr/bin/env python3
"""Score one finished workspace against a problem's held-out oracle. Runs inside the bench container.

The oracle never touches the agent's own tests or chief cases: it generates fresh inputs (gen.py,
a different seed than anything the agent saw), records answers from the pristine original source,
and calls the agent's Rust through a harness the agent never saw (oracle/prelude.rs + driver.rs).
"""
from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MARK = "@@ORACLE "


def load_chief(root: Path):
    loader = importlib.machinery.SourceFileLoader("chief", str(root / "bin" / "chief"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("chief", loader))
    loader.exec_module(mod)
    return mod


def run(cmd, cwd, stdin=None, timeout=900, env=None):
    return subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, **(env or {})})


def jsonl(calls) -> str:
    return "".join(json.dumps(c) + "\n" for c in calls)


def has_lone_surrogate(v) -> bool:
    if isinstance(v, str):
        return any(0xD800 <= ord(ch) <= 0xDFFF for ch in v)
    if isinstance(v, list):
        return any(has_lone_surrogate(x) for x in v)
    if isinstance(v, dict):
        return any(has_lone_surrogate(x) for x in v.values())
    return False


def expected(chief_root: Path, pdir: Path, problem: dict, calls: list, cache: Path) -> list:
    if cache.is_file():
        return [json.loads(line) for line in cache.read_text().splitlines()]
    src = pdir / Path(problem["source"]).name
    drv = "python_driver.py" if src.suffix == ".py" else "node_driver.mjs"
    cmd = ["python3" if src.suffix == ".py" else "node", str(chief_root / "drivers" / drv), str(src)]
    proc = run(cmd, pdir, jsonl(calls))
    rows = [json.loads(line) for line in proc.stdout.split("\n") if line.strip()]
    rows = [r for r in rows if "$elapsed_ns" not in r]
    if len(rows) != len(calls):
        sys.exit(f"source driver answered {len(rows)}/{len(calls)}: {proc.stderr[-2000:]}")
    cache.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return rows


def build_oracle(ws: Path, pdir: Path, problem: dict) -> tuple[Path | None, str]:
    tmp = Path(tempfile.mkdtemp(prefix="oracle-"))
    crate = tmp / "crate"
    shutil.copytree(ws / "crate", crate, ignore=shutil.ignore_patterns("target"))
    (crate / "src" / "bin").mkdir(parents=True, exist_ok=True)
    driver = (HERE / "oracle" / "prelude.rs").read_text() + "\n" + (pdir / "oracle" / "driver.rs").read_text()
    (crate / "src" / "bin" / "oracle_bench.rs").write_text(driver)
    env = {"CARGO_TARGET_DIR": str(tmp / "target")}
    # float_roundtrip: serde_json's default float parser can land one ULP off (27.051000000000002 -> 27.051)
    for dep in [["serde_json", "--features", "float_roundtrip"]] + [[d] for d in problem.get("deps", [])]:
        proc = run(["cargo", "add", "--quiet", *dep], crate, env=env, timeout=300)
        if proc.returncode:
            return None, f"cargo add {dep[0]} failed: {proc.stderr[-1500:]}"
    proc = run(["cargo", "build", "--quiet", "--release", "--bin", "oracle_bench"], crate, env=env, timeout=900)
    if proc.returncode:
        return None, proc.stderr[-4000:]
    return tmp / "target" / "release" / "oracle_bench", ""


def call_oracle(binary: Path, calls: list) -> list:
    """Answers in order. A chunk that crashes or hangs is retried one call at a time."""
    answers = []
    for i in range(0, len(calls), 200):
        chunk = calls[i:i + 200]
        got = run_chunk(binary, chunk, timeout=120)
        if got is None:
            got = [run_chunk(binary, [c], timeout=10) for c in chunk]
            got = [g[0] if g else {"crash": "timeout or abort"} for g in got]
        answers.extend(got)
    return answers


def run_chunk(binary: Path, chunk: list, timeout: int):
    try:
        proc = run([str(binary)], binary.parent, jsonl(chunk), timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    rows = [json.loads(line[len(MARK):]) for line in proc.stdout.split("\n") if line.startswith(MARK)]
    return rows if len(rows) == len(chunk) else None


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--ws", required=True, type=Path)
    p.add_argument("--problem", required=True, type=Path)
    p.add_argument("--chief", required=True, type=Path, help="plugin root holding bin/chief and drivers/")
    p.add_argument("--seed", type=int, default=9001)
    p.add_argument("--n", type=int, default=1500)
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()

    chief = load_chief(a.chief)
    problem = json.loads((a.problem / "problem.json").read_text())
    calls = [json.loads(line) for line in run([sys.executable, str(a.problem / "oracle" / "gen.py"), str(a.seed), str(a.n)],
                                               a.problem).stdout.splitlines() if line.strip()]
    want = expected(a.chief, a.problem, problem, calls, a.problem / "oracle" / f".expected-{a.seed}-{a.n}.jsonl")
    binary, build_error = build_oracle(a.ws, a.problem, problem)
    result = {"problem": a.problem.name, "seed": a.seed, "total": len(calls), "compiled": binary is not None}
    if binary is None:
        result.update(build_error=build_error, scored=0, passed=0, pass_rate=0.0)
        a.out.write_text(json.dumps(result, indent=2))
        print(json.dumps({k: result[k] for k in ("problem", "compiled")}))
        return 0
    got = call_oracle(binary, calls)
    cmp = {"errors": "any", "strict_numbers": problem.get("strict_numbers", False)}
    by_fn, examples, unrep, passed, crashes = {}, [], 0, 0, 0
    for c, w, g in zip(calls, want, got):
        if has_lone_surrogate(w):
            unrep += 1
            continue
        fn = c.get("fn") or c.get("new")
        ok = chief.same_answer(c, w, g, cmp)
        crashes += "panic" in g or "crash" in g
        tally = by_fn.setdefault(fn, [0, 0])
        tally[0] += ok
        tally[1] += 1
        passed += ok
        if not ok and len(examples) < 10:
            examples.append({"call": c, "want": w, "got": g})
    scored = len(calls) - unrep
    result.update(scored=scored, passed=passed, pass_rate=round(passed / scored, 4) if scored else 0.0,
                  unrepresentable=unrep, crashes=crashes, by_fn=by_fn, examples=examples)
    a.out.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps({k: result[k] for k in ("problem", "compiled", "scored", "passed", "pass_rate")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
