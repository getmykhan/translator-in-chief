"""Record calls to a unit's public API inside the team's test process. Started by `chief capture` via PYTHONPATH.

Every failure here goes to stderr as one line; the team's code never sees an exception from capture.
"""
from __future__ import annotations

import atexit
import contextvars
import datetime
import decimal
import enum
import functools
import importlib.abc
import importlib.util
import inspect
import json
import os
import sys
import threading
import weakref

FILE = os.environ.get("CHIEF_CAPTURE_FILE", "")
SOURCES = {os.path.realpath(p) for p in os.environ.get("CHIEF_CAPTURE_SOURCES", "").split(os.pathsep) if p}
HERE = os.path.dirname(os.path.realpath(__file__))
DRIVER = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))), "drivers", "python_driver.py")
BUSY = contextvars.ContextVar("chief_capture_busy", default=False)  # per thread and per asyncio task
INSTANCES: dict = {}  # id -> scenario, written when the instance dies or the process exits
STRONG: dict = {}  # id -> instance, only for objects that cannot be weak-referenced
_enc: list = []
_lock = threading.RLock()  # a GC pass inside append can finalize an instance whose flush appends again, on this thread


def warn(what: str, e: BaseException) -> None:
    try:
        print(f"chief capture: {what}: {type(e).__name__}: {e}", file=sys.__stderr__)
    except Exception:
        pass


SCALARS = {type(None), bool, int, float, str, bytes, bytearray, decimal.Decimal, datetime.datetime, datetime.date}
LIBS = {"numpy", "pandas", "torch"}


def plain(x) -> bool:
    """True when `x` is built only from types whose attributes the driver can read without running team code.

    Exact types only: a Mock, or any class with a `__getattr__`, would answer the driver's duck-typing probes.
    """
    t = type(x)
    if t in SCALARS:
        return True
    if t in (list, tuple, set, frozenset):
        return all(plain(v) for v in x)
    if t is dict:
        return all(plain(k) and plain(v) for k, v in x.items())
    if issubclass(t, enum.Enum):
        return plain(x._value_)
    if "__dataclass_fields__" in vars(t) and not isinstance(x, type):
        try:
            fields = object.__getattribute__(x, "__dict__")  # no team property or __getattr__ runs
        except AttributeError:  # slotted: the slot descriptors are the fields
            return all(plain(getattr(x, f)) for f in t.__dataclass_fields__)
        return all(f in fields and plain(fields[f]) for f in t.__dataclass_fields__)
    return t.__module__.split(".")[0] in LIBS


def encode(args: list):
    """Args in protocol form, or None when they are not plain data or the driver cannot encode them (the call is skipped)."""
    try:
        if not plain(args):
            return None
    except RecursionError:
        return None
    if not _enc:
        spec = importlib.util.spec_from_file_location("_chief_capture_driver", DRIVER)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["_chief_capture_driver"] = mod
        spec.loader.exec_module(mod)
        _enc.append(mod.enc)
    try:
        return _enc[0](args)
    except TypeError:
        return None


def positional(fn, args: tuple, kwargs: dict, skip: int) -> list | None:
    """The call's args as positions (without the first `skip` of them), or None if keywords cannot be placed."""
    if not kwargs:
        return list(args[skip:])
    try:
        bound = inspect.signature(fn).bind(*args, **kwargs)
    except TypeError:  # deliberately bad call: the original raises it, capture stays quiet
        return None
    return None if bound.kwargs else list(bound.args[skip:])


def append(row: dict) -> None:
    with _lock, open(FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def flush(key: int) -> None:
    STRONG.pop(key, None)
    scenario = INSTANCES.pop(key, None)
    if scenario is not None:
        try:
            append(scenario)
        except Exception as e:
            warn("writing scenarios", e)


def track(instance, scenario: dict) -> None:
    key = id(instance)
    INSTANCES[key] = scenario
    try:
        weakref.finalize(instance, flush, key)
    except TypeError:  # no weak references (slots): keep it alive and write at exit
        STRONG[key] = instance


def wrap(fn, kind: str, label: str):
    """kind: fn (module function), init (constructor) or op (method). Only the outermost wrapped call is an input."""
    skip = 0 if kind == "fn" else 1

    def before(args, kwargs):
        coded = None
        try:
            pos = positional(fn, args, kwargs, skip)
            coded = None if pos is None else encode(pos)
            if coded is not None and kind == "fn":
                append({"fn": label, "args": coded})
            elif coded is not None and kind == "op" and id(args[0]) in INSTANCES:
                INSTANCES[id(args[0])]["ops"].append([label, coded])
        except Exception as e:
            warn(f"recording {label}", e)
        return coded

    def after(args, coded):
        if kind == "init" and coded is not None:  # an instance that failed to build has no scenario
            track(args[0], {"new": label, "args": coded, "ops": []})

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def awrapper(*args, **kwargs):
            if BUSY.get():
                return await fn(*args, **kwargs)
            token = BUSY.set(True)
            try:
                coded = before(args, kwargs)
                result = await fn(*args, **kwargs)
                after(args, coded)
                return result
            finally:
                BUSY.reset(token)
        return awrapper

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if BUSY.get():
            return fn(*args, **kwargs)
        token = BUSY.set(True)
        try:
            coded = before(args, kwargs)
            result = fn(*args, **kwargs)
            after(args, coded)
            return result
        finally:
            BUSY.reset(token)
    return wrapper


def patch(mod) -> None:
    for name, obj in list(vars(mod).items()):
        if name.startswith("_") or getattr(obj, "__module__", None) != mod.__name__:
            continue
        if inspect.isfunction(obj):
            setattr(mod, name, wrap(obj, "fn", name))
        elif inspect.isclass(obj):
            if inspect.isfunction(obj.__init__):  # own or inherited; object.__init__ is not a function
                obj.__init__ = wrap(obj.__init__, "init", name)
            for mname, m in list(vars(obj).items()):
                if not mname.startswith("_") and inspect.isfunction(m):
                    setattr(obj, mname, wrap(m, "op", mname))


class Loader:
    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def exec_module(self, module):
        self.inner.exec_module(module)
        try:
            patch(module)
        except Exception as e:
            warn(f"wrapping {module.__name__}", e)


class Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        for finder in sys.meta_path:
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is None:
                continue
            try:
                if spec.origin and os.path.realpath(spec.origin) in SOURCES and hasattr(spec.loader, "exec_module"):
                    spec.loader = Loader(spec.loader)
            except Exception as e:
                warn(f"wrapping {name}", e)
            return spec
        return None


def write_scenarios() -> None:
    for key in list(INSTANCES):
        flush(key)


def chain() -> None:
    """Run the team's own sitecustomize, which this one shadows."""
    seen = False
    for entry in sys.path:
        folder = os.path.realpath(entry or ".")
        if folder == HERE:
            seen = True
            continue
        theirs = os.path.join(folder, "sitecustomize.py")
        if seen and os.path.isfile(theirs):
            spec = importlib.util.spec_from_file_location("_chief_team_sitecustomize", theirs)
            spec.loader.exec_module(importlib.util.module_from_spec(spec))
            return


if FILE and SOURCES:
    sys.meta_path.insert(0, Finder())
    atexit.register(write_scenarios)
chain()
