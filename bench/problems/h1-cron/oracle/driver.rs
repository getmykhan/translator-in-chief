use canon::cron::*;

fn dispatch(req: &J) -> J {
    let a = &req["args"];
    match req["fn"].as_str().unwrap_or("") {
        "nextRuns" => res(next_runs(&arg_str(&a[0]), arg_f64(&a[1]), arg_i64(&a[2])), |v| json!(v)),
        _ => unknown(),
    }
}
