#!/usr/bin/env python3
"""chief driver for Python modules (wire protocol v2, see skills/chief-translate/references/protocol.md).

Usage: python3 python_driver.py MODULE.py < calls.jsonl > results.jsonl
CHIEF_MODE=list prints the module's public functions and classes instead.
Stdlib only, Python 3.9+.
"""
import asyncio
import base64
import dataclasses
import enum
import importlib.util
import inspect
import json
import math
import os
import re
import struct
import sys
import time
import typing
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

MAX_SAFE = 2**53 - 1
CODES = {"f16": "e", "f32": "f", "f64": "d", "i8": "b", "i16": "h", "i32": "i", "i64": "q",
         "u8": "B", "u16": "H", "u32": "I", "u64": "Q", "bool": "?"}


_ISO = re.compile(r"^(.+T\d\d:\d\d:\d\d)(?:[.,](\d+))?(Z|z|[+-]\d\d(?::?\d\d)?)?$")


def iso(s):
    """fromisoformat for 3.9: any fraction length, Z, and +HHMM offsets."""
    m = _ISO.match(s)
    if m:
        head, frac, tz = m.groups()
        tz = "+00:00" if tz in ("Z", "z") else tz or ""
        if tz:
            tz = tz[:3] + ":" + (tz[-2:] if len(tz.replace(":", "")) > 3 else "00")
        s = head + ("." + frac[:6].ljust(6, "0") if frac else "") + tz
    return datetime.fromisoformat(s)


def untuple(x):
    return tuple(untuple(v) for v in x) if isinstance(x, list) else x


def tensor_in(t):
    raw, dtype, shape = base64.b64decode(t["data"]), t["dtype"], t["shape"]
    try:
        import numpy

        code = "?" if dtype == "bool" else f"<{dtype[0]}{int(dtype[1:]) // 8}"
        return numpy.frombuffer(raw, dtype=code).reshape(shape).copy()  # frombuffer is read-only; code may write in place
    except ImportError:
        n = len(raw) // struct.calcsize("<" + CODES[dtype])
        flat = list(struct.unpack(f"<{n}{CODES[dtype]}", raw))
        for n in reversed(shape[1:]):
            flat = [flat[i:i + n] for i in range(0, len(flat), n)]
        return flat


def table_in(t):
    try:
        import pandas

        return pandas.DataFrame(t["rows"], columns=t["columns"])
    except ImportError:
        return [dict(zip(t["columns"], row)) for row in t["rows"]]


def tensor_out(a):
    if hasattr(a, "detach") and hasattr(a, "numpy"):
        a = a.detach().cpu().numpy()
    kind, size = a.dtype.kind, a.dtype.itemsize * 8
    name = "bool" if kind == "b" else f"{kind}{size}"
    if name not in CODES:
        raise TypeError(name)
    return {"$tensor": {"dtype": name, "shape": list(a.shape), "data": base64.b64encode(a.tobytes()).decode()}}


