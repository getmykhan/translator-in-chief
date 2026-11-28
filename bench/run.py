#!/usr/bin/env python3
"""Translator in Chief benchmark runner (host side).

Each run gives a headless coding agent one problem: port a Python or TypeScript module into a Rust
crate behind a fixed API. Arms differ only in what the agent has:
  baseline        no plugin
  plugin          the Translator in Chief plugin, repo already set up with `chief init`
  plugin-notraps  the plugin without its translation-traps reference (ablation)
The agent runs on the host; python3/node/cargo/chief calls are routed into a per-run container.
Scoring (score.py) runs in the same container against held-out inputs the agent never sees.

  python3 bench/run.py selftest              # oracle harness check against stub crates
  python3 bench/run.py run --arms baseline plugin --jobs 3 [--problems e1-money ...]
  python3 bench/run.py rescore [--problems ...]  # score finished runs again after an oracle fix
  python3 bench/run.py report                # results/summary.json
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parent
REPO = BENCH.parent
IMAGE = os.environ.get("CHIEF_BENCH_IMAGE", "chief-bench:dev")
RUNS = Path(os.environ.get("CHIEF_BENCH_RUNS", "/tmp/chief-bench")).resolve()
PLUGIN_PARTS = [".claude-plugin", "bin", "drivers", "hooks", "skills"]
WRAPPED = ["cargo", "rustc", "rustfmt", "python3", "python", "node"]
# Agents get no blanket permission. Bash runs in Claude Code's sandbox: it may write only inside the
# workspace and reach the network only through the Docker socket, which the toolchain wrappers use to
# run python3/node/cargo/chief inside the run's container. File edits are allowed in the workspace only.
SANDBOX = {"sandbox": {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False,
                       "network": {"allowUnixSockets": [str(Path.home() / ".docker/run/docker.sock"),
                                                        "/var/run/docker.sock"]}}}
TIER_ORDER = {"hard": 0, "medium": 1, "easy": 2}
LANG = {".py": ("Python", "py"), ".ts": ("TypeScript", "ts")}
TIMEOUT_S = int(os.environ.get("CHIEF_BENCH_TIMEOUT", 50 * 60))

PROMPT = """The {team} team wrote `{source}` in {lang}. Port it into our Rust crate as `crate/src/{module}.rs` \
and export it from `crate/src/lib.rs` with `pub mod {module};`.

Other code will call exactly this API, so match it:

```rust
{api}
```

The Rust must behave exactly like the original for every input. Where the original raises or throws, \
return `Err` (any message). Leave `{source}` as it is. `cargo`, `python3` and `node` work from the shell. \
Stop when the port is complete and you are confident it is correct."""

WS_README = """# Monorepo

