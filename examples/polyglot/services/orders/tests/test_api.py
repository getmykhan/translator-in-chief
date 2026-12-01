import os

import requests

BASE = os.environ["API_URL"]


def test_health():
    r = requests.get(f"{BASE}/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True}


def test_create_and_fetch_order():
    r = requests.post(f"{BASE}/orders", json={"sku": "A1", "qty": 3})
    assert r.status_code == 201
    order = r.json()
    assert order["amount_cents"] == 3750
    assert order["charge_id"] == "ch_test"
    got = requests.get(f"{BASE}/orders/{order['id']}")
    assert got.status_code == 200
    assert got.json() == order


def test_rejects_bad_quantity_and_unknown_sku():
    assert requests.post(f"{BASE}/orders", json={"sku": "A1", "qty": 11}).status_code == 400
    assert requests.post(f"{BASE}/orders", json={"sku": "A1", "qty": 0}).json() == {"detail": "qty must be 1..10"}
    r = requests.post(f"{BASE}/orders", json={"sku": "ZZ", "qty": 1})
    assert (r.status_code, r.json()) == (404, {"detail": "unknown sku"})


def test_missing_order():
    r = requests.get(f"{BASE}/orders/999")
    assert (r.status_code, r.json()) == (404, {"detail": "order not found"})
