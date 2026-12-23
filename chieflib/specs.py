from __future__ import annotations

import csv
import io
import json
import math
import random
import re

from chieflib.core import ChiefError

UNICODE = ["é", "É", "ß", "İ", "ı", "ﬁ", "😀", "👍🏽", "é", "​", " ", "中", "ا", "٣", "²", "Ω", "\r\n", "\t"]
CHARSETS = {
    "ascii": [chr(c) for c in range(32, 127)],
    "alnum": list("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"),
    "lower": list("abcdefghijklmnopqrstuvwxyz"),
    "digits": list("0123456789"),
}
CHARSETS["unicode"] = CHARSETS["ascii"] + UNICODE * 3


def pick_len(r: random.Random, lo: int, hi: int) -> int:
    n = r.choice([lo, hi, lo + 1]) if r.random() < 0.2 else r.randint(lo, hi)
    return max(lo, min(hi, n))


def gen(spec, r: random.Random):
    """One random value from a chief input spec. Edges (bounds, 0, empty, odd unicode) come up often."""
    if isinstance(spec, str):
        spec = {spec: None}
    if "const" in spec:
        return spec["const"]
    if "enum" in spec:
        return r.choice(spec["enum"])
    if "oneof" in spec:
        return gen(r.choice(spec["oneof"]), r)
    if "optional" in spec:
        return None if r.random() < 0.2 else gen(spec["optional"], r)
    if "null" in spec:
        return None
    if "bool" in spec:
        return r.random() < 0.5
    if "int" in spec:
        lo, hi = spec["int"] or [-1000, 1000]
        if r.random() < 0.3:
            return r.choice([v for v in (lo, hi, 0, 1, -1, lo + 1, hi - 1) if lo <= v <= hi])
        return r.randint(lo, hi)
    if "float" in spec:
        lo, hi = (float(v) for v in (spec["float"] or [-1000.0, 1000.0]))
        if r.random() < 0.3:
            return r.choice([v for v in (lo, hi, 0.0, -0.0, 0.5, -0.5, 1.0, 0.1) if lo <= v <= hi])
        x = r.uniform(lo, hi)
        return max(lo, min(hi, round(x, r.choice([0, 1, 2])))) if r.random() < 0.4 else x
    if "str" in spec:
        o = spec["str"] or {}
        pool = CHARSETS.get(o.get("chars", "ascii")) or list(o["chars"])
        return "".join(r.choice(pool) for _ in range(pick_len(r, o.get("min", 0), o.get("max", 16))))
    if "list" in spec:
        return [gen(spec["list"], r) for _ in range(pick_len(r, spec.get("min", 0), spec.get("max", 8)))]
    if "tuple" in spec:
        return [gen(s, r) for s in spec["tuple"]]
    if "table" in spec:
        t = spec["table"]
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(t["columns"])
        for _ in range(pick_len(r, *t.get("rows", [0, 10]))):
            w.writerow(["" if v is None else repr(v) if isinstance(v, float) else v
                        for v in (gen(s, r) for s in t["columns"].values())])
        return buf.getvalue()
    if "record" in spec:
        return {k: gen(s, r) for k, s in spec["record"].items()}
    if "dict" in spec:
        keys = spec.get("keys", {"str": {"chars": "lower", "max": 6}})
        return {gen(keys, r): gen(spec["dict"], r) for _ in range(pick_len(r, spec.get("min", 0), spec.get("max", 5)))}
    raise ChiefError(f"unknown input spec: {json.dumps(spec)}")


NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])")
QUOTED = re.compile(r'"([^"\\\n]{1,40})"|\'([^\'\\\n]{1,40})\'')
EDGE_CALLS = 200  # ponytail: per-function cap on literal calls; a seeded sample of the cross product past it
RANDOM = object()  # an argument the literals say nothing about: a fresh random value
WIDTHS = {2**31, 2**32, 2**53, 2**63, 2**64}  # where a fixed-width port overflows or a double loses precision


def literals(texts) -> tuple[set, set]:
    """Numbers and short quoted strings in source text. Plain text, so every source language reads the same way."""
    nums, strs = set(), {""}
    for t in texts:
        nums |= {float(m) if "." in m else int(m) for m in NUMBER.findall(t)}
        strs |= {a or b for a, b in QUOTED.findall(t)}
    return nums, strs