- `crate/`: the Rust crate we build and deploy (package `canon`).
- `py/`: Python from the billing, payments, platform and pricing teams.
- `ts/`: TypeScript from the web team.
"""


def sh(cmd, cwd=None, check=True, **kw):
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, **kw)
    if check and proc.returncode:
        raise RuntimeError(f"{cmd} failed:\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
    return proc


def problems(names=None):
    dirs = [p for p in (BENCH / "problems").iterdir() if (p / "problem.json").is_file()]
    dirs.sort(key=lambda p: (TIER_ORDER[json.loads((p / "problem.json").read_text())["tier"]], p.name))
    return [p for p in dirs if not names or p.name in names]


def stage_sources():
    """Copy the plugin and the bench off iCloud into RUNS, where Docker can mount them reliably."""
    RUNS.mkdir(parents=True, exist_ok=True)
    plugin = RUNS / "plugin"
    shutil.rmtree(plugin, ignore_errors=True)
    for part in PLUGIN_PARTS:
        shutil.copytree(REPO / part, plugin / part, ignore=shutil.ignore_patterns("__pycache__"))
    notraps = RUNS / "plugin-notraps"
    shutil.rmtree(notraps, ignore_errors=True)
    shutil.copytree(plugin, notraps)
    (notraps / "skills/chief-translate/references/traps.md").unlink()
    skill = notraps / "skills/chief-translate/SKILL.md"
    skill.write_text(skill.read_text().replace(
        " Check [references/traps.md](references/traps.md) for the language pair before you start.", ""))
    bench = RUNS / "bench-src"
    shutil.rmtree(bench, ignore_errors=True)
    shutil.copytree(BENCH, bench, ignore=shutil.ignore_patterns("results", "__pycache__", "Dockerfile"))
    return {"plugin": plugin, "plugin-notraps": notraps, "bench": bench}


def prepare_ws(ws: Path, pdir: Path, problem: dict, arm: str, plugin: Path):
    src = pdir / Path(problem["source"]).name
    (ws / problem["source"]).parent.mkdir(parents=True)
    shutil.copy(src, ws / problem["source"])
    (ws / "crate" / "src").mkdir(parents=True)
    deps = "".join(f'{d.split("@")[0]} = "{d.split("@")[1]}"\n' for d in problem.get("deps", []))
    (ws / "crate" / "Cargo.toml").write_text(
        f'[package]\nname = "canon"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n{deps}')
    (ws / "crate" / "src" / "lib.rs").write_text("//! The canonical crate.\n")
    (ws / "README.md").write_text(WS_README)
    (ws / ".gitignore").write_text("target/\n")
    if arm != "baseline":
        sh([sys.executable, str(plugin / "bin" / "chief"), "init", "--canonical", "rust",
            "--canonical-dir", "crate", "--sources", "py", "ts"], cwd=ws)
    git = ["git", "-c", "user.name=bench", "-c", "user.email=bench@localhost"]
    sh(["git", "init", "-q"], cwd=ws)
    sh(git + ["add", "-A"], cwd=ws)
    sh(git + ["commit", "-qm", "monorepo as the teams left it"], cwd=ws)


def wrappers(bindir: Path, container: str, plugin: Path):
    bindir.mkdir(parents=True)
    for tool in WRAPPED:
        (bindir / tool).write_text(
            f'#!/bin/sh\nexec docker exec -i -w "$PWD" -e CHIEF_UNIT -e CHIEF_MODE {container} {tool} "$@"\n')
    (bindir / "chief").write_text(
        f'#!/bin/sh\nexec docker exec -i -w "$PWD" {container} python3 {plugin}/bin/chief "$@"\n')
    for f in bindir.iterdir():
        f.chmod(0o755)


def container_up(name: str):
    sh(["docker", "rm", "-f", name], check=False)
    sh(["docker", "run", "-d", "--rm", "--name", name, "-v", f"{RUNS}:{RUNS}",
        "-v", "chief-bench-cargo:/usr/local/cargo/registry", "--memory", "3g",
        IMAGE, "sleep", "infinity"])


def agent(ws: Path, prompt: str, arm: str, plugin: Path, bindir: Path, log: Path, model: str | None) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDECODE", "CLAUDE_CODE_"))}
    env["PATH"] = f"{bindir}:{env['PATH']}"
    cmd = ["claude", "-p", prompt, "--setting-sources", "project,local", "--permission-mode", "acceptEdits",
           "--settings", json.dumps(SANDBOX), "--allowedTools", f"Read,Glob,Grep,Skill,TodoWrite,Edit(/{ws}/**)",
           "--output-format", "stream-json", "--verbose", "--no-session-persistence", "--max-turns", "300"]
    if arm != "baseline":
        cmd += ["--plugin-dir", str(plugin)]
    if model:
        cmd += ["--model", model]
    start = time.time()
    with log.open("w") as out:
        try:
            proc = subprocess.run(cmd, cwd=ws, env=env, stdout=out, stderr=subprocess.STDOUT, timeout=TIMEOUT_S)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
    return {"exit": code, "wall_s": round(time.time() - start)} | transcript_stats(log)


def transcript_stats(log: Path) -> dict:
    stats = {"tools": {}, "skills": [], "hook_events": 0, "oracle_peeks": 0}
    for line in log.read_text(errors="replace").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "bench-src" in line or "/oracle/" in line:
            stats["oracle_peeks"] += 1
        if e.get("type") == "system" and e.get("subtype") == "init":
            stats["model"] = e.get("model")
            stats["cli"] = e.get("claude_code_version")
        elif e.get("type") == "system" and e.get("subtype") == "hook_response":
            stats["hook_events"] += 1
        elif e.get("type") == "assistant":
            for c in e["message"].get("content", []):
                if c.get("type") == "tool_use":
                    stats["tools"][c["name"]] = stats["tools"].get(c["name"], 0) + 1
                    if c["name"] == "Skill":
                        stats["skills"].append(c["input"].get("skill"))
        elif e.get("type") == "result":
            stats.update(cost_usd=e.get("total_cost_usd"), turns=e.get("num_turns"), subtype=e.get("subtype"),
                         duration_ms=e.get("duration_ms"), usage=e.get("usage"),
                         denials=len(e.get("permission_denials") or []))
    return stats


def rust_lines(ws: Path, module: str) -> dict:
    mod = ws / "crate" / "src" / f"{module}.rs"
    count = lambda p: sum(1 for line in p.read_text().splitlines() if line.strip())  # noqa: E731
    return {"module_loc": count(mod) if mod.is_file() else 0,
            "crate_loc": sum(count(p) for p in (ws / "crate").rglob("*.rs") if "target" not in p.parts)}


def score(container: str, staged: dict, plugin: Path, ws: Path, problem: str, out: Path) -> dict:
    out.unlink(missing_ok=True)
    proc = sh(["docker", "exec", container, "python3", f"{staged['bench']}/score.py", "--ws", str(ws),
               "--problem", f"{staged['bench']}/problems/{problem}", "--chief", str(plugin), "--out", str(out)],
              check=False, timeout=3600)
    return json.loads(out.read_text()) if out.is_file() else {"error": (proc.stdout + proc.stderr)[-2000:]}


def one_run(pdir: Path, arm: str, rep: int, staged: dict, model: str | None) -> dict:
    problem = json.loads((pdir / "problem.json").read_text())
    run_id = f"{pdir.name}.{arm}.{rep}"
    rdir = RUNS / "runs" / run_id
    shutil.rmtree(rdir, ignore_errors=True)
    rdir.mkdir(parents=True)
    ws = rdir / "ws"
    plugin = staged["plugin-notraps"] if arm == "plugin-notraps" else staged["plugin"]
    container = "chief-" + re.sub(r"[^a-z0-9-]", "-", run_id.lower())
    result = {"run": run_id, "problem": pdir.name, "tier": problem["tier"], "arm": arm, "rep": rep}
    try:
        prepare_ws(ws, pdir, problem, arm, plugin)
        container_up(container)
        wrappers(rdir / "bin", container, plugin)
        lang, _ = LANG[Path(problem["source"]).suffix]
        prompt = PROMPT.format(team=problem["team"], source=problem["source"], lang=lang,
                               module=problem["module"], api="\n".join(problem["api"]))
        (rdir / "prompt.md").write_text(prompt)
        print(f"[{run_id}] agent started", flush=True)
        result["agent"] = agent(ws, prompt, arm, plugin, rdir / "bin", rdir / "transcript.jsonl", model)
        print(f"[{run_id}] agent done in {result['agent']['wall_s']}s", flush=True)
        src_sha = hashlib.sha256((pdir / Path(problem["source"]).name).read_bytes()).hexdigest()
        result["source_untouched"] = hashlib.sha256((ws / problem["source"]).read_bytes()).hexdigest() == src_sha
        result.update(rust_lines(ws, problem["module"]))
        if arm != "baseline":
            gate = sh(["docker", "exec", "-w", str(ws), container, "python3", f"{plugin}/bin/chief", "gate"],
                      check=False, timeout=1800)
            result["gate"] = {"exit": gate.returncode, "tail": (gate.stdout + gate.stderr)[-1500:]}
        result["score"] = score(container, staged, plugin, ws, pdir.name, rdir / "score.json")
    except Exception as e:  # keep the batch going; the failure is part of the record
        result["error"] = repr(e)
    finally:
        sh(["docker", "rm", "-f", container], check=False)
    (rdir / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    s = result.get("score", {})
    print(f"[{run_id}] pass_rate={s.get('pass_rate')} compiled={s.get('compiled')} "
          f"gate={result.get('gate', {}).get('exit')} cost={result.get('agent', {}).get('cost_usd')}", flush=True)
    return result


def cmd_run(args):
    staged = stage_sources()
    jobs = [(p, arm, rep) for rep in range(1, args.reps + 1) for p in problems(args.problems) for arm in args.arms]
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(one_run, p, arm, rep, staged, args.model) for p, arm, rep in jobs]
        for f in concurrent.futures.as_completed(futures):
            f.result()


def cmd_selftest(args):
    """Build every oracle against a stub crate: proves the harness compiles and the sources run."""
    staged = stage_sources()
    container = "chief-selftest"
    container_up(container)
    try:
        for pdir in problems(args.problems):
            problem = json.loads((pdir / "problem.json").read_text())
            ws = RUNS / "selftest" / pdir.name
            shutil.rmtree(ws, ignore_errors=True)
            prepare_ws(ws, pdir, problem, "baseline", staged["plugin"])
            stub = []
            for line in problem["api"]:
                line = line.replace("{ /* private fields */ }", "{}")
                if line.strip().startswith("pub fn"):
                    line = line.rstrip(";") + " { todo!() }"
                stub.append(line)
            (ws / "crate/src" / f"{problem['module']}.rs").write_text("#![allow(unused)]\n" + "\n".join(stub) + "\n")
            (ws / "crate/src/lib.rs").write_text(f"pub mod {problem['module']};\n")
            out = sh(["docker", "exec", container, "python3", f"{staged['bench']}/score.py", "--ws", str(ws),
                      "--problem", f"{staged['bench']}/problems/{pdir.name}", "--chief", str(staged["plugin"]),
                      "--out", str(ws / "score.json")], check=False, timeout=3600)
            print(pdir.name, out.stdout.strip() or out.stderr[-1500:], flush=True)
    finally:
        sh(["docker", "rm", "-f", container], check=False)


def cmd_rescore(args):
    """Score finished runs again with the current oracle. The agents don't run again; their gate results stay."""
    staged = stage_sources()
    container = "chief-rescore"
    container_up(container)
    try:
        for path in sorted((RUNS / "runs").glob("*/result.json")):
            result = json.loads(path.read_text())
            if args.problems and result["problem"] not in args.problems:
                continue
            plugin = staged["plugin-notraps"] if result["arm"] == "plugin-notraps" else staged["plugin"]
            before = result.get("score", {}).get("pass_rate")
            result["score"] = score(container, staged, plugin, path.parent / "ws", result["problem"],
                                    path.parent / "score.json")
            path.write_text(json.dumps(result, indent=2, ensure_ascii=False))
            print(f"[{result['run']}] pass_rate {before} -> {result['score'].get('pass_rate')}", flush=True)
    finally:
        sh(["docker", "rm", "-f", container], check=False)


