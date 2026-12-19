from __future__ import annotations

import fnmatch
import hashlib
import http.client
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

__version__ = "0.7.1"
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".chief", "node_modules", "target", "__pycache__", ".venv", "venv", "dist", "build"}

# How code_only reads a language's comments and strings. A language without one compares byte for byte.
PY_SYNTAX = {"comment": "#", "strings": ['"', "'"], "long_strings": ['"""', "'''"]}
JS_SYNTAX = {"comment": "//", "block_comment": ["/*", "*/"], "strings": ['"', "'"], "long_strings": ["`"]}

LANGUAGES = {
    "python": {"ext": [".py"], "driver": "python3 {chief}/drivers/python_driver.py {file}", "syntax": PY_SYNTAX},
    "typescript": {"ext": [".ts", ".mts"], "driver": "node {chief}/drivers/node_driver.mjs {file}", "syntax": JS_SYNTAX},
    "javascript": {"ext": [".js", ".mjs"], "driver": "node {chief}/drivers/node_driver.mjs {file}", "syntax": JS_SYNTAX},
    "rust": {
        "ext": [".rs"],
        "build": "cargo build --quiet --release",
        "test": "cargo test --quiet",
        "driver": "cargo run --quiet --release --manifest-path {cwd}/Cargo.toml --example chief_driver -- {unit}",
    },
    "go": {
        "ext": [".go"],
        "build": "go build -buildvcs=false ./...",  # the VCS stamp needs a readable .git; a CI checkout may not have one
        "test": "go test ./...",
        # build in the module, run from the original's folder: `go run` would start the program inside the module
        "driver": 'd=$(mktemp -d) && go -C {cwd} build -buildvcs=false -o "$d/chief_driver" ./cmd/chief_driver '
                  '&& "$d/chief_driver" {unit}; s=$?; rm -rf "$d"; exit $s',
    },
}


class ChiefError(Exception):
    pass


CLOCK_GONE = ("world.clock is gone: chief cannot freeze time the same way on every OS; pass the time in as an argument "
              "(chief-translate references/world.md, Determinism) and delete world.clock")


# --------------------------------------------------------------------------- repo


def find_root(start: Path) -> Path | None:
    for d in [start, *start.parents]:
        if (d / ".chief" / "config.json").is_file():
            return d
    return None


# Built-in commands that `chief init` before 0.5 copied into config.json; a config still holding one gets today's.
RETIRED = {"rust": {"driver": ("cargo run --quiet --release --example chief_driver -- {unit}",)},
           "go": {"driver": ("go run ./cmd/chief_driver {unit}",)}}


def load_config(root: Path) -> dict:
    cfg = json.loads((root / ".chief" / "config.json").read_text())
    configured = {name: {k: v for k, v in entry.items() if v not in RETIRED.get(name, {}).get(k, ())}
                  for name, entry in cfg.get("languages", {}).items()}
    merged = {name: {**LANGUAGES.get(name, {}), **configured.get(name, {})} for name in {**LANGUAGES, **configured}}
    cfg["languages"] = {name: {**lang, "name": lang.get("name", name)} for name, lang in merged.items()}
    if cfg.get("canonical") not in cfg["languages"]:
        raise ChiefError(f"canonical language {cfg.get('canonical')!r} has no entry in languages")
    return cfg


def lang_of(cfg: dict, path: str | Path) -> dict | None:
    suffix = Path(path).suffix
    return next((lang for lang in cfg["languages"].values() if suffix in lang["ext"]), None)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def world_paths(unit: dict) -> list:
    """Repo-relative fixture paths a unit's world block names; a seed dir counts as every file under it."""
    w = unit.get("world")
    if not isinstance(w, dict):
        return []
    found = []
    for k in ("sqlite", "postgres", "files"):
        seed = w.get(k, {}).get("seed") if isinstance(w.get(k), dict) else None
        if isinstance(seed, str):
            found.append(f"{seed.rstrip('/')}/**/*" if k == "files" else seed)
    if isinstance(w.get("http"), dict):
        found += [r for r in w["http"].values() if isinstance(r, str)]
    return found


def patterns(unit: dict, side: str, assets: bool = True) -> list:
    one, many = ("source", "sources") if side == "source" else ("target", "targets")
    pats = ([unit[one]] if unit.get(one) else []) + list(unit.get(many, []))
    return pats + (list(unit.get("assets", [])) + world_paths(unit) if side == "source" and assets else [])


