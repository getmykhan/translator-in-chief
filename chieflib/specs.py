from __future__ import annotations

import csv
import io
import json
import random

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


def gen_calls(unit: dict) -> list:
    rand = unit.get("random", {})
    seed, count = rand.get("seed", 1), rand.get("count", 200)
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
                calls.append({"new": name, "args": [gen(s, r) for s in fs.get("new", [])], "ops": ops})
            else:
                calls.append({"fn": name, "args": [gen(s, r) for s in fs.get("args", [])]})
    return calls


def dedupe(calls: list) -> list:
    seen, out = set(), []
    for c in calls:
        key = json.dumps(c, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out
