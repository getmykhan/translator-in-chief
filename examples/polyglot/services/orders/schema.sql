CREATE TABLE products (sku TEXT PRIMARY KEY, price_cents INTEGER);
INSERT INTO products VALUES ('A1', 1250), ('B2', 899);
CREATE TABLE orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sku TEXT,
  qty INTEGER,
  amount_cents INTEGER,
  charge_id TEXT
);
