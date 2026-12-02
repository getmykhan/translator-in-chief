# Unit kinds

Every kind shares three rules:

- `chief plan --apply` writes `TODO` placeholders into `unit.json`. `chief record` refuses while any `TODO` key or value starting with `TODO` is left in `api`, `world`, `run`, `shape`, `outputs`, `sessions` or `requests`, and names where.
- `chief record` also refuses, and writes nothing, when the source cannot run: a command that does not exist (`chief:exec`) or a server that never answers (`chief:startup`).
- `chief verify --impl FILE` works for module units only. For the other kinds, edit `run.target` (or `shape.target`).
- The gate fails a unit whose cases leave a public function, class or route uncovered. When one of them can't be recorded (it returns a live library object, say), propose a skip instead of exempting the file: `chief exempt UNIT::NAME --why "reason"`. It lands under `"skip"` in `unit.json`, keeps the gate red until a person runs `chief exempt UNIT::NAME --approve`, and the gate's pass line names it (`pass: language (61 cases; skips detect_languages)`).
- Placeholders in command templates arrive already shell-quoted. Never wrap them in quotes (`--in {in}`, not `--in "{in}"`). Write literal braces as `{{ }}`; an unknown placeholder such as `${HOME}` stops with an error naming the unit and the template.

## module

Functions and classes called in process. When the plan merges an import cycle, the unit has several source files, and `chief plan --apply` names each api entry's file: `"f": {"args": [...], "file": "py/a.py"}`. chief runs each call against that file and checks coverage for every file. If two of the files export the same name, `--apply` stops and names both: rename one, or write that `unit.json` by hand.

## command

A CLI, batch script or data job (PySpark included). Args, stdin and input files go in; exit code, stdout, output files and output tables come out. Tables compare as bags: row order does not matter, column names and cell values do.

```json
{"kind": "command", "sources": ["jobs/revenue.py"], "target": "dest/src/bin/revenue.rs",
 "run": {"source": "python3 jobs/revenue.py --in {in} --out {out}",
         "target": "cargo run -q --release --manifest-path dest/Cargo.toml --bin revenue -- --in {in} --out {out}",
         "source_cwd": ".", "target_cwd": ".", "timeout": 300},
 "outputs": {"stdout": "text", "files": ["*.txt"],
             "tables": {"daily": {"path": "daily", "format": "csv", "header": true}}},
 "api": {"args": [{"enum": ["--fast", "--slow"]}],
         "files": {"orders.csv": {"table": {"columns": {"id": {"int": [1, 99]}, "amount": {"float": [0, 500]}}, "rows": [0, 20]}}},
         "count": 30}}
```

Templates fill `{in}`, `{out}`, `{work}` and `{root}` (shell-quoted); each case's `args` are quoted and appended. Each case gets fresh `in` and `out` directories under `work`; `files` are written under `in`. The target is built first (canonical language build), then run with `run.target`.

Each arg is converted with `str()` before it is quoted, so `"args": [1, 2]` works. Cases are `{"args": [...], "stdin": "", "files": {"relpath": "text"}, "env": {}}`. Hand-written ones go in `inputs.jsonl`; `api` generates the rest.

Answer: `{"ok": {"exit", "stdout", "files", "tables"}}`. A nonzero exit is still `ok`. A timeout answers `{"err": "chief:timeout"}`, a missing executable `{"err": "chief:exec"}`. A table the program never wrote is `null`, which fails verify.

- `outputs.stdout`: `text` (default), `json`, `jsonl`, `csv` (a table) or `ignore`.
- `outputs.files`: globs relative to `out`; text is kept, binary becomes `{"sha256"}`.
- `outputs.tables`: `format` is `csv`, `jsonl` or `parquet` (needs pyarrow where chief runs). A directory path reads every `part-*` file, sorted, and skips `_SUCCESS`, `*.crc` and dotfiles, so Spark output works as is.
- CSV cells convert to int, then float, else string; empty is null. Leading zeros stay strings. A cell with a trailing newline stays a string.
- Parts of a directory table must share the first part's header (CSV, parquet); a part with another header reads as `{"chief:unreadable": ...}` naming the part. `jsonl` columns are the first object's keys sorted by name, so a port may write keys in any order.
- `world` works as for modules: its env is passed to the process and its snapshot is attached to the answer.

Rule: the command must read its inputs from the paths in the template and write outputs under `{out}`. A hardcoded path escapes the case.

## service

An HTTP server. A case is a session of requests against one fresh server and one fresh world. The answer is the list of responses plus the world snapshot, so a port (a FastAPI app rewritten in axum, say) must answer every session the same way and leave the same rows behind.

```json
{"kind": "service", "sources": ["services/orders/**/*.py"], "target": "dest/src/bin/orders_api.rs",
 "run": {"source": "python3 services/orders/app.py --port {port}",
         "target": "cargo run -q --release --manifest-path dest/Cargo.toml --bin orders_api -- --port {port}",
         "source_cwd": ".", "target_cwd": ".", "ready": "/health", "startup_timeout": 60},
 "api": {"POST /orders": {"json": {"record": {"price": {"float": [0, 100]}, "qty": {"int": [1, 5]}}}},
         "GET /orders/{id}": {"path": {"id": {"int": [1, 5]}}}},
 "random": {"seed": 1, "count": 30, "ops": [1, 6]},
 "world": {"sqlite": {"env": "ORDERS_DB", "seed": "seed.sql"}},
 "compare": {"headers": ["content-type"], "ignore": []}}
```

