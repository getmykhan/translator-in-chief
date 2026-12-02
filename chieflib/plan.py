"""chief plan: scan imports across a polyglot repo and group files into leaf-first translation units."""
from __future__ import annotations

import ast
import datetime
import fnmatch
import heapq
import json
import os
import posixpath
import re
import sys
import sysconfig
from pathlib import Path

from .core import (
    GLUE_WHY,
    TEST_WHY,
    TRAINING_WHY,
    VENDOR_WHY,
    ChiefError,
    all_units,
    exempt_reason,
    lang_of,
    load_plan,
    pattern_files,
    patterns,
    repo_files,
    unit_dir,
)
from .drivers import api_from_list, list_api
from .gate import PERSON, pending

TS_EXTS = [".ts", ".mts", ".tsx", ".js", ".mjs"]
TS_IMPORT = re.compile(
    r"""(?:\bimport\s+(?:[^'"()]*?\bfrom\s*)?|\bexport\s+[^'";]*?\bfrom\s*|\brequire\s*\(\s*|\bimport\s*\(\s*)(['"])([^'"]+)\1"""
)
NODE_CORE = frozenset(
    "fs path os http https url util crypto events stream child_process buffer zlib assert net tls dns readline "
    "querystring worker_threads timers perf_hooks process module vm v8 string_decoder cluster dgram http2 "
    "async_hooks tty diagnostics_channel test".split()
)
GO_IMPORT = re.compile(r"""\bimport\s+(?:(?:\w+|\.)\s+)?"([^"]+)"|\bimport\s*\(([^)]*)\)""")


def _stdlib() -> frozenset:
    names = getattr(sys, "stdlib_module_names", None)
    if names is None:  # Python 3.9
        std = Path(sysconfig.get_paths()["stdlib"])
        dyn = Path(sysconfig.get_paths()["platstdlib"]) / "lib-dynload"
        dirs = [std] + ([dyn] if dyn.is_dir() else [])
        names = {p.name.split(".")[0] for d in dirs for p in d.iterdir()} | set(sys.builtin_module_names)
    return frozenset(names)


STDLIB = _stdlib()


def _is_file(root: Path, rel: str) -> bool:
    return (root / rel).is_file()


def _py_module(root: Path, base: str, parts: list) -> str | None:
    stem = posixpath.join(base, *parts)
    cands = [f"{stem}.py"] if parts else []
    for cand in cands + [posixpath.join(stem, "__init__.py")]:
        cand = posixpath.normpath(cand)
        if _is_file(root, cand):
            return cand
    return None


