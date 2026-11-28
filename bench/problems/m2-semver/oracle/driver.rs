use canon::semver::*;

fn dispatch(req: &J) -> J {
    let a = &req["args"];
    match req["fn"].as_str().unwrap_or("") {
        "compare" => res(compare(&arg_str(&a[0]), &arg_str(&a[1])), |v| json!(v)),
        "satisfies" => res(satisfies(&arg_str(&a[0]), &arg_str(&a[1])), |v| json!(v)),
        _ => unknown(),
    }
}
