# chief wire protocol v2

Any language joins Translator in Chief by shipping a driver: a program that reads calls as JSON lines on stdin and writes one answer per line to stdout, in order. `chief` starts the driver once per run, from the command configured under `languages.<name>.driver` in `.chief/config.json`.

## Requests

```json
{"fn": "split_evenly", "args": [100, 3]}
{"new": "TokenBucket", "args": [5.0, 1.0], "ops": [["try_take", [0.0, 1.0]], ["available", [0.5]]]}
{"fn": "open_ledger", "args": ["acme"], "ops": [["post", [500]], ["split", []], ["balance", [], 2]]}
```

- `fn`: call a public function with positional `args`. With `ops`, run the steps on what it returns, the way `new` does.
- `new`: construct a class with `args`, then call each `[method, args]` in `ops` on the same object.
- A step `[method, args, n]` calls the method on what step `n` returned. Steps count from 1, and 0 is the object the scenario made. Step `n` then answers `{"ok": {"$obj": true}}` instead of its value, since a later step checks it through its methods. An `n` that names no earlier step answers `chief:protocol`.

## Answers

```json
{"ok": [34, 33, 33]}
{"err": "ValueError"}
{"ok": [{"ok": true}, {"ok": 4.5}]}
```

- `ok` holds the return value. Functions that return nothing answer `{"ok": null}`.
- `err` holds the kind of error raised: the source's exception class name. Kinds starting with `chief:` are driver limits (`chief:missing:name`, `chief:unencodable:Type`, `chief:protocol` when the driver could not read the request line because it was oversized or malformed, `chief:too-large` when the answer's JSON passes 1 MB or the code ran out of memory building it). Those mean the driver never saw or never sent the code's answer, so a port that fails the same way would match: `chief status` and `chief gate` refuse any recorded case that holds one. `chief record` leaves an input that answers `chief:too-large` out of the cases and names it, and chief reads any driver line past 1 MB as `chief:too-large`. `chief:panic` records a real crash and stays allowed.
- A scenario answers `{"ok": [step answers]}`, or `{"err": kind}` when making the object fails (the constructor or the function raised).
- Flush stdout after every answer line, so a caller can stream.
- After the last answer, a driver may write `{"$elapsed_ns": n}`: nanoseconds spent inside calls, used for speed reports.

## Values

Plain JSON, plus tagged objects for what JSON cannot carry:

| Tag | Meaning |
|---|---|
| `{"$int": "123456789012345678901"}` | integer beyond ±(2^53 - 1) |
| `{"$float": "nan"}` / `"inf"` / `"-inf"` | non-finite float |
| `{"$dec": "12.30"}` | exact decimal, compared as a string |
| `{"$bytes": "aGk="}` | bytes, base64 |
| `{"$time": "2026-01-01T00:00:00+00:00"}` | an instant, ISO 8601 (naive means UTC, a trailing `Z` is fine) |
| `{"$date": "2026-01-01"}` | a calendar date |
| `{"$map": [[key, value], ...]}` | a map with non-string keys |
| `{"$table": {"columns": ["a"], "rows": [[1]]}}` | a table |
| `{"$tensor": {"dtype": "f32", "shape": [2, 3], "data": "<base64>"}}` | an n-d array, row-major, little-endian; dtype is `f16 f32 f64 i8 i16 i32 i64 u8 u16 u32 u64` or `bool` |

v2 is additive: a v1 driver and its recorded answers still compare the same. Python encodes `datetime`, `date`, dicts with non-string keys, numpy arrays and torch tensors, and pandas DataFrames (by duck typing, so none of them is required). Node encodes `Date`, `Map` with a non-string key, and typed arrays (except `Uint8Array`, which stays `$bytes`).

Tuples travel as arrays. Sets travel as sorted arrays (Python) or arrays in insertion order (JS).

An object that is none of the above, such as a class instance or a Go struct, travels as a JSON object of its public data. That means fields whose names do not start with `_` (in Go, exported fields named by their `json` tag), minus methods and other functions. Python reads instance attributes and `__slots__`. A dict or a JavaScript object literal keeps every key. An object with no fields to read (a generator, a file handle) answers `chief:unencodable:Type`. When an object's fields are its internals (a parser, a client), check it through its methods with a scenario instead.

## Comparison

`chief` compares answers structurally:

- Ints and floats with equal values match, unless the unit sets `"compare": {"strict_numbers": true}`.
- Floats match exactly unless the unit sets `"compare": {"rel_tol": ..., "abs_tol": ...}`.
- NaN matches NaN. `true` never matches `1`.
- Errors match on kind, or on presence alone with `"compare": {"errors": "any"}`.
- Object keys compare as sets; arrays compare in order.
- `$time` values match when they are the same instant, whatever the offset.
- `$map` pairs match as a set. `$table` columns match in order and rows as a bag, unless `"compare": {"ordered_tables": true}`.
- `$tensor` values match on dtype family (`f`, `i`, `u`, `bool`), shape, then element by element with `rel_tol` and `abs_tol`.
- `"compare": {"ignore": ["ok.body.created_at", "ok.items[*].id"]}` drops those paths from both answers first. A path may start with `$.`; a segment may end in `[*]` or `[N]`.
- When either answer carries a `world` snapshot, the two `world` values must match too.
- With `"compare": {"lone_surrogates": "replace"}`, each lone UTF-16 surrogate in a string compares as U+FFFD on both sides. Set it only after the developer accepts that difference.

## Rules for driver authors

- Keep stdout for answers only. Redirect anything the code under test prints to stderr.
- Answer every request, even on failure. Catch panics and exceptions per call.
- Exit 0 after stdin closes.
- `CHIEF_MODE=list` (optional): receive the unit (argv and `CHIEF_UNIT`) and print `{"functions": {name: [params]}, "classes": {name: {"new": [params], "methods": {...}}}}` so `chief add` and `chief gate` can see the public API.

The bundled drivers in `drivers/` cover Python, JavaScript, and TypeScript; the Rust and Go drivers are templates you fill in per project (see [drivers/README.md](drivers/README.md) and [rust-driver.md](rust-driver.md)).