def pattern_files(root: Path, pat: str) -> list[Path]:
    """Files one source, target or asset entry names: a path that exists is literal (so `[id].ts` stays itself),
    anything else is a glob relative to root. An absolute or empty pattern names nothing."""
    if pat and not Path(pat).is_absolute() and (root / pat).is_file():
        return [root / pat]
    try:
        return sorted(p for p in root.glob(pat) if p.is_file())
    except (NotImplementedError, ValueError):
        return []


def unit_files(root: Path, unit: dict, side: str, assets: bool = True) -> list[Path]:
    """Files a unit's source or target side covers (globs relative to root, `**` allowed)."""
    found = set()
    for pat in patterns(unit, side, assets):
        hits = pattern_files(root, pat)
        if not hits:
            raise ChiefError(f"{unit['name']}: {pat} matches no files")
        found.update(hits)
    return sorted(found)


def combined_hash(unit: dict, pairs: list) -> str:
    """One hash for a side from its (repo path, sha256) pairs; a single-file unit's is that file's own."""
    if not any(unit.get(k) for k in ("sources", "targets", "assets", "world")):
        return pairs[0][1]
    return hashlib.sha256("".join(f"{rel} {h}\n" for rel, h in pairs).encode()).hexdigest()


def side_hash(root: Path, unit: dict, side: str) -> str:
    return combined_hash(unit, [(f.relative_to(root).as_posix(), sha256(f)) for f in unit_files(root, unit, side)])


def code_only(text: str, syntax: dict) -> str | None:
    """`text` without its comments, blank lines and line-end spaces, read by a language's `syntax` entry; strings stay
    exactly as written. None when the text does not read cleanly (a one-line string open at a line end, a block comment
    never closed, brackets that do not pair), so a misreading never hides a change."""
    line, (start, end) = syntax.get("comment"), syntax.get("block_comment") or (None, None)
    longs = list(syntax.get("long_strings", []))
    quotes = sorted(longs + list(syntax.get("strings", [])), key=len, reverse=True)
    out, brackets, i, n = [], [], 0, len(text)

    def newline():  # code whitespace sits in out one character at a time; a string ends in its quote
        while out and out[-1] in (" ", "\t"):
            out.pop()
        if out and out[-1] != "\n":
            out.append("\n")

    while i < n:
        c = text[i]
        if line and text.startswith(line, i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif start and text.startswith(start, i):
            j = text.find(end, i + len(start))
            if j < 0:
                return None
            for _ in range(text.count("\n", i, j)):
                newline()
            i = j + len(end)
        elif q := next((q for q in quotes if text.startswith(q, i)), None):
            j = i + len(q)
            while not text.startswith(q, j):
                if j >= n or (text[j] == "\n" and q not in longs):
                    return None
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + len(q)])
            i = j + len(q)
        elif c == "\n":
            newline()
            i += 1
        else:
            if c in "([{":
                brackets.append(c)
            elif c in ")]}" and (not brackets or "([{".index(brackets.pop()) != ")]}".index(c)):
                return None
            step = 2 if c == "\\" else 1  # an escape in code (a line join, \/ in a regex) is never a comment
            out.append(text[i:i + step])
            i += step
    return None if brackets else "".join(out).rstrip()


def same_code(cfg: dict, rel: str, old: bytes | None, new: bytes | None) -> bool:
    """Two versions of a file hold the same code: the same bytes, or, for a language with a `syntax` entry, text that
    differs only in comments, blank lines and line-end spaces."""
    if old == new:
        return True
    syntax = (lang_of(cfg, rel) or {}).get("syntax")
    if old is None or new is None or not syntax:
        return False
    try:
        a, b = code_only(old.decode(), syntax), code_only(new.decode(), syntax)
    except UnicodeDecodeError:
        return False
    return a is not None and a == b


def recorded_version(root: Path, unit: dict, want: str) -> dict | None:
    """The unit's source side as git last held it with hash `want`: {repo path: bytes, or None when the file did not
    exist then}. None when git has no such version."""
    rels = [f.relative_to(root).as_posix() for f in unit_files(root, unit, "source")]
    git = lambda *a: subprocess.run(["git", *a], cwd=root, capture_output=True)  # noqa: E731
    try:
        commits = git("log", "--format=%H", "-n", "50", "--", *rels).stdout.decode().split()
    except OSError:
        return None
    for commit in commits:
        old = {}
        for rel in rels:
            shown = git("show", f"{commit}:./{rel}")
            old[rel] = shown.stdout if shown.returncode == 0 else None
        have = [(rel, hashlib.sha256(b).hexdigest()) for rel, b in old.items() if b is not None]
        if have and combined_hash(unit, have) == want:
            return old
    return None