Routes in `api` are written `"METHOD /path"`; anything else stops with an error naming the route. Sessions are `{"name": str, "requests": [{"method", "path", "query": {}, "headers": {}, "json": any}]}`; use `"body": "text"` instead of `json` for a raw body. Hand-written sessions go in `sessions.jsonl`; a session without a `name` is called `session <index>`, and each hand-written request needs `"route"` (the `api` key it exercises) to count toward the coverage check. `api` generates the rest: each session is `random.ops` requests drawn from the routes, `{param}` filled from `path` specs, `query` and `json` from their specs. Generated requests carry `"route"`, and `chief gate` fails while an `api` route appears in no session.

Per session, chief picks a free port, fills `{port}` in the command, starts it in its own process group, and polls `GET {ready}` every 0.1 s until any HTTP response arrives. It then sends the requests in order (30 s timeout each), kills the process group (SIGTERM, then SIGKILL once the whole group has exited or after 5 s) and snapshots the world. Each target is built first (canonical language build).

Answer: `{"ok": [responses], "world": {...}}`, where a response is `{"status", "headers", "body"}`. Headers are only those named in `compare.headers`, lowercased; the default is `["content-type"]`, and `[]` compares none. The body is parsed JSON when the content type contains `json`, text when it is UTF-8, else `{"$bytes": base64}`. A JSON body that does not parse is `{"chief:unreadable": "json body: ..."}`, which fails verify.

- A server that exits or never answers `ready` makes the session answer `{"err": "chief:startup"}`, and chief prints the stderr tail.
- A request that hits a connection error or timeout answers `{"err": "chief:connection"}`. The session carries on while the process is alive; once it is dead, the remaining requests answer the same.

Rule: the server must take its port from `{port}`, bind `127.0.0.1` (chief connects there; a server listening on "localhost" may bind only `::1`), and keep all state in the world (database, files, upstreams). State kept in memory or at a fixed path leaks across sessions or escapes the snapshot.

## workflow

An orchestration DAG (Airflow first). Chief compares the DAG's shape between source and target: tasks, upstream edges, retries and schedule. Each task's behavior is proven by its own parity unit, named in `tasks`.

```json
{"kind": "workflow", "sources": ["dags/nightly.py"], "target": "dest/src/bin/nightly.rs",
 "shape": {"source": "python3 {chief}/drivers/airflow_shape.py dags/nightly.py",
           "target": "cargo run -q --release --manifest-path dest/Cargo.toml --bin nightly -- --chief-shape",
           "source_cwd": ".", "target_cwd": ".", "timeout": 600},
 "tasks": {"extract": "extract_orders", "revenue": "daily_revenue"},
 "compare": {"ignore": ["ok.dags.*.tasks.*.kind"]}}
```

Each shape command must print the shape as its last stdout line (earlier lines are ignored):

```json
{"dags": {"nightly": {"schedule": "@daily", "tasks": {"extract": {"upstream": [], "retries": 2, "kind": "PythonOperator"}}}}}
```

`dags` holds one or many DAGs. `{chief}` is the plugin root. `drivers/airflow_shape.py FILE` is the source exporter: it loads the file with its directory on `sys.path` (so `airflow` must be importable where chief runs) and uses Airflow's own `DagBag` when it imports and loads without errors (so `with DAG(...):` without `as` and bare `@dag` calls count), and otherwise reads every module-level DAG. Schedule is the first of `schedule_interval`, `schedule` or `timetable.summary` that is set, as a string, else null; the string `"None"` (a null timetable) is exported as null.

The destination exports its shape itself. Give the program a `--chief-shape` flag that prints the JSON above for the DAG it defines and exits without running any task. Use the same task ids, the same upstream ids and the same schedule string as the source.

There is one case, `{"shape": true}`. The answer is `{"ok": shape}` with task keys and upstream lists sorted. Operator class names differ across languages, so `compare.ignore` usually drops `ok.dags.*.tasks.*.kind` (a bare `*` segment matches every key of a dict).

`chief gate` fails when a source task has no entry in `tasks`, or an entry names a unit that does not exist. A mapped unit that fails verify fails the gate on its own. A shape command that exits nonzero or prints no shape (including DAGs that are not objects with a `tasks` object of task objects) stops with an error naming the unit, the side, the command and the stderr tail.

## Capture

Turn the team's own test runs into inputs instead of writing them by hand:

```
chief capture UNIT [--max N] -- COMMAND...
```

Run it from the repo with the command that runs your tests (`chief capture calc -- python3 -m pytest tests/test_calc.py`). Capture only appends inputs; run `chief record UNIT` afterwards to make the cases. It prints `captured N new calls (M duplicates skipped); run \`chief record UNIT\``, skips anything `inputs.jsonl` (module) or `sessions.jsonl` (service) already holds, and adds at most `--max` new entries (default 500). It exits with the command's own exit code when the command fails, and still keeps what it captured.

- **Python modules.** The command runs with a `sitecustomize` on `PYTHONPATH` that wraps the unit's public functions, classes and methods as they are imported. Each outermost call becomes a `{"fn", "args"}` input (keyword calls become positions); each instance becomes a `{"new", "args", "ops"}` scenario, written when the process exits. Calls with arguments the driver cannot encode (a bare `object()`) are skipped. Names that start with `_` and calls made from inside other wrapped calls are not recorded. Your own `sitecustomize`, if any, still runs.
- **Services.** Chief starts the source server with a fresh world, puts a recording proxy in front of it, and runs the command with the proxy's base URL in the environment variable named by `capture.env` in `unit.json`: `{"capture": {"env": "API_URL"}}`. Every request the command makes becomes one request of a single session `{"name": "captured", "requests": [...]}`, in order. Chief stops the server and proxy when the command ends.
- **Other languages** stop with `capture supports python modules and services today; for <lang> add inputs by hand`.

Your tests behave as before: wrapped functions return and raise exactly what the originals do, and a capture failure prints one `chief capture: ...` line to stderr and never reaches your code.
