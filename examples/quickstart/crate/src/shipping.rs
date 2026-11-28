//! Shipping quotes. Translated from py/shipping.py; `chief gate` holds the two to the same behavior.

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum QuoteError {
    InvalidWeight,
    UnknownSpeed(String),
    InvalidParcelSize,
}

impl QuoteError {
    /// The Python exception class this error stands for.
    pub fn kind(&self) -> &'static str {
        "QuoteError"
    }
}

pub fn quote_cents(weight_grams: i64, speed: &str) -> Result<i64, QuoteError> {
    if weight_grams <= 0 {
        return Err(QuoteError::InvalidWeight);
    }
    let base = match speed {
        "standard" => 499,
        "express" => 1299,
        _ => return Err(QuoteError::UnknownSpeed(speed.to_owned())),
    };
    let over = weight_grams - 1000;
    let extra = if over > 0 { (over + 499) / 500 } else { 0 };
    Ok(base + 85 * extra)
}

pub fn parcels(weight_grams: i64, max_grams: i64) -> Result<Vec<i64>, QuoteError> {
    if max_grams <= 0 {
        return Err(QuoteError::InvalidParcelSize);
    }
    // Python's divmod floors: a negative weight gives no full parcels and a positive remainder.
    let full = weight_grams.div_euclid(max_grams);
    let rest = weight_grams.rem_euclid(max_grams);
    let mut out = vec![max_grams; full.max(0) as usize];
    if rest != 0 {
        out.push(rest);
    }
    Ok(out)
}