def load(path):
    sys.dont_write_bytecode = True  # leave no __pycache__ in the team's source folder
    path = Path(path).resolve()
    if (path.parent / "__init__.py").is_file():  # inside a package: import it by its dotted name, as the app does
        top = path.parent
        while (top.parent / "__init__.py").is_file():
            top = top.parent
        sys.path.insert(0, str(top.parent))
        parts = path.relative_to(top.parent).with_suffix("").parts
        return importlib.import_module(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    sys.path.insert(0, str(path.parent))  # let the module import its siblings
    name = f"chief_subject_{path.stem}"  # never shadows the stdlib, even for a team file named random.py
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look the module up by name
    spec.loader.exec_module(mod)
    return mod


def enc(x):
    if x is None or isinstance(x, (bool, str)):
        return x
    if isinstance(x, int):
        return x if -MAX_SAFE <= x <= MAX_SAFE else {"$int": str(x)}
    if isinstance(x, float):
        if math.isnan(x):
            return {"$float": "nan"}
        if math.isinf(x):
            return {"$float": "inf" if x > 0 else "-inf"}
        return x
    if isinstance(x, Decimal):
        return {"$dec": str(x)}
    if isinstance(x, enum.Enum):
        return enc(x.value)
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return enc(dataclasses.asdict(x))
    if isinstance(x, datetime):
        return {"$time": x.isoformat()}
    if isinstance(x, date):
        return {"$date": x.isoformat()}
    if hasattr(x, "detach") and hasattr(x, "numpy"):  # torch tensor
        return tensor_out(x)
    if hasattr(x, "shape") and hasattr(x, "dtype") and hasattr(x, "tobytes") and getattr(x.dtype, "kind", "") in "fiub":
        return enc(x.item()) if callable(getattr(x, "item", None)) and not x.shape else tensor_out(x)
    if hasattr(x, "columns") and hasattr(x, "itertuples"):  # pandas DataFrame
        return {"$table": {"columns": [str(c) for c in x.columns],
                           "rows": [enc(list(r)) for r in x.itertuples(index=False, name=None)]}}
    if callable(getattr(x, "item", None)) and not getattr(x, "shape", None):  # numpy scalar
        return enc(x.item())
    if isinstance(x, (list, tuple)):
        return [enc(v) for v in x]
    if isinstance(x, (set, frozenset)):
        return sorted((enc(v) for v in x), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(x, dict):
        if all(isinstance(k, (str, int, float, bool)) for k in x):
            return {str(k): enc(v) for k, v in x.items()}
        return {"$map": [[enc(k), enc(v)] for k, v in x.items()]}
    if isinstance(x, (bytes, bytearray)):
        return {"$bytes": base64.b64encode(bytes(x)).decode()}
    if (hasattr(x, "__dict__") or slot_names(x)) and not (inspect.isroutine(x) or inspect.isclass(x) or inspect.ismodule(x)):
        return {k: enc(v) for k, v in fields(x).items()}
    raise TypeError(type(x).__name__)


def slot_names(x):
    names = []
    for t in type(x).__mro__:
        s = t.__dict__.get("__slots__", ())
        names += [s] if isinstance(s, str) else list(s)
    return names


def fields(x):
    """An object's public data: attributes that do not start with _, minus functions and classes."""
    out = {}
    for n in dict.fromkeys([*(vars(x) if hasattr(x, "__dict__") else ()), *slot_names(x)]):
        if n.startswith("_"):
            continue
        try:
            v = getattr(x, n)
        except AttributeError:  # a slot never set
            continue
        if not (inspect.isroutine(v) or inspect.isclass(v)):
            out[n] = v
    return out


def dec(x):
    if isinstance(x, list):
        return [dec(v) for v in x]
    if isinstance(x, dict):
        if len(x) == 1:
            ((k, v),) = x.items()
            if k == "$int":
                return int(v)
            if k == "$float":
                return float(v)
            if k == "$dec":
                return Decimal(v)
            if k == "$bytes":
                return base64.b64decode(v)
            if k == "$time":
                return iso(v)
            if k == "$date":
                return date.fromisoformat(v)
            if k == "$map":
                return {untuple(dec(a)): dec(b) for a, b in v}
            if k == "$tensor":
                return tensor_in(v)
            if k == "$table":
                return table_in(v)
        return {k: dec(v) for k, v in x.items()}
    return x


class Clock:
    ns = 0


def invoke(fn, args, keep=None):
    """Call fn and answer its result. With keep, store the result there instead: a later step calls into it."""
    start = time.perf_counter_ns()
    try:
        out = fn(*dec(args))
        if inspect.isawaitable(out):
            out = asyncio.run(out)
    except RecursionError:
        return {"err": "RecursionError"}
    except MemoryError:  # how much memory a machine has is not the code's behavior
        return {"err": TOO_LARGE_ERR}
    except Exception as e:  # the exception class name is the recorded behavior
        return {"err": type(e).__name__}
    finally:
        Clock.ns += time.perf_counter_ns() - start
    if keep is not None:
        keep.append(out)
        return {"ok": {"$obj": True}}
    try:
        return {"ok": enc(out)}
    except MemoryError:
        return {"err": TOO_LARGE_ERR}
    except Exception as e:  # enc names the type it cannot carry; anything else (an int too long for str()) by class
        return {"err": f"chief:unencodable:{e if isinstance(e, TypeError) else type(e).__name__}"}


def call(mod, req):
    name = req.get("new") or req.get("fn")
    target = getattr(mod, name, None)
    if target is None:
        return {"err": f"chief:missing:{name}"}
    if "new" not in req and "ops" not in req:
        return invoke(target, req.get("args", []))
    objs = []  # objs[0]: what the scenario made; objs[n]: what step n returned, when a later step calls into it
    made = invoke(target, req.get("args", []), objs)
    if "err" in made:
        return made
    ops = req.get("ops", [])
    kept = {op[2] for op in ops if len(op) > 2 and isinstance(op[2], int)}
    steps = []
    for n, op in enumerate(ops, 1):
        method, args, on = op[0], op[1], op[2] if len(op) > 2 else 0
        if not isinstance(on, int) or isinstance(on, bool) or not 0 <= on < len(objs):
            steps.append({"err": "chief:protocol"})
            objs.append(None)
            continue
        bound = getattr(objs[on], method, None)
        keep = [] if n in kept else None
        steps.append(invoke(bound, args, keep) if bound else {"err": f"chief:missing:{method}"})
        objs.append(keep[0] if keep else None)
    return {"ok": steps}


def spec_of(tp):
    """Best-effort chief input spec from a type annotation; "TODO" when unknown."""
    origin, args = typing.get_origin(tp), typing.get_args(tp)
    if tp is bool:
        return "bool"
    if tp is int:
        return {"int": [-1000, 1000]}
    if tp is float:
        return {"float": [-1000.0, 1000.0]}
    if tp is str:
        return {"str": {"chars": "unicode", "max": 16}}
    if origin in (list, typing.List) and args:
        return {"list": spec_of(args[0]), "max": 8}
    if origin in (dict, typing.Dict) and len(args) == 2 and args[0] is str:
        return {"dict": spec_of(args[1]), "max": 5}
    if origin is typing.Union and type(None) in args and len(args) == 2:
        return {"optional": spec_of(next(a for a in args if a is not type(None)))}
    return "TODO"


def params(fn):
    try:
        hints = typing.get_type_hints(fn)
        sig = inspect.signature(fn)
    except (TypeError, ValueError, NameError):
        return []
    return [
        {"name": p.name, "spec": spec_of(hints.get(p.name))}
        for p in sig.parameters.values()
        if p.name != "self" and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
    ]


def listing(mod):
    out = {"functions": {}, "classes": {}}
    for name, obj in vars(mod).items():
        if name.startswith("_") or getattr(obj, "__module__", None) != mod.__name__:
            continue
        if inspect.isclass(obj):
            if issubclass(obj, BaseException) or dataclasses.is_dataclass(obj) or issubclass(obj, enum.Enum):
                continue  # data and error types travel as values, not as APIs
            methods = {
                m: params(f)
                for m, f in vars(obj).items()
                if not m.startswith("_") and inspect.isfunction(f)
            }
            out["classes"][name] = {"new": params(obj.__init__), "methods": methods}
        elif inspect.isfunction(obj):
            out["functions"][name] = params(obj)
    return out


TOO_LARGE, TOO_LARGE_ERR = 1 << 20, "chief:too-large"  # chief records no answer past 1 MB of JSON


def answer(result):
    try:
        line = json.dumps(result)
    except MemoryError:
        line = ""
    return line if 0 < len(line) <= TOO_LARGE else json.dumps({"err": TOO_LARGE_ERR})


def main():
    real_stdout = sys.stdout
    sys.stdout = sys.stderr  # prints from the code under test must not corrupt the protocol
    mod = load(sys.argv[1])
    if os.environ.get("CHIEF_MODE") == "list":
        real_stdout.write(json.dumps(listing(mod)) + "\n")
        return
    for line in sys.stdin:
        if line.strip():
            real_stdout.write(answer(call(mod, json.loads(line))) + "\n")
            real_stdout.flush()
    real_stdout.write(json.dumps({"$elapsed_ns": Clock.ns}) + "\n")


if __name__ == "__main__":
    main()
