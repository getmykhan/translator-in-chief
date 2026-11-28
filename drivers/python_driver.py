#!/usr/bin/env python3
"""chief driver for Python modules (wire protocol v1, see docs/protocol.md).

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
import sys
import time
import typing
from decimal import Decimal
from pathlib import Path

MAX_SAFE = 2**53 - 1


def load(path):
    sys.dont_write_bytecode = True  # leave no __pycache__ in the team's source folder
    path = Path(path).resolve()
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
    if isinstance(x, (list, tuple)):
        return [enc(v) for v in x]
    if isinstance(x, (set, frozenset)):
        return sorted((enc(v) for v in x), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(x, dict):
        return {str(k): enc(v) for k, v in x.items()}
    if isinstance(x, (bytes, bytearray)):
        return {"$bytes": base64.b64encode(bytes(x)).decode()}
    raise TypeError(type(x).__name__)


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
        return {k: dec(v) for k, v in x.items()}
    return x


class Clock:
    ns = 0


def invoke(fn, args):
    start = time.perf_counter_ns()
    try:
        out = fn(*dec(args))
        if inspect.isawaitable(out):
            out = asyncio.run(out)
    except RecursionError:
        return {"err": "RecursionError"}
    except Exception as e:  # the exception class name is the recorded behavior
        return {"err": type(e).__name__}
    finally:
        Clock.ns += time.perf_counter_ns() - start
    try:
        return {"ok": enc(out)}
    except Exception as e:  # e.g. an unknown type, or an int too long for str()
        return {"err": f"chief:unencodable:{type(e).__name__}"}


def call(mod, req):
    name = req.get("new") or req.get("fn")
    target = getattr(mod, name, None)
    if target is None:
        return {"err": f"chief:missing:{name}"}
    if "new" not in req:
        return invoke(target, req.get("args", []))
    box = []  # the constructed object stays out of the encoder
    made = invoke(lambda *a: box.append(target(*a)), req.get("args", []))
    if "err" in made:
        return made
    steps = []
    for method, args in req.get("ops", []):
        bound = getattr(box[0], method, None)
        steps.append(invoke(bound, args) if bound else {"err": f"chief:missing:{method}"})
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


def main():
    real_stdout = sys.stdout
    sys.stdout = sys.stderr  # prints from the code under test must not corrupt the protocol
    mod = load(sys.argv[1])
    if os.environ.get("CHIEF_MODE") == "list":
        real_stdout.write(json.dumps(listing(mod)) + "\n")
        return
    for line in sys.stdin:
        if line.strip():
            real_stdout.write(json.dumps(call(mod, json.loads(line))) + "\n")
    real_stdout.write(json.dumps({"$elapsed_ns": Clock.ns}) + "\n")


if __name__ == "__main__":
    main()
