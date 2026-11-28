use canon::bucket::*;

fn dispatch(req: &J) -> J {
    let a = &req["args"];
    let mut b = match TokenBucket::new(arg_f64(&a[0]), arg_f64(&a[1])) {
        Ok(b) => b,
        Err(e) => return json!({ "err": e }),
    };
    let mut steps = Vec::new();
    for op in req["ops"].as_array().unwrap() {
        let x = &op[1];
        steps.push(match op[0].as_str().unwrap() {
            "try_take" => res(b.try_take(arg_f64(&x[0]), arg_f64(&x[1])), |v| json!(v)),
            "available" => res(b.available(arg_f64(&x[0])), num_f64),
            "wait_time" => res(b.wait_time(arg_f64(&x[0]), arg_f64(&x[1])), num_f64),
            _ => unknown(),
        });
    }
    ok(J::Array(steps))
}
