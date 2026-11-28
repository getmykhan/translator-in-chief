use canon::money::*;

fn dispatch(req: &J) -> J {
    let a = &req["args"];
    match req["fn"].as_str().unwrap_or("") {
        "format_cents" => ok(json!(format_cents(arg_i64(&a[0])))),
        "split_evenly" => res(split_evenly(arg_i64(&a[0]), arg_i64(&a[1])), |v| json!(v)),
        "apply_discount" => res(apply_discount(arg_i64(&a[0]), arg_f64(&a[1])), |v| json!(v)),
        _ => unknown(),
    }
}