def edges(spec, nums: set, strs: set) -> list:
    """The values the code's own literals suggest for one argument: each number, one below and one above, either
    sign, and each string, kept only when the spec allows them. Integers also try the width limits (WIDTHS)."""
    if isinstance(spec, str):
        spec = {spec: None}
    if "optional" in spec:
        return edges(spec["optional"], nums, strs)
    if "int" in spec:
        lo, hi = spec["int"] or [-1000, 1000]
        return sorted({v for v in (k * (int(n) + d) for n in nums | WIDTHS for d in (-1, 0, 1) for k in (1, -1))
                       if lo <= v <= hi})
    if "float" in spec:
        lo, hi = (float(v) for v in (spec["float"] or [-1000.0, 1000.0]))
        return sorted({v + 0.0 for v in (k * (n + d) for n in nums for d in (-1, -0.5, 0, 0.5, 1) for k in (1, -1))
                       if lo <= v <= hi})  # + 0.0: one zero, not 0.0 or -0.0 by set order
    if "str" in spec:
        o = spec["str"] or {}
        pool = set(CHARSETS.get(o.get("chars", "ascii")) or o["chars"])
        return sorted(x for x in strs if o.get("min", 0) <= len(x) <= o.get("max", 16) and set(x) <= pool)
    return []


def gen_calls(unit: dict, texts=(), tests=()) -> list:
    """Random calls from each api spec, plus calls at the edges the source text names (see `edges`), plus calls with
    the values the team's tests pass (`tests`, blocks from `test_blocks`; see `typed_pool`)."""
    rand = unit.get("random", {})
    seed, count = rand.get("seed", 1), rand.get("count", 200)
    nums, strs = literals(texts)
    tnums, tstrs = literals(tests)
    calls = []
    for name, fs in unit.get("api", {}).items():
        if name == "TODO" or "TODO" in json.dumps(fs):
            raise ChiefError(f"{unit['name']}: api spec for {name!r} still says TODO; describe its input domain first")
        r = random.Random(f"{seed}:{name}")
        for _ in range(fs.get("count", count)):
            if "methods" in fs:
                lo, hi = fs.get("ops", [1, 12])
                methods = sorted(fs["methods"].items())
                ops = []
                for _ in range(r.randint(lo, hi)):
                    m, mspec = r.choice(methods)
                    ops.append([m, [gen(s, r) for s in mspec]])
                if "args" in fs and "new" not in fs:  # a function entry: run the steps on what it returns
                    calls.append({"fn": name, "args": [gen(s, r) for s in fs["args"]], "ops": ops})
                else:
                    calls.append({"new": name, "args": [gen(s, r) for s in fs.get("new", [])], "ops": ops})
            else:
                calls.append({"fn": name, "args": [gen(s, r) for s in fs.get("args", [])]})
        if texts and "methods" not in fs and fs.get("count", count):  # count 0 turns off every generated call
            calls += edge_calls(name, fs.get("args", []), nums, strs, random.Random(f"{seed}:{name}:edges"))
        if tests and "methods" not in fs and fs.get("count", count):
            calls += edge_calls(name, fs.get("args", []), tnums, tstrs, random.Random(f"{seed}:{name}:tests"), typed_pool)
    return calls


def typed_pool(spec, nums: set, strs: set) -> list:
    """Values from the team's tests for one argument, by type alone: strings where the spec takes a string (a str
    spec, or an enum or oneof that holds one), numbers where it takes a number. The spec's own limits don't apply:
    the tests pass these values on purpose, and the point is the inputs the spec's author didn't list."""
    spec = {spec: None} if isinstance(spec, str) else spec
    if "optional" in spec:
        return typed_pool(spec["optional"], nums, strs)
    out: set = set()
    if "oneof" in spec:
        for s in spec["oneof"]:
            out |= set(typed_pool(s, nums, strs))
    vals = spec.get("enum", [])
    if "str" in spec or any(isinstance(v, str) for v in vals):
        out |= strs
    if "float" in spec or any(isinstance(v, float) for v in vals):
        out |= nums
    if "int" in spec or any(isinstance(v, int) and not isinstance(v, bool) for v in vals):
        out |= {n for n in nums if isinstance(n, int)}
    return sorted(out, key=lambda v: (isinstance(v, str), v))


IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def test_blocks(text: str, names) -> str:
    """The lines of a test file that sit with a mention of one of `names`. Plain text and indentation, so a test file
    in any language reads the same way. A name matches a whole identifier in any case style (isBefore, is_before),
    or, at four letters or more, part of one (TestIsBefore). A mention with lines indented under it keeps those
    (describe "isBefore" $ ...); a mention without keeps the block around it (validator: 'isBefore', args: [...])."""
    key = lambda s: s.replace("_", "").replace("-", "").lower()  # noqa: E731
    keys = {key(n) for n in names if n}
    lines = text.split("\n")
    ind = lambda s: len(s) - len(s.lstrip())  # noqa: E731
    keep: set = set()
    for i, line in enumerate(lines):
        toks = {key(t) for t in IDENT.findall(line)}
        if not any(k == t or (len(k) >= 4 and k in t) for k in keys for t in toks):
            continue
        nxt = next((j for j in range(i + 1, len(lines)) if lines[j].strip()), None)
        start = i
        if ind(line) and not (nxt is not None and ind(lines[nxt]) > ind(line)):  # nothing under it: its block
            while start > 0 and (not lines[start - 1].strip() or ind(lines[start - 1]) >= ind(line)):
                start -= 1
            start = max(start - 1, 0)
        end = start + 1
        while end < len(lines) and (not lines[end].strip() or ind(lines[end]) > ind(lines[start])):
            end += 1
        keep.update(range(start, end))
    return "\n".join(lines[k] for k in sorted(keep))