def _scan_python(root: Path, rel: str, cfg: dict, local: list, external: set) -> None:
    tree = ast.parse((root / rel).read_text(errors="replace"), filename=rel)
    here = posixpath.dirname(rel)
    roots = [here] + [s.strip("/") or "." for s in cfg.get("sources", [])]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            wanted = [(a.name.split("."), []) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            wanted = [((node.module or "").split(".") if node.module else [], [a.name for a in node.names])]
        else:
            continue
        level = getattr(node, "level", 0)
        bases = [posixpath.join(here, *[".."] * (level - 1))] if level else roots
        for parts, names in wanted:
            found = []
            for base in bases:
                found.append(_py_module(root, base, parts))
                found += [_py_module(root, base, parts + [n]) for n in names]
            found = [f for f in found if f]
            local += [(f, node.lineno) for f in found]
            if not level and not found and parts[0] not in STDLIB:
                if not any(_is_file(root, posixpath.join(b, parts[0] + ".py")) or (root / b / parts[0]).is_dir() for b in bases):
                    external.add(parts[0])


def _ts_resolve(root: Path, here: str, spec: str) -> str | None:
    base = posixpath.normpath(posixpath.join(here, spec))
    if base.startswith(".."):
        return None
    stem, ext = posixpath.splitext(base)
    cands = [base] + [base + e for e in TS_EXTS] + [posixpath.join(base, "index" + e) for e in TS_EXTS]
    if ext in (".js", ".mjs"):  # TS sources import their own output name
        cands += [stem + e for e in TS_EXTS]
    return next((c for c in cands if _is_file(root, c)), None)


def _scan_ts(root: Path, rel: str, local: list, external: set) -> None:
    text = (root / rel).read_text(errors="replace")
    for m in TS_IMPORT.finditer(text):
        spec = m.group(2)
        if spec.startswith("."):
            hit = _ts_resolve(root, posixpath.dirname(rel), spec)
            if hit:
                local.append((hit, text.count("\n", 0, m.start(2)) + 1))
        elif spec.startswith(("node:", "@/", "~/", "#")) or spec.split("/")[0] in NODE_CORE:
            continue
        elif spec.startswith("@"):
            external.add("/".join(spec.split("/")[:2]))
        else:
            external.add(spec.split("/")[0])


def _scan_go(root: Path, rel: str, local: list, external: set) -> None:
    mod_dir, module = None, None
    d = posixpath.dirname(rel)
    while True:
        gm = root / d / "go.mod"
        if gm.is_file():
            m = re.search(r"^module\s+(\S+)", gm.read_text(), re.M)
            mod_dir, module = d, m.group(1) if m else None
            break
        if not d:
            break
        d = posixpath.dirname(d)
    paths = []
    text = (root / rel).read_text(errors="replace")
    for m in GO_IMPORT.finditer(text):
        if m.group(1):
            paths.append((m.group(1), text.count("\n", 0, m.start(1)) + 1))
        else:
            for q in re.finditer(r'"([^"]+)"', m.group(2)):
                paths.append((q.group(1), text.count("\n", 0, m.start(2) + q.start(1)) + 1))
    for p, line in paths:
        if module and (p == module or p.startswith(module + "/")):
            pkg = posixpath.normpath(posixpath.join(mod_dir, p[len(module):].lstrip("/")))
            if (root / pkg).is_dir():
                local += sorted(
                    (posixpath.normpath(posixpath.join(pkg, f)), line)
                    for f in os.listdir(root / pkg)
                    if f.endswith(".go") and not f.endswith("_test.go")
                )
        elif "." in p.split("/")[0]:
            external.add("/".join(p.split("/")[:3]))


C_EXTS = (".c", ".h", ".cc", ".cpp", ".hpp", ".cxx")
C_INCLUDE = re.compile(r'^\s*#\s*include\s*"([^"]+)"', re.M)


def _scan_c(root: Path, rel: str, local: list) -> None:
    text = (root / rel).read_text(errors="replace")
    here = posixpath.dirname(rel)
    for m in C_INCLUDE.finditer(text):
        hit = posixpath.normpath(posixpath.join(here, m.group(1)))
        if not hit.startswith("..") and _is_file(root, hit):
            local.append((hit, text.count("\n", 0, m.start(1)) + 1))


def _scanned(cfg: dict, rel: str) -> bool:
    return rel.lower().endswith(C_EXTS) or (lang_of(cfg, rel) or {}).get("name") in ("python", "typescript", "javascript", "go")


TEST_FILES = ("test_*.py", "*_test.py", "conftest.py", "*_test.go", "*.test.ts", "*.spec.ts", "*.test.js", "*.spec.js")


def is_test(rel: str) -> bool:
    return bool({"__tests__", "tests", "test"} & set(rel.split("/")[:-1])) \
        or any(fnmatch.fnmatchcase(posixpath.basename(rel), p) for p in TEST_FILES)


def is_vendored(rel: str) -> bool:
    """Browser assets (Flask's and Django's static/) and vendored copies: they ship as they are."""
    return bool({"static", "vendor", "third_party", "node_modules"} & set(rel.split("/")[:-1])) \
        or fnmatch.fnmatchcase(posixpath.basename(rel), "*.min.*")


def is_glue(rel: str, text: str) -> bool:
    """A package __init__.py of only imports, a docstring and dunder assignments (__all__): nothing to port."""
    if posixpath.basename(rel) != "__init__.py":
        return False
    try:
        body = ast.parse(text).body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return all(isinstance(n, (ast.Import, ast.ImportFrom))
               or (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))
               or (isinstance(n, ast.Assign) and all(isinstance(t, ast.Name) and t.id.startswith("__") for t in n.targets))
               for n in body)


