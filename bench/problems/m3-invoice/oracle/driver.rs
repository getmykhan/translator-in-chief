use canon::invoice::*;

fn dispatch(req: &J) -> J {
    let a = &req["args"];
    match req["fn"].as_str().unwrap_or("") {
        "line_total" => res(line_total(arg_i64(&a[0]), &arg_str(&a[1]), &arg_str(&a[2])), |v| json!(v)),
        "invoice_totals" => {
            let lines: Vec<Line> = a[0]
                .as_array()
                .unwrap()
                .iter()
                .map(|l| Line {
                    qty: arg_i64(&l["qty"]),
                    unit_price: arg_str(&l["unit_price"]),
                    discount_pct: l.get("discount_pct").map(arg_str),
                })
                .collect();
            res(invoice_totals(&lines, &arg_str(&a[1])), |t| {
                json!({"subtotal": t.subtotal, "tax": t.tax, "total": t.total, "lines": t.lines})
            })
        }
        _ => unknown(),
    }
}
