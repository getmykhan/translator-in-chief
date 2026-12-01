//! Warehouse stock bookkeeping.
use std::collections::BTreeMap;

pub type Stock = BTreeMap<String, i64>;

pub fn available(stock: &Stock, sku: &str) -> i64 {
    stock.get(sku).copied().unwrap_or(0)
}

/// Err("BadQty") or Err("InsufficientStock"); the input map is untouched.
pub fn reserve(stock: &Stock, sku: &str, qty: i64) -> Result<Stock, &'static str> {
    if qty < 1 {
        return Err("BadQty");
    }
    if available(stock, sku) < qty {
        return Err("InsufficientStock");
    }
    let mut out = stock.clone();
    *out.entry(sku.to_owned()).or_insert(0) -= qty;
    Ok(out)
}
