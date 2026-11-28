use canon::expr::*;
use num_bigint::BigInt;
use std::collections::HashMap;

fn to_value(v: &J) -> Value {
    if let Some(b) = v.as_bool() {
        return Value::Bool(b);
    }
    if let Some(s) = v.get("$int").and_then(|s| s.as_str()) {
        return Value::Int(s.parse::<BigInt>().unwrap());
    }
    if let Some(i) = v.as_i64() {
        return Value::Int(BigInt::from(i));
    }
    Value::Float(arg_f64(v))
}

fn from_value(v: Value) -> J {
    match v {
        Value::Bool(b) => json!(b),
        Value::Float(f) => num_f64(f),
        Value::Int(i) => match i64::try_from(&i) {
            Ok(x) => num_i64(x),
            Err(_) => json!({"$int": i.to_string()}),
        },
    }
}

fn dispatch(req: &J) -> J {
    let a = &req["args"];
    match req["fn"].as_str().unwrap_or("") {
        "evaluate" => {
            let env: HashMap<String, Value> =
                a[1].as_object().unwrap().iter().map(|(k, v)| (k.clone(), to_value(v))).collect();
            res(evaluate(&arg_str(&a[0]), &env), from_value)
        }
        _ => unknown(),
    }
}
