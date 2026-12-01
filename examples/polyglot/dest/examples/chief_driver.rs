//! chief driver (wire protocol v2): lets `chief verify` call this crate.
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::io::{self, BufRead, Write};
use std::panic::{self, AssertUnwindSafe};
use std::time::Instant;

use polyglot_dest::{churn, features, inventory, pricing};

fn stock(v: &Value) -> inventory::Stock {
    v.as_object().expect("expected an object").iter().map(|(k, n)| (k.clone(), int(n))).collect::<BTreeMap<_, _>>()
}

fn call(unit: &str, req: &Value) -> Result<Value, String> {
    let a = &req["args"];
    let e = |k: &str| k.to_string();
    match (unit, req["fn"].as_str().unwrap_or("")) {
        ("pricing", "volumeDiscountPct") => Ok(json!(pricing::volume_discount_pct(int(&a[0])))),
        ("pricing", "quote") => pricing::quote(int(&a[0]), int(&a[1]), a[2].as_str())
            .map(|q| json!({"subtotal": q.subtotal, "discount": q.discount, "total": q.total}))
            .map_err(e),
        ("inventory", "available") => Ok(json!(inventory::available(&stock(&a[0]), a[1].as_str().unwrap()))),
        ("inventory", "reserve") => inventory::reserve(&stock(&a[0]), a[1].as_str().unwrap(), int(&a[2]))
            .map(|s| json!(s))
            .map_err(e),
        ("churn-features", "normalize") => {
            Ok(Value::Array(features::normalize(int(&a[0]), int(&a[1]), int(&a[2])).into_iter().map(float_out).collect()))
        }
        ("churn-predict", "score") => Ok(float_out(churn::score(int(&a[0]), int(&a[1]), int(&a[2])))),
        ("churn-predict", "label") => Ok(json!(churn::label(int(&a[0]), int(&a[1]), int(&a[2])))),
        (u, f) => Err(format!("chief:missing:{u}.{f}")),
    }
}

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

fn steps(req: &Value, mut f: impl FnMut(&str, &Value) -> Result<Value, String>) -> Value {
    let ops = req["ops"].as_array().cloned().unwrap_or_default();
    Value::Array(ops.iter().map(|op| answer(f(op[0].as_str().unwrap_or(""), &op[1]))).collect())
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
