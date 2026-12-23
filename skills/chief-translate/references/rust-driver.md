# Rust driver

`chief verify` calls your crate through a small example binary. It lives in `examples/` so `serde_json` stays a dev-dependency:

```sh
cargo add --dev serde_json --features float_roundtrip
```

Keep `float_roundtrip`. Without it serde_json can parse a float one ULP off (`27.051000000000002` becomes `27.051`), and your port gets inputs the source never saw.

Save as `examples/chief_driver.rs` and fill in `call` and `scenario`. One driver serves every unit in the crate; `chief` passes the unit name as the first argument.

```rust
//! chief driver (wire protocol v2): lets `chief verify` call this crate.
use serde_json::{json, Value};
use std::io::{self, BufRead, Write};
use std::panic::{self, AssertUnwindSafe};
use std::time::Instant;

use canon::billing; // your crate and modules

/// One function call. Ok(json) is the return value; Err(kind) is the error the source raises,
/// named exactly like the source's exception class ("ValueError", "RangeError", ...).
fn call(unit: &str, req: &Value) -> Result<Value, String> {
    let a = &req["args"];
    match (unit, req["fn"].as_str().unwrap_or("")) {
        ("billing", "split_evenly") => billing::split_evenly(int(&a[0]), int(&a[1]))
            .map(|v| json!(v))
            .map_err(|e| e.kind().to_string()),
        ("billing", "format_cents") => Ok(json!(billing::format_cents(int(&a[0])))),
        (u, f) => Err(format!("chief:missing:{u}.{f}")),
    }
}

/// A scenario: make an object, then run methods in order. Each step is answered on its own,
/// so an error in step 3 does not hide step 4. A class (`new`) matches by its name; a function whose
/// result gets steps (`fn` with `ops`) matches by the function's name: build the object by calling it.
fn scenario(unit: &str, req: &Value) -> Result<Value, String> {
    let a = &req["args"];
    match (unit, req["new"].as_str().or(req["fn"].as_str()).unwrap_or("")) {
        ("billing", "Ledger") => {
            let mut obj = billing::Ledger::new(text(&a[0])).map_err(|e| e.kind().to_string())?;
            Ok(steps(req, |method, x, _on| match method {
                "post" => obj.post(int(&x[0])).map(|v| json!(v)).map_err(|e| e.kind().to_string()),
                "balance" => Ok(json!(obj.balance())),
                _ => Err(format!("chief:missing:{method}")),
            }))
        }
        (u, c) => Err(format!("chief:missing:{u}.{c}")),
    }
}

// ---- plumbing: leave as is ----

fn int(v: &Value) -> i64 {
    match v.get("$int").and_then(Value::as_str) {
        Some(s) => s.parse().expect("$int does not fit i64"),
        None => v.as_i64().expect("expected an integer"),
    }
}

fn float(v: &Value) -> f64 {
    match v.get("$float").and_then(Value::as_str) {
        Some("nan") => f64::NAN,
        Some("inf") => f64::INFINITY,
        Some("-inf") => f64::NEG_INFINITY,
        _ => v.as_f64().expect("expected a number"),
    }
}

fn text(v: &Value) -> String {
    v.as_str().expect("expected a string").to_owned()
}

/// JSON has no NaN or infinity; tag them the way the other drivers do.
fn float_out(x: f64) -> Value {
    if x.is_nan() {
        json!({"$float": "nan"})
    } else if x.is_infinite() {
        json!({"$float": if x > 0.0 { "inf" } else { "-inf" }})
    } else {
        json!(x)
    }
}

fn answer(r: Result<Value, String>) -> Value {
    match r {
        Ok(v) => json!({ "ok": v }),
        Err(kind) => json!({ "err": kind }),
    }
}

/// f gets each step's method, args and `on`: 0 is the object the scenario made, n is what step n returned.
/// When a later step calls into a step's result, keep that object in the arm and answer
/// `Ok(json!({"$obj": true}))` for the step that returned it.
fn steps(req: &Value, mut f: impl FnMut(&str, &Value, u64) -> Result<Value, String>) -> Value {
    let ops = req["ops"].as_array().cloned().unwrap_or_default();
    Value::Array(ops.iter().map(|op| {
        let on = op.get(2).and_then(Value::as_u64).unwrap_or(0);
        answer(f(op[0].as_str().unwrap_or(""), &op[1], on))
    }).collect())
}

fn main() {
    let unit = std::env::args().nth(1).unwrap_or_default();
    panic::set_hook(Box::new(|_| {})); // a panic is reported as {"err": "panic"}, not printed
    let mut out = io::stdout().lock();
    let mut elapsed: u128 = 0;
    for line in io::stdin().lock().lines() {
        let line = line.expect("stdin");
        if line.trim().is_empty() {
            continue;
        }
        let req: Value = serde_json::from_str(&line).expect("bad request");
        let start = Instant::now();
        let result = panic::catch_unwind(AssertUnwindSafe(|| {
            if req.get("new").is_some() || req.get("ops").is_some() { scenario(&unit, &req) } else { call(&unit, &req) }
        }));
        elapsed += start.elapsed().as_nanos();
        let resp = match result {
            Ok(r) => answer(r),
            Err(_) => json!({ "err": "panic" }),
        };
        writeln!(out, "{resp}").expect("stdout");
    }
    writeln!(out, "{}", json!({ "$elapsed_ns": elapsed as u64 })).expect("stdout");
}
```