def shadow_tree(root: Path, swap: dict, into: Path) -> Path:
    """`into` laid out like root with the files in `swap` ({repo path: bytes or None for absent}) replaced: code runs
    there as from root, root untouched. Files git tracks are copies, so a runtime that follows a symlink to its real
    path (Node does) still imports from `into`; everything else (node_modules, a venv, generated files) links back."""
    try:  # ponytail: copies every tracked file per check; hardlink or share one copy per run if big repos get slow
        listed = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
        tracked = {os.fsdecode(p) for p in listed.split(b"\0") if p}
    except (OSError, subprocess.CalledProcessError):
        tracked = set()
    dirs = {"/".join(parts[:k]) for parts in (rel.split("/") for rel in (*tracked, *swap)) for k in range(1, len(parts))}

    def lay(src: Path, dst: Path, prefix: str):
        dst.mkdir(exist_ok=True)
        for entry in src.iterdir():
            rel = prefix + entry.name
            if rel in swap:
                continue
            if rel in dirs and entry.is_dir() and not entry.is_symlink():
                lay(entry, dst / entry.name, rel + "/")
            elif rel in tracked and entry.is_file() and not entry.is_symlink():
                shutil.copy2(entry, dst / entry.name)
            else:
                (dst / entry.name).symlink_to(entry)
        for rel, data in swap.items():
            if data is not None and rel.startswith(prefix) and "/" not in rel[len(prefix):]:
                (dst / rel[len(prefix):]).write_bytes(data)
    lay(root, into, "")
    return into


def unit_owns(root: Path, unit: dict, side: str, rel: str) -> bool:
    try:
        return (root / rel) in unit_files(root, unit, side)
    except ChiefError:
        return False


def read_jsonl(path: Path) -> list:
    if not path.is_file():
        return []
    # split on "\n" only: str.splitlines() also breaks on U+0085 and U+2028, which JSON strings may hold raw
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError as e:
                raise ChiefError(f"{path}:{n}: not valid JSON ({e}); "
                                 "fix or delete that line, then run the command again") from None
    return rows


def write_jsonl(path: Path, rows: list) -> None:
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))


def unit_dir(root: Path, name: str) -> Path:
    return root / ".chief" / "units" / name


def load_unit(root: Path, name: str) -> dict:
    path = unit_dir(root, name) / "unit.json"
    if not path.is_file():
        raise ChiefError(f"no unit named {name!r} (expected {path.relative_to(root)})")
    unit = json.loads(path.read_text())
    unit["name"] = name
    return unit


def all_units(root: Path) -> dict:
    base = root / ".chief" / "units"
    names = sorted(p.parent.name for p in base.glob("*/unit.json")) if base.is_dir() else []
    return {n: load_unit(root, n) for n in names}


TODO_FIELDS = ("api", "world", "run", "shape", "outputs", "sessions", "requests")


def todo_markers(unit: dict) -> list[str]:
    """Dotted paths of every `TODO` key and every string value starting with `TODO` in a unit's skeleton fields."""
    found: list[str] = []

    def walk(v, path):
        if isinstance(v, dict):
            for k, x in v.items():
                if k == "TODO":
                    found.append(f"{path}.TODO")
                walk(x, f"{path}.{k}")
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, f"{path}.{i}")
        elif isinstance(v, str) and v.startswith("TODO"):
            found.append(path)

    for f in TODO_FIELDS:
        if f in unit:
            walk(unit[f], f)
    return found


def refuse_impl(unit: dict, impl) -> None:
    if impl is not None:
        raise ChiefError(f"{unit['name']}: --impl works for module units only; edit run.target (or shape.target) instead")


def load_plan(root: Path) -> dict | None:
    """The parsed .chief/plan.json, or None when there is no plan. A corrupt plan is a ChiefError, not a traceback."""
    path = root / ".chief" / "plan.json"
    if not path.is_file():
        return None
    try:
        plan = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise ChiefError(f".chief/plan.json is unreadable ({e}); fix it or delete it and run `chief plan`") from None
    if not isinstance(plan, dict) or not isinstance(plan.get("units"), list):
        raise ChiefError(".chief/plan.json is not a plan (want an object with a units list); delete it and run `chief plan`")
    return plan


def load_cases(root: Path, name: str) -> tuple[dict, list]:
    rows = read_jsonl(unit_dir(root, name) / "cases.jsonl")
    if not rows:
        return {}, []
    return rows[0].get("$chief", {}), rows[1:]