def scan_file(root: Path, rel: str, cfg: dict) -> dict:
    lang = lang_of(cfg, rel)
    name = lang["name"] if lang else (Path(rel).suffix.lstrip(".") or "unknown")
    out = {"lang": name, "local": [], "external": [], "error": None, "evidence": {}}
    is_c = rel.lower().endswith(C_EXTS)
    if not _scanned(cfg, rel):
        out["error"] = f"no import scanner for {name}"
        return out
    local, external = [], set()
    try:
        if is_c:
            _scan_c(root, rel, local)
        elif name == "python":
            _scan_python(root, rel, cfg, local, external)
        elif name == "go":
            _scan_go(root, rel, local, external)
        else:
            _scan_ts(root, rel, local, external)
    except (SyntaxError, ValueError, OSError, RecursionError, MemoryError) as e:
        out["error"] = f"could not parse imports: {e}"
        return out
    first: dict = {}
    for dep, line in sorted(local):
        if dep != rel:
            first.setdefault(dep, line)
    out["local"] = sorted(first)
    if first:
        try:
            src = (root / rel).read_text(errors="replace").split("\n")  # ast and count("\n") number lines this way
        except OSError:
            src = []
        out["evidence"] = {d: f"{rel}:{n} {src[n - 1].strip() if n <= len(src) else ''}".rstrip() for d, n in first.items()}
    out["external"] = sorted(external)
    return out


def _unit_name(rel: str, cfg: dict, is_dir: bool) -> str:
    stem = rel if is_dir else posixpath.splitext(rel)[0]
    for s in sorted((s.strip("/") for s in cfg.get("sources", [])), key=len, reverse=True):
        if s not in ("", ".") and stem.startswith(s + "/"):
            stem = stem[len(s) + 1:]
            break
    return re.sub(r"[/.]", "-", stem).strip("-") or "root"


GRAPHIFY_RELATIONS = frozenset(
    "imports imports_from includes calls inherits implements uses re_exports crate_depends_on invokes".split()
)


