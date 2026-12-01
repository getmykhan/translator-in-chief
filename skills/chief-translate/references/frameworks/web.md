# Web services (FastAPI, Flask, Express)

Unit kind: `service` ([kinds.md](../kinds.md)). A case is a session of requests against one fresh server and one fresh world.

## Stays native

Nothing. The HTTP layer ports whole; the upstream services it calls stay where they are and are faked by the `http` world ([world.md](../world.md)).

## Ports

Routes, validation, status codes, response bodies, headers named in `compare.headers`, and the rows the service leaves behind.

## Compare options

- `compare.headers`: default `["content-type"]`. Add only headers the clients read.
- `compare.ignore`: paths such as `ok[*].body.created_at` for values that differ by design.

## Packages (Rust)

`python:fastapi`, `python:flask`, `python:starlette`, `python:django`, `npm:express`, `npm:fastify`, `npm:koa` map to `axum`. `python:pydantic` and `npm:zod` map to `serde` (feature `derive`). `python:requests`, `python:httpx`, `npm:axios` map to `reqwest`.

## Traps

| Source behavior | Port must | Note |
|---|---|---|
| Pydantic rejects a bad body with 422 and `{"detail": [{"type", "loc", "msg", "input"}]}` (`missing` / "Field required", `int_parsing`, `json_invalid`) | build the same shape in one shared extractor | axum's `Json` answers 400 for bad syntax, 422 `text/plain` for a wrong type or missing field, and 415 for a missing content type; `Path` and `Query` reject with a text body too |
| An unhandled exception answers 500, `text/plain; charset=utf-8`, body `Internal Server Error` | map every error to that response | an axum handler that panics drops the connection |
| `requests.get(..., timeout=10)` | `reqwest` `.timeout(Duration::from_secs(10))` | same timeout as the source |
| Database write after the upstream call | keep the order | no write before the upstream call succeeds |
| 201 needs `JSONResponse(status_code=201)` | return 201 explicitly | FastAPI defaults to 200 |
| Check `qty` before the sku lookup, so 400 beats 404 | keep the check order | |
| Settings read from env at request time | read them the same way | one process per case; `ORDERS_DB`, `PAYMENTS_URL` come from the world |
| Server binds `127.0.0.1` and takes `--port {port}` | do the same | `uvicorn.run(app, host="127.0.0.1", ..., log_level="warning")` |

## Checks

- Captured sessions have no `route`, so they do not count toward coverage. `api` generates the covering sessions. Ids in captured GETs assume a fresh world (id 1 after one POST).
- Record other invalid bodies as hand-written sessions with `"route"` set, so the source answers them.
- The http world answers by method and path, one routes file per unit. A failing upstream cannot be recorded per case; check those error paths by reading the code.
