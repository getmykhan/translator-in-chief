# chief wire protocol v2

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
- `err` holds the kind of error raised: the source's exception class name. Kinds starting with `chief:` are driver limits (`chief:missing:name`, `chief:unencodable:Type`, `chief:protocol` when the driver could not read the request line because it was oversized or malformed). Those three mean the driver never saw the code's answer, so a port that fails the same way would match: `chief status` and `chief gate` refuse any recorded case that holds one. `chief:panic` records a real crash and stays allowed.
- A scenario answers `{"ok": [step answers]}`, or `{"err": kind}` when the constructor fails.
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