A function that returns a struct answers its public fields, the way the other drivers send an object: `Ok(json!({"sku": item.sku, "qty": item.qty}))`. Leave private fields out.

## Rich values (protocol v2)

Add these helpers next to `float_out` when a unit returns tables, tensors or timestamps. They build the tagged JSON with `serde_json` alone.

```rust
const B64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

fn b64(bytes: &[u8]) -> String {
    let mut s = String::new();
    for c in bytes.chunks(3) {
        let n = (c[0] as u32) << 16 | (*c.get(1).unwrap_or(&0) as u32) << 8 | *c.get(2).unwrap_or(&0) as u32;
        for i in 0..4 {
            if i <= c.len() { s.push(B64[(n >> (18 - 6 * i) & 63) as usize] as char) } else { s.push('=') }
        }
    }
    s
}

/// `dtype` is "f32", "f64", "i32", "i64", "u8", ... or "bool"; `le` is the values as little-endian bytes
/// (`vals.iter().flat_map(|v| v.to_le_bytes()).collect()`), row-major.
fn tensor_out(dtype: &str, shape: &[usize], le: &[u8]) -> Value {
    json!({"$tensor": {"dtype": dtype, "shape": shape, "data": b64(le)}})
}

fn table_out(columns: &[&str], rows: Vec<Vec<Value>>) -> Value {
    json!({"$table": {"columns": columns, "rows": rows}})
}

/// RFC 3339 / ISO 8601 text, e.g. chrono's `dt.to_rfc3339()`. A trailing `Z` is fine.
fn time_out(iso: &str) -> Value {
    json!({"$time": iso})
}
```

A map with non-string keys is `{"$map": [[key, value], ...]}`; order does not matter. Read incoming `$tensor`, `$table` and `$time` arguments from `v["$tensor"]["data"]` and friends.

## Conventions

- **Errors:** model the source's exception classes as an error enum with a `kind()` method returning the class name. If the public API must return `Result<_, String>`, start the message with the class name (`"ValueError: parts must be positive"`) and split it here.
- **Numbers:** integers beyond ±(2^53 - 1) arrive as `{"$int": "digits"}`, which `int()` handles. For values beyond `i64`, parse the string into a big-integer type. Emit floats through `float_out`.
- **Decimals:** Python `Decimal` values travel as `{"$dec": "12.30"}` and compare as exact strings.
- **Strings:** JSON strings are Unicode. A source string holding a lone UTF-16 surrogate cannot become a Rust `String`. The mismatch is real: report it. If the developer accepts U+FFFD in its place, they declare it with `"compare": {"lone_surrogates": "replace"}` in `unit.json`.
- **Printing:** never print to stdout from library code; stdout carries the protocol.
