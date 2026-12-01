//! Storefront pricing. Money is integer cents.
pub fn volume_discount_pct(qty: i64) -> i64 {
    match qty {
        50.. => 15,
        20.. => 10,
        10.. => 5,
        _ => 0,
    }
}

pub struct Quote {
    pub subtotal: i64,
    pub discount: i64,
    pub total: i64,
}

/// Err("RangeError") for an unknown coupon.
pub fn quote(unit_cents: i64, qty: i64, coupon: Option<&str>) -> Result<Quote, &'static str> {
    if coupon.is_some_and(|c| c != "SAVE5") {
        return Err("RangeError");
    }
    let subtotal = unit_cents * qty;
    // JS Math.round rounds half up (floor(x + 0.5)); f64::round rounds half away from zero.
    let pct = ((subtotal * volume_discount_pct(qty)) as f64 / 100.0 + 0.5).floor() as i64;
    let discount = pct + if coupon == Some("SAVE5") { 500 } else { 0 };
    Ok(Quote { subtotal, discount, total: (subtotal - discount).max(0) })
}
