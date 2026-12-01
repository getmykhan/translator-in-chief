//! Orders service: prices an order from the product table, charges it, stores it.
use axum::{
    extract::Path,
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::get,
    Json, Router,
};
use rusqlite::{Connection, OptionalExtension};
use serde::Deserialize;
use serde_json::{json, Value};
use std::time::Duration;

type Reply = (StatusCode, Json<Value>);

#[derive(Deserialize)]
struct NewOrder {
    sku: String,
    qty: i64,
}

fn db() -> Result<Connection, ()> {
    Connection::open(std::env::var("ORDERS_DB").map_err(|_| ())?).map_err(|_| ())
}

fn detail(status: StatusCode, msg: &str) -> Reply {
    (status, Json(json!({ "detail": msg })))
}

/// What uvicorn answers for an unhandled exception in a handler.
fn server_error() -> Response {
    (StatusCode::INTERNAL_SERVER_ERROR, [("content-type", "text/plain; charset=utf-8")], "Internal Server Error")
        .into_response()
}

async fn create_order(Json(body): Json<NewOrder>) -> Response {
    run_create(body).await.map(IntoResponse::into_response).unwrap_or_else(|_| server_error())
}

async fn run_create(body: NewOrder) -> Result<Reply, ()> {
    if !(1..=10).contains(&body.qty) {
        return Ok(detail(StatusCode::BAD_REQUEST, "qty must be 1..10"));
    }
    let conn = db()?;
    let price: Option<i64> = conn
        .query_row("SELECT price_cents FROM products WHERE sku = ?", [&body.sku], |r| r.get(0))
        .optional()
        .map_err(|_| ())?;
    let Some(price) = price else { return Ok(detail(StatusCode::NOT_FOUND, "unknown sku")) };
    let amount = price * body.qty;
    let client = reqwest::Client::builder().timeout(Duration::from_secs(10)).build().map_err(|_| ())?;
    let charge: Value = client
        .post(format!("{}/charges", std::env::var("PAYMENTS_URL").map_err(|_| ())?))
        .json(&json!({"sku": body.sku, "amount_cents": amount}))
        .send()
        .await
        .map_err(|_| ())?
        .json()
        .await
        .map_err(|_| ())?;
    // No INSERT before a good charge; a reply without a string id is the source's KeyError/TypeError.
    let charge_id = charge["id"].as_str().ok_or(())?;
    conn.execute(
        "INSERT INTO orders (sku, qty, amount_cents, charge_id) VALUES (?, ?, ?, ?)",
        (&body.sku, body.qty, amount, charge_id),
    )
    .map_err(|_| ())?;
    let id = conn.last_insert_rowid();
    Ok((
        StatusCode::CREATED,
        Json(json!({"id": id, "sku": body.sku, "qty": body.qty, "amount_cents": amount, "charge_id": charge_id})),
    ))
}

async fn get_order(Path(id): Path<i64>) -> Response {
    run_get(id).map(IntoResponse::into_response).unwrap_or_else(|_| server_error())
}

fn run_get(id: i64) -> Result<Reply, ()> {
    let row = db()?
        .query_row("SELECT id, sku, qty, amount_cents, charge_id FROM orders WHERE id = ?", [id], |r| {
            Ok(json!({"id": r.get::<_, i64>(0)?, "sku": r.get::<_, String>(1)?, "qty": r.get::<_, i64>(2)?,
                      "amount_cents": r.get::<_, i64>(3)?, "charge_id": r.get::<_, String>(4)?}))
        })
        .optional()
        .map_err(|_| ())?;
    Ok(match row {
        Some(v) => (StatusCode::OK, Json(v)),
        None => detail(StatusCode::NOT_FOUND, "order not found"),
    })
}

#[tokio::main]
async fn main() {
    let args: Vec<String> = std::env::args().collect();
    let port: u16 = args[args.iter().position(|a| a == "--port").expect("--port") + 1].parse().unwrap();
    let app = Router::new()
        .route("/health", get(|| async { Json(json!({"ok": true})) }))
        .route("/orders", axum::routing::post(create_order))
        .route("/orders/{id}", get(get_order));
    let listener = tokio::net::TcpListener::bind(("127.0.0.1", port)).await.unwrap();
    axum::serve(listener, app).await.unwrap();
}