def graphify_links(root: Path, cfg: dict, path: Path, files: list) -> tuple:
    """(source file, target file, relation) for each trusted code link in Graphify's graph.json that joins two planned
    files, at least one of which chief has no scanner for; and how many of the graph's links it dropped."""
    try:
        data = json.loads(path.read_text())
        nodes = {n["id"]: n.get("source_file") for n in data["nodes"] if isinstance(n, dict) and "id" in n}
        links = data["links"] if "links" in data else data["edges"]
        links = [k for k in links if isinstance(k, dict)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise ChiefError(f"{path} is not a Graphify graph.json ({type(e).__name__}: {e})") from None
    known = set(files)

    def repo_file(node):
        sf = nodes.get(node)
        if not isinstance(sf, str) or not sf:
            return None
        p = Path(sf)
        sf = p.relative_to(root).as_posix() if p.is_absolute() and p.is_relative_to(root) else posixpath.normpath(sf)
        return sf if sf in known else None

    out = []
    for k in links:
        if k.get("confidence") != "EXTRACTED" or k.get("relation") not in GRAPHIFY_RELATIONS:
            continue
        try:
            a, b = repo_file(k.get("source")), repo_file(k.get("target"))
        except TypeError:  # an unhashable node id
            continue
        # Graphify fills the gap where chief has no scanner: at least one end must be unscanned
        if a and b and a != b and not (_scanned(cfg, a) and _scanned(cfg, b)):
            out.append((a, b, k["relation"]))
    return sorted(out), len(links) - len(out)


def _carry_names(root: Path, groups: list, bases: list, old_units: list) -> list:
    """Names that outlive a re-plan, one per group or None: a unit dir whose sources cover the group's files first,
    then an old plan unit with the same files. Ties go to an exact file match, then the group's own base name."""
    out: list = [None] * len(groups)
    used: set = set()

    def take(pairs):  # (rank, group index, name), best first; each group and each name at most once
        for _, i, n in sorted(pairs):
            if out[i] is None and n not in used:
                out[i] = n
                used.add(n)

    sets = [set(g) for g in groups]
    covers = {n: {f.relative_to(root).as_posix() for pat in patterns(u, "source", assets=False) for f in pattern_files(root, pat)}
              for n, u in all_units(root).items()}
    take(((fs != cov, n != bases[i]), i, n) for n, cov in covers.items() for i, fs in enumerate(sets) if fs <= cov)
    take(((u["name"] != bases[i],), i, u["name"])
         for u in old_units for i, fs in enumerate(sets) if set(u.get("files", [])) == fs)
    return out


def group_units(root: Path, cfg: dict, files: list, links: list | None = None, old_units: list | None = None) -> list:
    scans = {f: scan_file(root, f, cfg) for f in sorted(files)}
    # Go groups by package dir; a test file stays its own unit, so foo_test.go never joins its package
    key = {f: (posixpath.dirname(f) or ".") if s["lang"] == "go" and not is_test(f) else f for f, s in scans.items()}
    units: dict = {}
    for f, k in key.items():
        units.setdefault(k, []).append(f)
    base = {k: _unit_name(k, cfg, units[k] != [k]) for k in units}
    # how[(unit key, dep key)] = (via, evidence); an import beats a Graphify link for the same pair
    how: dict = {}
    for f, s in scans.items():
        for d in s["local"]:
            if d in key and key[d] != key[f]:
                how.setdefault((key[f], key[d]), ("import", s["evidence"][d]))
    for a, b, rel in links or []:  # graphify_links kept only links with an unscanned end
        if a in key and b in key and key[a] != key[b]:
            how.setdefault((key[a], key[b]), ("graphify", f"graphify {rel}"))
    edges = {k: sorted(w for (v, w) in how if v == k) for k in units}

    # Tarjan strongly connected components
    index, low, stack, on, comps = {}, {}, [], set(), []

    def visit(v):
        index[v] = low[v] = len(index)
        stack.append(v)
        on.add(v)
        for w in edges[v]:
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            comps.append(sorted(comp, key=lambda k: (base[k], k)))

    sys.setrecursionlimit(max(sys.getrecursionlimit(), 10 * len(units) + 1000))
    for k in sorted(units):
        if k not in index:
            visit(k)

    # Names: carried over from unit dirs and the old plan first, so a migrated unit keeps its name;
    # every other group then gets a generated name that never collides with a carried one
    comp_files = [sorted(f for k in c for f in units[k]) for c in comps]
    cname = _carry_names(root, comp_files, [base[c[0]] for c in comps], old_units or [])
    taken, gen = {n for n in cname if n}, {}
    for k in sorted(k for c, n in zip(comps, cname) if n is None for k in c):
        n, i = base[k], 2
        while n in taken:
            n, i = f"{base[k]}-{i}", i + 1
        taken.add(n)
        gen[k] = n
    cname = [n or min(gen[k] for k in c) for c, n in zip(comps, cname)]
    comp_of = {k: i for i, c in enumerate(comps) for k in c}
    cdeps = [sorted({comp_of[w] for v in c for w in edges[v]} - {i}) for i, c in enumerate(comps)]

    def edge(i, d):  # the first unit (by name) of component i that reaches into component d
        k, w = next((k, w) for k in comps[i] for w in edges[k] if w in comps[d])
        return how[(k, w)]

    users = {i: [] for i in range(len(comps))}
    for i, ds in enumerate(cdeps):
        for d in ds:
            users[d].append(i)
    waiting = [len(ds) for ds in cdeps]
    ready = [(cname[i], i) for i in range(len(comps)) if not waiting[i]]
    heapq.heapify(ready)
    out = []
    while ready:
        _, i = heapq.heappop(ready)
        c = comps[i]
        fs = comp_files[i]
        whys = []
        if len(c) > 1:
            whys.append("import cycle: " + ", ".join(base[k] for k in c))
        whys += [scans[f]["error"] for f in fs if scans[f]["error"]]
        out.append({
            "name": cname[i],
            "files": fs,
            "deps": sorted(cname[d] for d in cdeps[i]),
            "edges": sorted(
                ({"to": cname[d], "via": edge(i, d)[0], "evidence": edge(i, d)[1]} for d in cdeps[i]), key=lambda e: e["to"]
            ),
            "lang": scans[fs[0]]["lang"],
            "external": sorted({e for f in fs for e in scans[f]["external"]}),
            "why": "; ".join(whys) or None,
        })
        for u in users[i]:
            waiting[u] -= 1
            if not waiting[u]:
                heapq.heappush(ready, (cname[u], u))
    return out


# --------------------------------------------------------------------------- kinds, boundaries, packages

PACKAGES = json.loads((Path(__file__).parent / "packages.json").read_text())
SERVICES = {"fastapi", "flask", "starlette", "django", "express", "fastify", "koa"}
WORKFLOWS = {"airflow", "prefect", "dagster"}
CLI_LIBS = {"argparse", "click", "typer"}
TRAINERS = {"torch", "tensorflow", "sklearn"}
TRAIN_CALLS = (".backward(", "optimizer.step(", ".fit(")
POSTGRES = {"sqlalchemy", "psycopg", "psycopg2", "asyncpg", "pg", "@prisma/client"}
HTTP = {"requests", "httpx", "aiohttp", "urllib.request", "axios"}
# SDKs that reach a live account or a shared server; a match also covers the names below it (google.cloud.storage)
CLOUD = ("boto3", "botocore", "aioboto3", "google.cloud", "azure", "redis", "pymongo", "kafka", "confluent_kafka",
         "pika", "elasticsearch", "aws-sdk", "@aws-sdk", "@google-cloud", "@azure", "ioredis", "mongodb", "kafkajs",
         "amqplib", "@elastic/elasticsearch", "github.com/aws/aws-sdk-go", "cloud.google.com/go",
         "github.com/Azure/azure-sdk-for-go", "github.com/redis/go-redis", "go.mongodb.org/mongo-driver")
# A clock read is an input like randomness: the time goes in as an argument. A frozen-clock world can't reach every
# target (libfaketime misses Go and static binaries, and macOS strips it), while an argument works in any language.
CLOCK = ("datetime.now(", "datetime.utcnow(", "datetime.today(", "date.today(", "time.time(", "time.time_ns(",
         "Date.now(", "new Date()", "time.Now(")
RANDOM = (("Math.random(", "Math.random"), ("crypto.randomUUID(", "crypto.randomUUID"))
OPEN_WRITE = re.compile(r"""\bopen\([^)]*["'][rbt+]*[wax][rbt+]*["']""")
ECOSYSTEM = {"python": "python", "typescript": "npm", "javascript": "npm", "go": "go"}
KIND_RANK = ["exempt", "service", "workflow", "command", "module"]


def _imported(rel: str, text: str) -> set:
    """Every module name a file imports, plus the dotted prefixes of each (urllib.request -> urllib too)."""
    names = set()
    ext = Path(rel).suffix
    if ext == ".py":
        try:
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Import):
                    names.update(a.name for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    names.add(node.module)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            pass
        return names | {n.split(".")[0] for n in names}
    if ext == ".go":
        for m in GO_IMPORT.finditer(text):
            names.update([m.group(1)] if m.group(1) else re.findall(r'"([^"]+)"', m.group(2)))
        return names
    for m in TS_IMPORT.finditer(text):
        spec = m.group(2)
        if not spec.startswith("."):
            names.add(spec)
            names.add("/".join(spec.split("/")[:2]) if spec.startswith("@") else spec.split("/")[0])
    return names


def _file_kind(rel: str, text: str, names: set) -> str:
    if names & TRAINERS and any(c in text for c in TRAIN_CALLS):
        return "exempt"
    if names & SERVICES:
        return "service"
    if names & WORKFLOWS:
        return "workflow"
    if "pyspark" in names or (names & CLI_LIBS and re.search(r"""if\s+__name__\s*==\s*["']__main__["']""", text)):
        return "command"
    return "module"


def detect(root: Path, cfg: dict, unit: dict) -> dict:
    kinds, world, warnings, packages, cloud = set(), {}, set(), [], set()
    unreadable, glue = [], []
    for rel in unit["files"]:
        try:
            text = (root / rel).read_text(errors="replace")
        except OSError as e:  # broken symlink, permissions: like a parse failure, the plan still writes
            unreadable.append(f"could not read {rel}: {e.strerror or e}")
            continue
        names = _imported(rel, text)
        glue.append(is_glue(rel, text))
        kinds.add(_file_kind(rel, text, names))
        if "sqlite3" in names:
            world["sqlite"] = {"env": "TODO", "seed": "TODO"}
        if names & POSTGRES:
            world["postgres"] = {"env": "TODO", "seed": "TODO"}
        if names & HTTP or (Path(rel).suffix in (".ts", ".mts", ".tsx", ".js", ".mjs") and "fetch(" in text):
            world["http"] = {"TODO_URL_ENV": "TODO"}
        sdks = {c for c in CLOUD for n in names if n == c or n.startswith((c + ".", c + "/", c + "-"))}
        if sdks:
            cloud |= sdks
            world.setdefault("env", {})["TODO_CLOUD_ENDPOINT"] = "TODO"
        if any(c in text for c in CLOCK):
            warnings.add("clock")
        if OPEN_WRITE.search(text):
            world["files"] = {"env": "TODO", "seed": "TODO"}
        warnings.update(w for w in ("random", "uuid") if w in names)
        warnings.update(label for call, label in RANDOM if call in text)
    tests = all(is_test(f) for f in unit["files"])
    vendored = all(is_vendored(f) for f in unit["files"])
    glued = len(glue) == len(unit["files"]) and all(glue)
    own = TEST_WHY if tests else VENDOR_WHY if vendored else GLUE_WHY if glued else None  # chief's rules, no sign-off
    kind = "exempt" if own else next((k for k in KIND_RANK if k in kinds), "module")
    globs = [exempt_reason(cfg, f) for f in unit["files"]]
    why = own or (TRAINING_WHY if kind == "exempt" else (globs[0] if globs and all(globs) else None))
    status = "exempt" if why else "needs-world" if world else "ready"
    why = "; ".join([w for w in [why] + unreadable if w]) or None
    eco = ECOSYSTEM.get(unit.get("lang"), "python")
    table = PACKAGES.get(cfg["canonical"], {})
    for pkg in unit.get("external", []):
        src = f"{eco}:{pkg}"
        # the Go scanner keeps three path segments, so a module like .../chi/v5 matches by prefix
        dest = table.get(src) or next((v for k, v in table.items() if eco == "go" and k.startswith(src + "/")), None)
        packages.append({"source": src, "dest": dest})
    return {
        "kind": kind, "status": status, "why": why, "world": world,
        "packages": packages,
        "warnings": sorted(f"nondeterministic: {w}; pass it in as an argument" for w in warnings) + [
            f"cloud: {', '.join(sorted(cloud))} reaches a live account; record against a local emulator through "
            "world.env (AWS_ENDPOINT_URL, STORAGE_EMULATOR_HOST, a connection string) or pass the client in. "
            "chief hides your cloud credentials from recorded code"] * bool(cloud),
    }


def _snake(name: str) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "_", name).strip("_").lower()


