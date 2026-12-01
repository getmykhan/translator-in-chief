//! Nightly pipeline: revenue rollup, then churn scoring. `--chief-shape` prints the DAG and exits.
fn main() {
    if std::env::args().any(|a| a == "--chief-shape") {
        println!(
            "{}",
            serde_json::json!({"dags": {"nightly": {"schedule": "@daily", "tasks": {
                "revenue": {"upstream": [], "retries": 2, "kind": "Task"},
                "score": {"upstream": ["revenue"], "retries": 1, "kind": "Task"}}}}})
        );
        return;
    }
    polyglot_dest::daily_revenue("data/orders.csv", "data/daily").expect("revenue");
    println!("{}", polyglot_dest::churn::score(12, 4500, 2));
}
