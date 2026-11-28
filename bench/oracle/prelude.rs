// Oracle harness prelude, concatenated in front of each problem's driver.rs by bench/score.py.
// It calls the agent's crate through the fixed API, so the agent never sees or writes this code.
#![allow(dead_code, unused_imports)]
use serde_json::{json, Value as J};
use std::io::{self, BufRead, Write};
use std::panic::{self, AssertUnwindSafe};

const MARK: &str = "@@ORACLE ";

fn arg_i64(v: &J) -> i64 {
    match v.get("$int").and_then(|s| s.as_str()) {
        Some(s) => s.parse().expect("oracle: $int out of i64"),
        None => v.as_i64().unwrap_or_else(|| v.as_f64().expect("oracle: not a number") as i64),
    }
}

fn arg_f64(v: &J) -> f64 {
    match v.get("$float").and_then(|s| s.as_str()) {
        Some("nan") => f64::NAN,
        Some("inf") => f64::INFINITY,
        Some("-inf") => f64::NEG_INFINITY,
        _ => match v.get("$int").and_then(|s| s.as_str()) {
            Some(s) => s.parse().expect("oracle: bad $int"),
            None => v.as_f64().expect("oracle: not a number"),
        },
    }
}

fn arg_str(v: &J) -> String {
    v.as_str().expect("oracle: not a string").to_string()
}

fn arg_strs(v: &J) -> Vec<String> {
    v.as_array().expect("oracle: not a list").iter().map(arg_str).collect()
}

fn num_f64(x: f64) -> J {
    if x.is_nan() {
        json!({"$float": "nan"})
    } else if x.is_infinite() {
        json!({"$float": if x > 0.0 { "inf" } else { "-inf" }})
    } else {
        json!(x)
    }
}

fn num_i64(x: i64) -> J {
    if x.unsigned_abs() <= (1u64 << 53) - 1 { json!(x) } else { json!({"$int": x.to_string()}) }
}

fn ok(v: J) -> J {
    json!({ "ok": v })
}

fn res<T>(r: Result<T, String>, f: impl FnOnce(T) -> J) -> J {
    match r {
        Ok(v) => ok(f(v)),
        Err(e) => json!({ "err": e }),
    }
}

fn unknown() -> J {
    json!({"err": "oracle:unknown-call"})
}

fn main() {
    panic::set_hook(Box::new(|_| {}));
    let stdin = io::stdin();
    let mut out = io::stdout().lock();
    for line in stdin.lock().lines() {
        let line = line.expect("oracle: stdin");
        if line.trim().is_empty() {
            continue;
        }
        let req: J = serde_json::from_str(&line).expect("oracle: bad request");
        let resp = match panic::catch_unwind(AssertUnwindSafe(|| dispatch(&req))) {
            Ok(r) => r,
            Err(p) => {
                let msg = p.downcast_ref::<String>().cloned()
                    .or_else(|| p.downcast_ref::<&str>().map(|s| s.to_string()))
                    .unwrap_or_default();
                json!({ "panic": msg })
            }
        };
        writeln!(out, "{}{}", MARK, resp).expect("oracle: stdout");
        out.flush().ok();
    }
}

// ---- problem driver follows ----