def propose_target(cfg: dict, unit: dict) -> str:
    lang = cfg["languages"][cfg["canonical"]]
    base = lang.get("cwd", ".")
    snake = _snake(unit["name"])
    module = unit.get("kind", "module") == "module"
    if cfg["canonical"] == "rust":
        rel = f"src/{snake}.rs" if module else f"src/bin/{snake}.rs"
    elif cfg["canonical"] == "go":
        rel = f"{snake}/{snake}.go" if module else f"cmd/{snake}/main.go"
    else:
        rel = snake + lang["ext"][0]
    return posixpath.normpath(posixpath.join(base, rel))


def is_done(root: Path, name: str, problems: list) -> bool:
    """Migrated: the unit exists (unit.json, not a stray dir) and pending() has nothing to say about it."""
    return (unit_dir(root, name) / "unit.json").is_file() and not any(p.startswith(name + ":") for p in problems)


def _waived(cfg: dict, u: dict) -> str | None:
    """Why a unit needs no migration: plan status exempt, or every file matches a config exempt glob."""
    if u["status"] == "exempt":
        return u.get("why") or "exempt"
    reasons = [exempt_reason(cfg, f) for f in u["files"]]
    return reasons[0] if reasons and all(reasons) else None


SETTLED = ("done", "exempt", "needs-approval")  # a dependent can go ahead: the port exists, or none is needed