def edge_calls(name: str, specs: list, nums: set, strs: set, r: random.Random, pool=None) -> list:
    """Calls that cross each argument's literal edges with the others' (enum and bool values join in), so a
    threshold on one argument meets a valid value on the next. Past EDGE_CALLS, a seeded sample of that product.
    `pool` picks one argument's values (default `edges`; `typed_pool` for values from the team's tests)."""
    found = [(pool or edges)(spec, nums, strs) for spec in specs]
    if not any(found):
        return []
    pools = [vals or choices(spec) or [RANDOM] for spec, vals in zip(specs, found)]
    size = math.prod(len(p) for p in pools)
    out = []
    for k in range(size) if size <= EDGE_CALLS else sorted(r.sample(range(size), EDGE_CALLS)):
        args = []
        for spec, pool in zip(specs, pools):
            k, j = divmod(k, len(pool))
            args.append(gen(spec, r) if pool[j] is RANDOM else pool[j])
        out.append({"fn": name, "args": args})
    return out


def choices(spec) -> list:
    """Every value an enum or bool argument can take; [] for any other spec."""
    spec = {spec: None} if isinstance(spec, str) else spec
    return list(spec["enum"]) if "enum" in spec else [True, False] if "bool" in spec else []


def stretch(api: dict, texts) -> dict:
    """api with each top-level number range wide enough for the largest number in the source, plus one, so random
    and edge calls cross every threshold the code names."""
    nums, _ = literals(texts)
    top = max((abs(n) for n in nums), default=0) + 1

    def fit(spec):
        for k, cast in (("int", int), ("float", float)):
            if isinstance(spec, dict) and spec.get(k):
                lo, hi = spec[k]
                return {**spec, k: [min(lo, cast(-top)), max(hi, cast(top))]}
        return spec

    out = {}
    for name, fs in api.items():
        fs = {**fs, **{k: [fit(a) for a in fs[k]] for k in ("args", "new") if isinstance(fs.get(k), list)}}
        if isinstance(fs.get("methods"), dict):
            fs["methods"] = {m: [fit(a) for a in ps] for m, ps in fs["methods"].items()}
        out[name] = fs
    return out


TWISTS = 2000  # ponytail: cap on calls one change check tries; raise it if changes hide deeper than one value
TWIST_BASES = 50  # recorded calls per function that get twisted
NAMES = {"fn", "new", "name", "method", "route", "headers"}  # what a call targets, not the data it sends


def twists(calls: list, nums: set, strs: set, name_of, cap: int = TWISTS) -> list:
    """Calls one value away from recorded ones, to find an input that shows a source change no recorded input shows.
    A string gains a space before or after, a doubled or tabbed inner space, or becomes a string the change added; a
    number moves one up or down, or lands on or next to a number the change added. Each copy moves one value and
    keeps the call's function and shape. Functions take turns up to `cap`; the same calls always give the same list."""
    def moved(v) -> list:
        if isinstance(v, bool):
            return []
        if isinstance(v, str):
            return [" " + v, v + " ", *([v.replace(" ", "  "), v.replace(" ", "\t")] if " " in v else []), *strs]
        if isinstance(v, (int, float)):
            return [v - 1, v + 1, *(type(v)(n + d) for n in nums for d in (-1, 0, 1))]
        return []

    def copies(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "ops" and isinstance(v, list):  # a step keeps its method and the step it calls into
                    for i, op in enumerate(v):
                        if isinstance(op, list) and len(op) > 1:
                            yield from ({**node, k: v[:i] + [[op[0], w, *op[2:]]] + v[i + 1:]} for w in copies(op[1]))
                elif k not in NAMES:
                    yield from ({**node, k: w} for w in copies(v))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                yield from (node[:i] + [w] + node[i + 1:] for w in copies(v))
        else:
            yield from moved(node)

    r = random.Random("twists")
    groups: dict = {}
    for c in calls:
        groups.setdefault(str(name_of(c)), []).append(c)
    pools = []
    for name in sorted(groups):
        pool = [w for c in r.sample(groups[name], min(TWIST_BASES, len(groups[name]))) for w in copies(c)]
        r.shuffle(pool)
        pools.append(pool)
    seen = {json.dumps(c, sort_keys=True) for c in calls}
    out: list = []
    while len(out) < cap and any(pools):
        for pool in pools:
            while pool and len(out) < cap:
                w = pool.pop()
                key = json.dumps(w, sort_keys=True)
                if key not in seen:
                    seen.add(key)
                    out.append(w)
                    break
    return out


def dedupe(calls: list) -> list:
    seen, out = set(), []
    for c in calls:
        key = json.dumps(c, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out
