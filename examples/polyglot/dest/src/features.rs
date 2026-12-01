//! Churn features: three account signals scaled to roughly 0..1.
pub fn normalize(tenure_months: i64, monthly_cents: i64, tickets: i64) -> [f64; 3] {
    [tenure_months as f64 / 60.0, monthly_cents as f64 / 10000.0, tickets.min(10) as f64 / 10.0]
}