def waits_on_person(root: Path, name: str, problems: list) -> list:
    """A migrated unit's problems when only a person can clear every one of them (an unapproved skip), else []."""
    mine = [p for p in problems if p.startswith(name + ":")]
    migrated = (unit_dir(root, name) / "unit.json").is_file()
    return mine if migrated and mine and all(PERSON in p for p in mine) else []


def live_status(root: Path, cfg: dict, plan: dict, problems: list | None = None) -> dict:
    """Each unit's status now: what `chief plan` wrote, corrected by the gate's view of done, exempt and waiting.
    Done is computed here, never read from plan.json: an old plan may still carry a stale `done`.
    next, why, the map and progress all read this, so they agree."""
    if problems is None:  # the same list progress() uses, so every view agrees
        problems = pending(root, cfg, check_stamps=False)
    units = {u["name"]: u for u in plan["units"]}
    out: dict = {}

    def status(n, visiting=()):
        if n in out:
            return out[n]
        u = units[n]
        if _waived(cfg, u):
            out[n] = "exempt"
        elif is_done(root, n, problems):
            out[n] = "done"
        elif waits_on_person(root, n, problems):
            out[n] = "needs-approval"
        elif u["status"] not in ("ready", "waits", "done"):
            out[n] = u["status"]
        elif n in visiting:  # a hand-edited cycle: leave the member waiting
            return "waits"
        else:
            ok = all(d not in units or status(d, visiting + (n,)) in SETTLED for d in u["deps"])
            out[n] = "ready" if ok else "waits"
        return out[n]

    for n in units:
        status(n)
    return out


