# Driver templates for compiled languages

A driver is the small program `chief` runs to call your code: it reads one JSON request per line on stdin and writes one JSON answer per line, as [protocol.md](../protocol.md) describes. Drivers are symmetric. One template lets `chief record` run a source in that language and lets `chief verify` replay cases against a port in it.

Compiled languages share one shape, so a driver is a dispatch table plus plumbing:

- **Dispatch table (you edit this).** A map from `unit.function` to a call that decodes the arguments, calls your code, and returns the value and the error. A second map does the same for classes, returning the object's methods. A hand-written listing of each unit's public API answers `CHIEF_MODE=list`.
- **Plumbing (leave as is).** Reading requests, decoding the `$int`, `$float` and `$bytes` tags, encoding answers, recovering panics as `chief:panic`, reporting the error kind, flushing after each answer, and the `$elapsed_ns` line at the end.

## Checklist

1. Dispatch-table keys are the names on the wire. Choose them to match how the other side names its functions, in both directions: a port keeps the source's names, and a Go source exposes `Pack` as `"pack"` for a Python team.
2. Name each error kind like the source's exception class (give the error a `Kind()` method, or the language's equivalent). Anything else reports as `Error`.
3. Keep stdout for answers. Point the language's stdout at stderr while calls run.
4. Answer every request, even when the call panics or the function is missing (`chief:missing:name`).
5. Flush after every answer and exit 0 when stdin closes.
6. List mode: `chief` passes the unit (argv and `CHIEF_UNIT`); print that unit's `{"functions": ..., "classes": ...}` with a `{"name", "spec"}` per parameter, from `CHIEF_MODE=list`, so `chief add` and the coverage check see the API. A language without reflection hand-writes it.
7. Configure the language in `.chief/config.json` with `build`, `test`, `driver` and `cwd`; `chief` fills in what you omit for the built-in languages. `build` and `test` run in `cwd`. The driver runs from the original code's folder, so both sides see the same working directory: reach the language's own folder with `{cwd}` (`{cwd}/chief_driver {unit}`, or `cargo run --manifest-path {cwd}/Cargo.toml`), never with a relative path.
8. Read the language's traps in [traps.md](../traps.md) and record an input for each.
9. When the driver's language is a source language, the driver file sits inside `sources`, and `chief gate` counts it as unported code. Exempt it with `chief exempt c/chief_driver.c --why "chief driver"` and have a person approve it (`--approve`), or keep the driver outside the `sources` directories. A destination driver needs nothing.

Guides: [Go](go.md), [C and C++](c.md), [Haskell](haskell.md), [Swift](swift.md). Rust keeps its own guide in [rust-driver.md](../rust-driver.md).
