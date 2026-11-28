//! chief driver (wire protocol v1): lets `chief verify` call this crate.
use serde_json::{json, Value};
use std::io::{self, BufRead, Write};
use std::panic::{self, AssertUnwindSafe};
use std::time::Instant;

use canon::{labels, shipping};

/// One function call. Ok(json) is the return value; Err(kind) is the error the source raises.
fn call(unit: &str, req: &Value) -> Result<Value, String> {
    let a = &req["args"];
    let kind = |e: shipping::QuoteError| e.kind().to_string();
    match (unit, req["fn"].as_str().unwrap_or("")) {
        ("shipping", "quote_cents") => shipping::quote_cents(int(&a[0]), &text(&a[1])).map(|v| json!(v)).map_err(kind),
        ("shipping", "parcels") => shipping::parcels(int(&a[0]), int(&a[1])).map(|v| json!(v)).map_err(kind),
        ("labels", "formatKg") => Ok(json!(labels::format_kg(float(&a[0])))),
        ("labels", "labelLine") => Ok(json!(labels::label_line(&text(&a[0]), float(&a[1])))),
        (u, f) => Err(format!("chief:missing:{u}.{f}")),
    }
}

/// Class scenarios. This crate has none.
fn scenario(unit: &str, req: &Value) -> Result<Value, String> {
    Err(format!("chief:missing:{unit}.{}", req["new"].as_str().unwrap_or("")))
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

fn answer(r: Result<Value, String>) -> Value {
    match r {
        Ok(v) => json!({ "ok": v }),
        Err(kind) => json!({ "err": kind }),
    }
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
            if req.get("new").is_some() { scenario(&unit, &req) } else { call(&unit, &req) }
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
