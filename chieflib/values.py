from __future__ import annotations

import base64
import copy
import csv
import io
import json
import math
import re
import struct
from datetime import datetime, timezone
from pathlib import Path

from chieflib.core import ChiefError

CODES = {"f16": "e", "f32": "f", "f64": "d", "i8": "b", "i16": "h", "i32": "i", "i64": "q",
         "u8": "B", "u16": "H", "u32": "I", "u64": "Q", "bool": "?"}


_ISO = re.compile(r"^(.+T\d\d:\d\d:\d\d)(?:[.,](\d+))?(Z|z|[+-]\d\d(?::?\d\d)?)?$")


def _parse(s):
    """fromisoformat for 3.9: any fraction length, Z, and +HHMM offsets."""
    m = _ISO.match(s)
    if m:
        head, frac, tz = m.groups()
        tz = "+00:00" if tz in ("Z", "z") else tz or ""
        if tz:
            tz = tz[:3] + ":" + (tz[-2:] if len(tz.replace(":", "")) > 3 else "00")
        s = head + ("." + frac[:6].ljust(6, "0") if frac else "") + tz
    return datetime.fromisoformat(s)


def _time(s: str) -> str:
    t = _parse(s)
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _tensor(t: dict) -> dict:
    dtype, shape = t["dtype"], t["shape"]
    raw = base64.b64decode(t["data"])
    n = len(raw) // struct.calcsize("<" + CODES[dtype])
    if not isinstance(shape, list) or not all(isinstance(d, int) and d >= 0 for d in shape) or math.prod(shape) != n:
        raise ValueError("shape does not match the data")
    vals = list(struct.unpack(f"<{n}{CODES[dtype]}", raw))
    return {"kind": "b" if dtype == "bool" else dtype[0], "shape": shape, "values": vals}


def _key(v) -> str:
    return json.dumps(v, sort_keys=True)


def _tag(k: str, x, cmp: dict):
    """One decoded v2 tag. Raises ValueError, TypeError, KeyError or struct.error when the tag is malformed."""
    if k == "$int":
        return int(x)
    if k == "$float":
        return float(x)
    if k == "$time":
        return {"$time": _time(x)}
    if k == "$map":
        if not isinstance(x, list) or not all(isinstance(p, list) and len(p) == 2 for p in x):
            raise ValueError("$map wants a list of [key, value] pairs")
        return {"$map": sorted(([norm(a, cmp), norm(b, cmp)] for a, b in x), key=_key)}
    if k == "$table":
        if not isinstance(x["columns"], list) or not isinstance(x["rows"], list):
            raise ValueError("$table wants columns and rows lists")
        rows = norm(x["rows"], cmp)
        rows = rows if cmp.get("ordered_tables") else sorted(rows, key=_key)
        return {"$table": {"columns": x["columns"], "rows": rows}}
    return {"$tensor": _tensor(x)}


def norm(v, cmp: dict | None = None):
    cmp = cmp or {}
    if isinstance(v, list):
        return [norm(x, cmp) for x in v]
    if isinstance(v, dict):
        if len(v) == 1:
            ((k, x),) = v.items()
            if k in ("$int", "$float", "$time", "$map", "$table", "$tensor"):
                try:
                    return _tag(k, x, cmp)
                except (ValueError, TypeError, KeyError, IndexError, struct.error, OverflowError):
                    pass  # a value that only looks like a tag (a Mongo `$map` stage, a bad `$time`): compare it as a dict
        return {k: norm(x, cmp) for k, x in v.items()}
    return v


_SEG = re.compile(r"^([^\[\]]*)(?:\[(\*|\d+)\])?$")


def _strip(node, segs) -> None:
    key, idx = segs[0]
    rest = segs[1:]
    if key == "*" and idx is None:  # every key of a dict; a no-op on anything else
        if isinstance(node, dict):
            for k in list(node):
                if rest:
                    _strip(node[k], rest)
                else:
                    del node[k]
        return
    if key:
        if not isinstance(node, dict) or key not in node:
            return
        if not rest and idx is None:
            del node[key]
            return
        node = node[key]
    if idx is None:
        return _strip(node, rest)
    if not isinstance(node, list):
        return
    hit = range(len(node)) if idx == "*" else [int(idx)] if int(idx) < len(node) else []
    if rest:
        for i in hit:
            _strip(node[i], rest)
    else:
        for i in sorted(hit, reverse=True):
            del node[i]


def strip_paths(answer: dict, paths: list) -> dict:
    """Drop each path from a deep copy. Path: optional `$.`, then `.`-separated `name`, `*`, `name[*]`, `name[N]`."""
    out = copy.deepcopy(answer)
    for p in paths:
        segs = [_SEG.match(s) for s in (p[2:] if p.startswith("$.") else p).split(".")] if isinstance(p, str) else [None]
        if not all(segs):
            raise ChiefError(f"compare.ignore: {p!r} is not a path like ok.body.created_at or ok[*].id")
        _strip(out, [m.groups() for m in segs])
    return out


