//! Churn scoring with the trained weights.
use crate::features::normalize;
use std::sync::OnceLock;

static WEIGHTS: OnceLock<([f64; 3], f64)> = OnceLock::new();

fn weights() -> &'static ([f64; 3], f64) {
    WEIGHTS.get_or_init(|| {
        let v: serde_json::Value = serde_json::from_str(include_str!("../../ml/churn/weights.json")).unwrap();
        let w = &v["w"];
        ([w[0].as_f64().unwrap(), w[1].as_f64().unwrap(), w[2].as_f64().unwrap()], v["b"].as_f64().unwrap())
    })
}

pub fn score(tenure_months: i64, monthly_cents: i64, tickets: i64) -> f64 {
    let (w, b) = weights();
    let x = normalize(tenure_months, monthly_cents, tickets);
    let z = x[0] * w[0] + x[1] * w[1] + x[2] * w[2] + b;
    1.0 / (1.0 + (-z).exp())
}

pub fn label(tenure_months: i64, monthly_cents: i64, tickets: i64) -> &'static str {
    if score(tenure_months, monthly_cents, tickets) >= 0.5 { "churn" } else { "stay" }
}