def repo_files(root: Path, dirs: list):
    for top in dirs:
        for dirpath, dirnames, filenames in os.walk(root / top):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for f in sorted(filenames):
                yield (Path(dirpath) / f).relative_to(root).as_posix()


def all_repo_files(root: Path) -> list:
    """Every file a commit could hold: git's tracked and unignored files, so a local venv or build cache stays out;
    a plain walk outside git."""
    try:
        out = subprocess.run(["git", "ls-files", "-z", "-co", "--exclude-standard"], cwd=root, capture_output=True,
                             check=True).stdout.decode(errors="replace")
    except (OSError, subprocess.CalledProcessError):
        return list(repo_files(root, ["."]))
    return sorted(f for f in set(out.split("\0")) if f and not SKIP_DIRS & set(f.split("/")[:-1]) and (root / f).is_file())


# Exemptions chief makes by its own rules; every other exemption needs a person's approval.
TEST_WHY = "tests stay native; chief capture turns them into cases"
TRAINING_WHY = "training stays native; export weights and port inference"
VENDOR_WHY = "browser and vendored code ships as it is; it never runs in the canonical language"
GLUE_WHY = "only imports and re-exports; the canonical module tree takes its place"
CHIEF_RULES = (TEST_WHY, TRAINING_WHY, VENDOR_WHY, GLUE_WHY)


def exempt_why(entry) -> str:
    """An exempt entry is a reason string (proposed) or {"why", "approved_by"} (approved by a person)."""
    return (entry.get("why") or "exempt") if isinstance(entry, dict) else str(entry)


def is_approved(entry) -> bool:
    return isinstance(entry, dict) and bool(entry.get("approved_by"))


# What a porting agent may change. The session note and a red gate both say it, so an agent reads it before it edits.
PORT_SCOPE = ("When you port, edit only translations (files a unit targets) and their own tests. Code no unit targets is "
              "written by hand by its own team: leave that code and its tests alone, even when its tests fail after your "
              "port and the gate stays red, and tell the developer which tests fail and which unit's change broke them. "
              "If your port renames or removes something that code uses, keep the old name working in your translation.")
TEST_DIRS = {"__tests__", "test", "tests"}
TEST_STEM = re.compile(r"test_.+|.+[._-](test|spec)|conftest")  # foo_test.go, foo.spec.ts, user_spec.rb, any language


def is_test(rel: str) -> bool:
    *dirs, name = rel.split("/")
    return any(d.lower() in TEST_DIRS or d.lower().endswith(".tests") for d in dirs) \
        or bool(TEST_STEM.fullmatch(Path(name).stem))


def is_vendored(rel: str) -> bool:
    """Browser assets (Flask's and Django's static/) and vendored copies: they ship as they are."""
    return bool({"static", "vendor", "third_party", "node_modules"} & set(rel.split("/")[:-1])) \
        or fnmatch.fnmatchcase(Path(rel).name, "*.min.*")


def exempt_reason(cfg: dict, rel: str) -> str | None:
    return next((exempt_why(e) for pat, e in cfg.get("exempt", {}).items() if fnmatch.fnmatch(rel, pat)), None)


def fill(template: str, owner: str = "", /, **values) -> str:
    try:
        return template.format(chief=shlex.quote(str(PLUGIN_ROOT)), **{k: shlex.quote(str(v)) for k, v in values.items()})
    except (KeyError, IndexError, ValueError) as e:
        name = e.args[0] if isinstance(e, KeyError) else str(e)
        raise ChiefError(f"{owner + ': ' if owner else ''}template {template!r}: unknown placeholder {name}; "
                         "write literal braces as {{ }}") from None


CLOUD_ENV = ("AWS_", "AZURE_", "GOOGLE_", "GCLOUD_", "CLOUDSDK_")
NO_CLOUD = {"AWS_SHARED_CREDENTIALS_FILE": os.devnull, "AWS_CONFIG_FILE": os.devnull, "AWS_EC2_METADATA_DISABLED": "true",
            "CLOUDSDK_CONFIG": os.devnull, "NO_GCE_CHECK": "True", "AZURE_CONFIG_DIR": os.devnull}


SAME_CLOCK = {"TZ": "UTC"}  # a laptop in Chicago and CI in UTC must record and check the same answers