def same(a, b, rel: float = 0.0, abs_: float = 0.0, strict: bool = False) -> bool:
    """Deep equality across languages. Ints and floats with equal values match unless `strict`."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if strict and type(a) is not type(b):
            return False
        if isinstance(a, float) and math.isnan(a) or isinstance(b, float) and math.isnan(b):
            return isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b)
        return a == b or bool((rel or abs_) and math.isclose(a, b, rel_tol=rel, abs_tol=abs_))
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y, rel, abs_, strict) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k], rel, abs_, strict) for k in a)
    return type(a) is type(b) and a == b


def same_answer(call: dict, want: dict, got: dict, cmp: dict) -> bool:
    if cmp.get("ignore"):
        want, got = strip_paths(want, cmp["ignore"]), strip_paths(got, cmp["ignore"])
    if ("world" in want or "world" in got) and not same(
            norm(want.get("world"), cmp), norm(got.get("world"), cmp),
            cmp.get("rel_tol", 0.0), cmp.get("abs_tol", 0.0), cmp.get("strict_numbers", False)):
        return False
    if "err" in want or "err" in got:
        return "err" in want and "err" in got and (cmp.get("errors", "kind") == "any" or want["err"] == got["err"])
    if "ok" not in got:
        return False
    if scenario(call):  # compare step by step so error rules apply per step
        w, g = want.get("ok"), got.get("ok")
        if not isinstance(w, list) or not isinstance(g, list) or len(w) != len(g):
            return False
        return all(same_answer({}, x, y, cmp) for x, y in zip(w, g))
    w, g = norm(want["ok"], cmp), norm(got["ok"], cmp)
    if cmp.get("lone_surrogates") == "replace":  # a declared difference: the target can't hold them
        w, g = lossy(w), lossy(g)
    return same(w, g, cmp.get("rel_tol", 0.0), cmp.get("abs_tol", 0.0), cmp.get("strict_numbers", False))


def lossy(v):
    """Each lone UTF-16 surrogate becomes U+FFFD, as Rust's String::from_utf16_lossy does."""
    if isinstance(v, str):
        return v.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    if isinstance(v, list):
        return [lossy(x) for x in v]
    if isinstance(v, dict):
        return {k: lossy(x) for k, x in v.items()}
    return v


def _walk(a, b, path: str, tol: tuple):
    if same(a, b, *tol):
        return None
    if isinstance(a, dict) and isinstance(b, dict) and "$table" not in a and "$table" not in b:
        for k in [*a, *(k for k in b if k not in a)]:
            if k not in a or k not in b:
                return f"{path}.{k}"
            hit = _walk(a[k], b[k], f"{path}.{k}", tol)
            if hit:
                return hit
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            hit = _walk(x, y, f"{path}[{i}]", tol)
            if hit:
                return hit
    return path  # a scalar, a table (compared as a bag), a length or a type that differs


def diff_path(call: dict, want: dict, got: dict, cmp: dict) -> str | None:
    """The first dotted path where two answers differ, branch for branch as same_answer decides; None when they match."""
    if cmp.get("ignore"):
        want, got = strip_paths(want, cmp["ignore"]), strip_paths(got, cmp["ignore"])
    tol = (cmp.get("rel_tol", 0.0), cmp.get("abs_tol", 0.0), cmp.get("strict_numbers", False))
    if "world" in want or "world" in got:
        hit = _walk(norm(want.get("world"), cmp), norm(got.get("world"), cmp), "world", tol)
        if hit:
            return hit
    if "err" in want or "err" in got:
        both = "err" in want and "err" in got
        return None if both and (cmp.get("errors", "kind") == "any" or want["err"] == got["err"]) else "err"
    if "ok" not in got:
        return "ok"
    if scenario(call):
        w, g = want.get("ok"), got.get("ok")
        if not isinstance(w, list) or not isinstance(g, list) or len(w) != len(g):
            return "ok"
        for n, (x, y) in enumerate(zip(w, g)):
            sub = diff_path({}, x, y, cmp)
            if sub:
                return f"ok[{n}].{sub}"
        return None
    w, g = norm(want["ok"], cmp), norm(got["ok"], cmp)
    if cmp.get("lone_surrogates") == "replace":
        w, g = lossy(w), lossy(g)
    return _walk(w, g, "ok", tol)


def short(v, n: int = 160) -> str:
    s = json.dumps(v, ensure_ascii=False)
    s = "".join(ch if ch.isprintable() else f"\\u{ord(ch):04x}" for ch in s)  # show U+FEFF, U+00A0, U+200B
    return s if len(s) <= n else s[: n - 3] + "..."


def scenario(call: dict) -> bool:
    """A call that makes an object and runs steps on it: a class (`new`) or what a function returns (`fn` with `ops`)."""
    return "new" in call or "ops" in call


