# chief wire protocol v1

Any language joins Translator in Chief by shipping a driver: a program that reads calls as JSON lines on stdin and writes one answer per line to stdout, in order. `chief` starts the driver once per run, from the command configured under `languages.<name>.driver` in `.chief/config.json`.

## Requests

```json
{"fn": "split_evenly", "args": [100, 3]}
{"new": "TokenBucket", "args": [5.0, 1.0], "ops": [["try_take", [0.0, 1.0]], ["available", [0.5]]]}
```

- `fn`: call a public function with positional `args`.
- `new`: construct a class with `args`, then call each `[method, args]` in `ops` on the same object.

## Answers

```json
{"ok": [34, 33, 33]}
{"err": "ValueError"}
{"ok": [{"ok": true}, {"ok": 4.5}]}
```

- `ok` holds the return value. Functions that return nothing answer `{"ok": null}`.
- `err` holds the kind of error raised: the source's exception class name. Kinds starting with `chief:` are driver limits (`chief:missing:name`, `chief:unencodable:Type`).
- A scenario answers `{"ok": [step answers]}`, or `{"err": kind}` when the constructor fails.
- After the last answer, a driver may write `{"$elapsed_ns": n}`: nanoseconds spent inside calls, used for speed reports.

## Values

Plain JSON, plus tagged objects for what JSON cannot carry:

| Tag | Meaning |
|---|---|
| `{"$int": "123456789012345678901"}` | integer beyond ±(2^53 - 1) |
| `{"$float": "nan"}` / `"inf"` / `"-inf"` | non-finite float |
| `{"$dec": "12.30"}` | exact decimal, compared as a string |
| `{"$bytes": "aGk="}` | bytes, base64 |

Tuples travel as arrays. Sets travel as sorted arrays (Python) or arrays in insertion order (JS).

## Comparison

`chief` compares answers structurally:

- Ints and floats with equal values match, unless the unit sets `"compare": {"strict_numbers": true}`.
- Floats match exactly unless the unit sets `"compare": {"rel_tol": ..., "abs_tol": ...}`.
- NaN matches NaN. `true` never matches `1`.
- Errors match on kind, or on presence alone with `"compare": {"errors": "any"}`.
- Object keys compare as sets; arrays compare in order.
- With `"compare": {"lone_surrogates": "replace"}`, each lone UTF-16 surrogate in a string compares as U+FFFD on both sides. Set it only after the developer accepts that difference.

## Rules for driver authors

- Keep stdout for answers only. Redirect anything the code under test prints to stderr.
- Answer every request, even on failure. Catch panics and exceptions per call.
- Exit 0 after stdin closes.
- `CHIEF_MODE=list` (optional): print `{"functions": {name: [params]}, "classes": {name: {"new": [params], "methods": {...}}}}` so `chief add` and `chief gate` can see the public API.

The bundled drivers in `drivers/` cover Python, JavaScript, and TypeScript; the Rust driver is a template you fill in per crate.