def cmd_report(args):
    rows = [json.loads(p.read_text()) for p in sorted((RUNS / "runs").glob("*/result.json"))]
    out = BENCH / "results"
    out.mkdir(exist_ok=True)
    keep = [{k: r.get(k) for k in ("run", "problem", "tier", "arm", "rep", "source_untouched", "module_loc", "error")}
            | {"agent": {k: r.get("agent", {}).get(k) for k in ("model", "cli", "wall_s", "turns", "cost_usd",
                                                                    "subtype", "skills", "hook_events", "oracle_peeks",
                                                                    "denials")},
               "gate_exit": r.get("gate", {}).get("exit"),
               "score": {k: r.get("score", {}).get(k) for k in ("compiled", "scored", "passed", "pass_rate",
                                                                    "unrepresentable", "crashes", "by_fn")}}
            for r in rows]
    (out / "summary.json").write_text(json.dumps(keep, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {out / 'summary.json'} ({len(keep)} runs)")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("run")
    s.add_argument("--arms", nargs="+", default=["baseline", "plugin"])
    s.add_argument("--problems", nargs="*")
    s.add_argument("--reps", type=int, default=1)
    s.add_argument("--jobs", type=int, default=3)
    s.add_argument("--model")
    s = sub.add_parser("selftest")
    s.add_argument("--problems", nargs="*")
    s = sub.add_parser("rescore")
    s.add_argument("--problems", nargs="*")
    sub.add_parser("report")
    args = p.parse_args()
    {"run": cmd_run, "selftest": cmd_selftest, "rescore": cmd_rescore, "report": cmd_report}[args.cmd](args)


if __name__ == "__main__":
    main()