def describe(call: dict) -> str:
    if scenario(call):
        ops = ", ".join(f"{op[0]}{short(op[1], 40)}" + (f" on step {op[2]}" if len(op) > 2 else "")
                        for op in call.get("ops", [])[:6])
        return f"{call.get('new') or call.get('fn')}{short(call.get('args', []), 60)} then {ops}"
    return f"{call['fn']}{short(call.get('args', []))}"


def diff(cases: list, results: list, cmp: dict) -> list:
    return [(c, r) for c, r in zip(cases, results) if not same_answer(c["call"], c["expect"], r, cmp)]


def _name_of(call: dict) -> str:
    return call.get("fn") or call.get("new") or "call"


def report_mismatches(bad: list, total: int, label: str, limit: int = 8, describe=describe, name_of=_name_of,
                      cmp: dict | None = None) -> str:
    by_fn: dict = {}
    for c, _ in bad:
        n = str(name_of(c["call"]))
        by_fn[n] = by_fn.get(n, 0) + 1
    lines = [f"{label}: {len(bad)}/{total} cases differ ({', '.join(f'{k} {v}' for k, v in sorted(by_fn.items()))})"]
    for c, got in bad[:limit]:
        where = diff_path(c["call"], c["expect"], got, cmp or {})
        lines.append(f"  {describe(c['call'])}\n    differs at: {where or '(answer)'}\n"
                     f"    want {short(c['expect'])}\n    got  {short(got)}")
    if len(bad) > limit:
        lines.append(f"  ... {len(bad) - limit} more")
    return "\n".join(lines)


_CELL_INT = re.compile(r"-?(0|[1-9]\d*)")
_CELL_FLOAT = re.compile(r"-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?")


def _cell(text: str):
    """A CSV cell as int, then float, else string; empty is null. Leading zeros and `nan` stay strings."""
    if text == "":
        return None
    if _CELL_INT.fullmatch(text):
        return int(text)
    if _CELL_FLOAT.fullmatch(text):
        return float(text)
    return text


def csv_table(text: str, header: bool = True) -> dict:
    rows = list(csv.reader(io.StringIO(text, newline="")))
    cols = rows.pop(0) if header and rows else []
    if not header and rows:
        cols = [f"c{i}" for i in range(len(rows[0]))]
    return {"$table": {"columns": cols, "rows": [[_cell(c) for c in r] for r in rows]}}


class Unreadable(ChiefError):
    """A table the program wrote but chief cannot read: the program's behavior, not a chief failure."""


def _read_part(path: Path, fmt: str, header: bool, cols: list | None = None) -> tuple[list, list]:
    if fmt == "csv":
        t = csv_table(path.read_text(encoding="utf-8", errors="replace"), header)["$table"]
        return t["columns"], t["rows"]
    if fmt == "jsonl":
        objs = [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]
        if not all(isinstance(o, dict) for o in objs):
            raise Unreadable("a line is not a JSON object")
        cols = cols or (sorted(objs[0]) if objs else [])  # sorted: a port may write keys in another order
        for o in objs:
            extra = [k for k in o if k not in cols]
            if extra:
                raise Unreadable(f"key {extra[0]!r} is not in the first object's columns {cols}")
        return cols, [[o.get(c) for c in cols] for o in objs]
    if fmt == "parquet":
        try:
            import pyarrow.parquet as pq
        except ImportError:
            raise ChiefError("parquet outputs need pyarrow installed where chief runs") from None
        try:
            t = pq.read_table(path).to_pydict()
        except Exception as e:  # pyarrow's errors are many; any of them means the file is corrupt
            raise Unreadable(f"corrupt parquet: {e}") from None
        cols = list(t)
        return cols, [list(r) for r in zip(*t.values())] if cols else []
    raise ChiefError(f"unknown table format {fmt!r}; use csv, jsonl or parquet")


def read_table(path: Path, fmt: str, header: bool) -> dict:
    """A file, or a Spark-style directory of part-* files, as one `$table`. A malformed table raises Unreadable."""
    try:
        if not path.is_dir():
            cols, rows = _read_part(path, fmt, header)
            return {"$table": {"columns": cols, "rows": rows}}
        cols, rows = [], []
        parts = sorted(p for p in path.iterdir() if p.is_file() and p.name.startswith("part-") and not p.name.endswith(".crc"))
        for part in parts:
            c, r = _read_part(part, fmt, header, cols)
            if cols and c and c != cols:
                raise Unreadable(f"{part.name} has columns {c}, but the first part has {cols}")
            cols = cols or c
            rows += r
        return {"$table": {"columns": cols, "rows": rows}}
    except (ValueError, csv.Error, AttributeError, OSError) as e:
        # an OSError's text carries the random temp path; its strerror does not
        raise Unreadable(f"{type(e).__name__}: {(e.strerror or e) if isinstance(e, OSError) else e}") from None
