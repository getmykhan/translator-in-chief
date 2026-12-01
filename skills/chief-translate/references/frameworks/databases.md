# Databases (SQLite, Postgres)

Unit kind: `module` or `service`, with a `world` block ([world.md](../world.md)).

## Stays native

Schema migrations, the database server, and ORM models used only to create tables.

## Ports

Queries, transactions, the rows left behind, and error kinds (a unique violation stays an error of its own kind).

## Compare options

- `compare.ordered_tables`: set only when the source sorts and callers rely on it. Tables compare as bags by default.
- `compare.ignore`: generated timestamps and random ids.

## Packages (Rust)

`python:sqlite3` maps to `rusqlite` (feature `bundled`). `python:sqlalchemy`, `npm:@prisma/client` map to `sqlx` (`runtime-tokio`, `postgres`). `python:psycopg`, `python:psycopg2`, `python:asyncpg`, `npm:pg` map to `tokio-postgres`. `npm:mysql2` maps to `sqlx` with `mysql`.

## Prerequisites

SQLite needs nothing. Postgres needs `psql` on PATH and `CHIEF_PG_ADMIN_URL` set; each case gets its own database.

## Traps

| Source behavior | Port must | Note |
|---|---|---|
| `AUTOINCREMENT` ids start at 1 per case | rely on the fresh database | the seed runs fresh for every case |
| The snapshot lists every table | leave untouched tables unchanged | a seeded `products` table must match after an `orders` insert |
| The code opens a hardcoded path | read the path from the env var the world names | else the unit compares nothing |
| Blob values | compare as `$bytes` | |
| Integer cents from float math: JS `Math.round(0.5)` is 1 and `Math.round(-0.5)` is -0; Rust `f64::round` rounds half away from zero | pick the rounding that matches the source | record inputs that land on .5, such as `quote(1, 10, null)` |