def _kept_for(kept: list, files: list) -> dict | None:
    """Take the kept record for a group out of `kept`: the one with the same files, else the one sharing the most."""
    fs = set(files)
    best = max(kept, key=lambda u: (set(u.get("files", [])) == fs, len(fs & set(u.get("files", [])))), default=None)
    if best is None or not fs & set(best.get("files", [])):
        return None
    kept.remove(best)
    return best


def build_plan(root: Path, cfg: dict, old: dict | None, graphify: str | None = None) -> dict:
    """The plan as plan-time facts. Status is ready, waits, needs-world, exempt or blocked, never done:
    done depends on the unit dirs at the moment you ask, so live_status computes it."""
    canonical = cfg["canonical"]
    files = [f for f in repo_files(root, cfg.get("sources", [])) if (lang_of(cfg, f) or {}).get("name") not in (None, canonical)]
    if graphify and not (root / graphify).resolve().is_relative_to(root.resolve()):
        raise ChiefError(f"graphify path must be inside the repo: {graphify}")
    links, dropped = graphify_links(root, cfg, root / graphify, files) if graphify else (None, 0)
    old_units = (old or {}).get("units", [])
    kept = [u for u in old_units if u.get("keep")]
    units, status = [], {}
    for g in group_units(root, cfg, files, links, old_units):
        k = _kept_for(kept, g["files"])
        if k:  # kept as written, except the facts the scan owns: name, files (a new file joins), deps and edges
            u = {**k, "name": g["name"], "files": g["files"], "deps": g["deps"], "edges": g["edges"]}
            if u["status"] != "exempt" and (why := _waived(cfg, u)):
                u.update(status="exempt", why=why)
            derived = u["status"] == "done"  # an old plan's done is stale; settle it as ready or waits
            if derived:
                u["status"] = "ready"
        else:
            d = detect(root, cfg, g)
            why = "; ".join(w for w in (g["why"], d["why"]) if w) or None
            u = {"name": g["name"], "kind": d["kind"], "files": g["files"], "deps": g["deps"], "edges": g["edges"],
                 "status": d["status"],
                 "why": why, "world": d["world"], "packages": d["packages"], "warnings": d["warnings"]}
            u["target"] = propose_target(cfg, u)
            derived = True
        if derived and u["status"] == "ready" and any(status.get(d) not in ("ready", "exempt") for d in u["deps"]):
            u["status"] = "waits"
        status[u["name"]] = u["status"]
        units.append(u)
    plan = {
        "version": 1, "canonical": canonical, "sources": cfg.get("sources", []),
        "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "units": units,
        **({"graphify": graphify, "graphify_links": {"kept": len(links), "dropped": dropped}} if graphify else {}),
    }
    if old and {**plan, "generated": old.get("generated")} == old:  # nothing changed: keep the file byte for byte
        plan["generated"] = old["generated"]
    return plan


def summary(plan: dict, wrote: bool = True, live: dict | None = None) -> str:
    """Counts by `live` status when given (done is never in plan.json), else by the plan's own."""
    units = plan["units"]
    counts: dict = {}
    for u in units:
        s = (live or {}).get(u["name"], u["status"])
        counts[s] = counts.get(s, 0) + 1
    seen: dict = {}
    for u in units:
        for p in u["packages"]:
            seen[p["source"]] = p["dest"] is not None
    unmapped = sorted(s for s, ok in seen.items() if not ok)
    cycles = sum(1 for u in units if (u.get("why") or "").startswith("import cycle"))
    lines = [
        f"read {sum(len(u['files']) for u in units)} files under {', '.join(plan.get('sources', [])) or '(no dirs)'}",
        f"{cycles} import cycles merged",
        f"{len(units)} units, ordered leaves first",
        *(f"  {s}: {n}" for s, n in sorted(counts.items())),
        f"packages: {len(seen) - len(unmapped)} mapped, {len(unmapped)} unmapped"
        + (f" ({', '.join(unmapped[:5])})" if unmapped else ""),
    ]
    if plan.get("graphify"):
        g = plan.get("graphify_links", {})
        lines.append(f"graphify: {g.get('kept', 0)} links kept, {g.get('dropped', 0)} dropped")
    lines.append("wrote .chief/plan.json" if wrote else "dry run: nothing written")
    return "\n".join(lines)


