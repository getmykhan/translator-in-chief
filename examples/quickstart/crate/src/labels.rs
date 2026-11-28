//! Parcel labels. Translated from ts/labels.ts; `chief gate` holds the two to the same behavior.

/// `${(grams / 1000).toFixed(1)} kg`
pub fn format_kg(grams: f64) -> String {
    format!("{} kg", to_fixed_1(grams / 1000.0))
}

pub fn label_line(name: &str, grams: f64) -> String {
    let clean = name.split(js_space).filter(|w| !w.is_empty()).collect::<Vec<_>>().join(" ").to_uppercase();
    let mut head: String = clean.chars().take(24).collect();
    while head.chars().count() < 24 {
        head.push('.');
    }
    format!("{head} {:>9}", format_kg(grams))
}

/// JavaScript's `\s` and `trim()`. Rust's `char::is_whitespace` differs on two characters:
/// it counts U+0085 (next line) and skips U+FEFF (byte order mark).
fn js_space(c: char) -> bool {
    c == '\u{feff}' || (c.is_whitespace() && c != '\u{85}')
}

/// JavaScript's `Number.prototype.toFixed(1)`. Rust's `{:.1}` agrees except in two places:
/// on an exact tie JS rounds away from zero and Rust to even (0.25 gives "0.3" in JS, "0.2" in Rust),
/// and JS prints -0 as "0.0". An f64 sits exactly on a tie only when its fraction is .25 or .75.
fn to_fixed_1(x: f64) -> String {
    let quarters = x.abs() * 4.0; // exact: scaling by a power of two
    if quarters.fract() == 0.0 && quarters % 2.0 == 1.0 {
        let sign = if x < 0.0 { "-" } else { "" };
        return format!("{sign}{:.1}", x.abs() + 0.05);
    }
    format!("{:.1}", if x == 0.0 { 0.0 } else { x })
}