def code_env(env: dict | None = None, keep_cloud: bool = False) -> dict:
    """The environment code under record runs in: the developer's shell minus cloud credentials, so a
    recording never reaches a live account, and one time zone for every machine. A unit's world env goes
    on top (an emulator's endpoint and keys, or a TZ the unit wants on purpose)."""
    # ponytail: pins the time zone only; pin the locale too if a recorded answer turns out to follow LANG
    if keep_cloud:  # build commands and the team's own tests
        return {**os.environ, **SAME_CLOCK, **(env or {})}
    return {**{k: v for k, v in os.environ.items() if not k.startswith(CLOUD_ENV)}, **NO_CLOUD, **SAME_CLOCK, **(env or {})}


def run_shell(cmd: str, cwd: Path, stdin: str = "", env: dict | None = None, timeout: int = 600,
              keep_cloud: bool = False) -> subprocess.CompletedProcess:
    # Own session, and files instead of pipes: a backgrounded grandchild holding stdout cannot stall us,
    # and the whole process group dies on every exit path.
    with tempfile.TemporaryFile() as fin, tempfile.TemporaryFile() as fout, tempfile.TemporaryFile() as ferr:
        fin.write(stdin.encode())
        fin.seek(0)
        proc = subprocess.Popen(cmd, shell=True, cwd=cwd, stdin=fin, stdout=fout, stderr=ferr,
                                env=code_env(env, keep_cloud), start_new_session=True)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ChiefError(f"timed out after {timeout}s: {cmd}") from None
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait()

        def text(f):
            f.seek(0)
            return f.read().decode("utf-8", "replace")

        return subprocess.CompletedProcess(cmd, proc.returncode, text(fout), text(ferr))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_group(cmd: str, cwd: Path, env: dict, out, err, keep_cloud: bool = False) -> subprocess.Popen:
    """Start a shell command in its own session so kill_group can end it and every child."""
    return subprocess.Popen(cmd, shell=True, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                            env=code_env(env, keep_cloud), start_new_session=True)


def kill_group(proc: subprocess.Popen, grace: float = 5) -> None:
    """SIGTERM the process group, SIGKILL after `grace` seconds or once the shell is gone, then reap."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        end = time.monotonic() + grace
        while time.monotonic() < end:
            proc.poll()  # reap the shell: a zombie leader keeps its group alive
            os.killpg(proc.pid, 0)  # raises once every member has exited
            time.sleep(0.05)
    except OSError:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)  # anything that outlived the grace period or the shell
    except OSError:
        pass
    proc.wait()


class ServerStartError(ChiefError):
    """The server exited or never answered; the message carries why, the ready path and the stderr tail."""


def _ready(proc: subprocess.Popen, port: int, path: str, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while proc.poll() is None and time.monotonic() < end:
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", path)
                conn.getresponse().read()
                return True
            finally:
                conn.close()
        except (OSError, http.client.HTTPException):
            time.sleep(0.1)
    return False


def start_server(cmd: str, cwd: Path, env: dict, ready: str, timeout: float, *, logs: Path, owner: str = "",
                 **values) -> tuple[subprocess.Popen, int]:
    """Start a server on a free port (`{port}` in cmd) and wait until `ready` answers. Kill it and raise on failure."""
    port = free_port()
    cmd = fill(cmd, owner, port=port, **values)
    with open(logs / "out", "wb") as fout, open(logs / "err", "wb") as ferr:
        try:
            proc = start_group(cmd, cwd, env, fout, ferr)
        except OSError as e:
            raise ChiefError(f"cannot start {cmd!r}: {e}") from None
    try:
        if _ready(proc, port, ready, timeout):
            return proc, port
        code = proc.poll()
        why = f"server exited with code {code} before answering" if code is not None else \
            f"server did not answer within {timeout}s"
    except BaseException:
        kill_group(proc)
        raise
    kill_group(proc)
    with open(logs / "err", "rb") as f:
        err = tail(f.read().decode("utf-8", "replace"))
    raise ServerStartError(f"{why} on {ready}; stderr tail:\n{err}")


def stop_server(proc: subprocess.Popen) -> None:
    kill_group(proc)


def release_tmp(path: Path) -> None:
    """Delete a case's temp dir, or keep it for inspection when CHIEF_KEEP_WORLD=1."""
    if os.environ.get("CHIEF_KEEP_WORLD") == "1":
        print(f"chief: kept world dirs in {path}", file=sys.stderr)
    else:
        shutil.rmtree(path, ignore_errors=True)


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def tail(text: str, n: int = 15) -> str:
    return "\n".join(text.strip().splitlines()[-n:])