# --------------------------------------------------------------------------- apply, next, block, progress


def _listed(root: Path, cfg: dict, source: Path, name: str) -> dict | None:
    """list_api, with a failed build counting as an unlisted file so --apply still writes every unit."""
    try:
        return list_api(root, cfg, source, unit=name)
    except ChiefError:
        return None


def apply_plan(root: Path, cfg: dict, plan: dict) -> list:
    """Write .chief/units/<name>/unit.json for every non-exempt plan unit that has none. Returns the names created."""
    created = []
    for u in plan["units"]:
        path = unit_dir(root, u["name"]) / "unit.json"
        if u["status"] == "exempt" or path.is_file():
            continue
        if u.get("kind", "module") == "module":
            listed = [_listed(root, cfg, root / f, u["name"]) for f in u["files"]]
            api, where = {}, {}
            for f, one in zip(u["files"], listed):
                for name, spec in (api_from_list(one) if one else {}).items():
                    if name in where:  # one name, two files: replay could reach only one of them
                        raise ChiefError(f"{u['name']}: {name} is public in both {where[name]} and {f}; rename one, or write "
                                         f".chief/units/{u['name']}/unit.json by hand (--apply skips a unit that has one)")
                    where[name] = f
                    # a multi-file unit names each entry's file, so record and coverage reach every file
                    api[name] = {**spec, "file": f} if len(u["files"]) > 1 else spec
            failed = [f for f, one in zip(u["files"], listed) if not one]
            if failed:  # a partial api must not let `chief record` pass over an unlisted file
                api["TODO"] = "describe the public API" + (f" of {', '.join(failed)}" if len(failed) < len(listed) else "")
        else:
            api = {"TODO": "see references/kinds.md"}
        unit = {"kind": u.get("kind", "module"), "sources": u["files"], "target": u["target"], "api": api,
                "world": u.get("world", {}), "notes": ["from chief plan"]}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(unit, indent=2, ensure_ascii=False) + "\n")
        created.append(u["name"])
    return created


def next_unit(root: Path, cfg: dict, plan: dict) -> dict | None:
    """The first unit an agent can work on: open, every dependency settled. Blocked units and units waiting on a
    person are skipped. Stamped on purpose: an unverified port stays next."""
    live = live_status(root, cfg, plan, pending(root, cfg))
    return next((u for u in plan["units"] if live[u["name"]] in ("ready", "needs-world")
                 and all(live.get(d) in SETTLED for d in u["deps"])), None)


def block_unit(root: Path, name: str, why: str | None) -> None:
    """Park a unit with a reason, or with why=None unblock it: drop the block, its why and keep; status ready."""
    plan = load_plan(root)
    if plan is None:
        raise ChiefError("no .chief/plan.json; run `chief plan` first")
    u = next((u for u in plan["units"] if u["name"] == name), None)
    if u is None:
        raise ChiefError(f"no unit named {name!r} in .chief/plan.json")
    if why is not None:
        u.update(status="blocked", why=why, keep=True)
    elif u["status"] != "blocked":
        raise ChiefError(f"{name} is not blocked (status {u['status']})")
    else:
        u.update(status="ready", why=None)  # the next `chief plan` settles ready or waits
        u.pop("keep", None)
    (root / ".chief" / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n")


def progress(root: Path, cfg: dict, plan: dict, problems: list | None = None) -> str:
    if problems is None:  # CI has no stamps: count what the gate counts
        problems = pending(root, cfg, check_stamps=False)
    units = [u for u in plan["units"] if not _waived(cfg, u)]
    exempt = len(plan["units"]) - len(units)
    return (f"progress: {sum(is_done(root, u['name'], problems) for u in units)}/{len(units)} units migrated"
            + (f", {exempt} exempt" if exempt else ""))
