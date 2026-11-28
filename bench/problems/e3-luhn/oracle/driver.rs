use canon::luhn::*;

fn dispatch(req: &J) -> J {
    let s = arg_str(&req["args"][0]);
    match req["fn"].as_str().unwrap_or("") {
        "normalize" => res(normalize(&s), |v| json!(v)),
        "luhn_valid" => res(luhn_valid(&s), |v| json!(v)),
        "card_brand" => res(card_brand(&s), |v| json!(v)),
        _ => unknown(),
    }
}
