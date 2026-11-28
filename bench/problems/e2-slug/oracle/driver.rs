use canon::slug::*;

fn dispatch(req: &J) -> J {
    let a = &req["args"];
    match req["fn"].as_str().unwrap_or("") {
        "slugify" => ok(json!(slugify(&arg_str(&a[0]), arg_i64(&a[1])))),
        "uniqueSlug" => ok(json!(unique_slug(&arg_str(&a[0]), &arg_strs(&a[1]), arg_i64(&a[2])))),
        _ => unknown(),
    }
}
