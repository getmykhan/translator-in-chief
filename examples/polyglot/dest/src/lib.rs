pub mod churn;
pub mod features;
pub mod inventory;
pub mod pricing;

use std::collections::BTreeMap;
use std::fs;

/// Daily revenue: one row per day with the summed cents and the order count. Reads `day,sku,amount_cents`.
pub fn daily_revenue(src: &str, out: &str) -> std::io::Result<()> {
    let text = fs::read_to_string(src)?;
    let mut days: BTreeMap<&str, (i64, i64)> = BTreeMap::new();
    for line in text.lines().skip(1).filter(|l| !l.is_empty()) {
        let f: Vec<&str> = line.split(',').collect();
        let e = days.entry(f[0]).or_default();
        e.0 += f[2].parse::<i64>().unwrap_or(0);
        e.1 += 1;
    }
    let mut csv = String::from("day,revenue_cents,orders\n");
    for (d, (rev, n)) in days {
        csv.push_str(&format!("{d},{rev},{n}\n"));
    }
    fs::create_dir_all(out)?;
    fs::write(format!("{out}/part-00000.csv"), csv)
}
