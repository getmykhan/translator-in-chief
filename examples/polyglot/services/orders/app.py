"""Orders service: prices an order from the product table, charges it, stores it."""
import argparse
import os
import sqlite3

import requests
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

app = FastAPI()


class NewOrder(BaseModel):
    sku: str
    qty: int


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ["ORDERS_DB"])
    conn.row_factory = sqlite3.Row
    return conn


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/orders")
def create_order(body: NewOrder):
    if not 1 <= body.qty <= 10:
        raise HTTPException(status_code=400, detail="qty must be 1..10")
    with db() as conn:
        product = conn.execute("SELECT price_cents FROM products WHERE sku = ?", (body.sku,)).fetchone()
        if product is None:
            raise HTTPException(status_code=404, detail="unknown sku")
        amount = product["price_cents"] * body.qty
        charge = requests.post(
            os.environ["PAYMENTS_URL"] + "/charges", json={"sku": body.sku, "amount_cents": amount}, timeout=10
        ).json()
        cur = conn.execute(
            "INSERT INTO orders (sku, qty, amount_cents, charge_id) VALUES (?, ?, ?, ?)",
            (body.sku, body.qty, amount, charge["id"]),
        )
        order_id = cur.lastrowid
    return JSONResponse(
        status_code=201,
        content={"id": order_id, "sku": body.sku, "qty": body.qty, "amount_cents": amount, "charge_id": charge["id"]},
    )


@app.get("/orders/{order_id}")
def get_order(order_id: int):
    with db() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="order not found")
    return dict(row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    uvicorn.run(app, host="127.0.0.1", port=parser.parse_args().port, log_level="warning")
