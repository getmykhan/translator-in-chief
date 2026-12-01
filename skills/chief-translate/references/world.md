# The world block

A unit with a `world` block runs every case in its own hermetic world. chief builds the world, runs the code against it, then attaches what the code left behind to the answer as `"world"`. Source and target must leave the same rows, files and outbound requests, not only the same return value.

```json
"world": {
  "sqlite": {"env": "ORDERS_DB", "seed": "services/orders/schema.sql"},
  "http":   {"PAYMENTS_URL": "fixtures/payments.json"},
  "files":  {"env": "DATA_DIR", "seed": "fixtures/data"},
  "postgres": {"env": "DATABASE_URL", "seed": "db/schema.sql"},
  "env":    {"TZ": "UTC"}
}
```

Seed paths are relative to the repo root. The seed files, the seed directory's files and the routes files are source-side assets: editing one makes the unit stale (`chief record` again) and enters the impact graph. The routes files are checked when the world starts: each route needs a string `path`, a valid `method` if given, and a response (`json`, `body` or `status`).

## Rule: read connection settings from env

The code must find its database, upstream URLs and data directory in the environment variables the block names, and read them when it runs or at import. A hardcoded path or URL escapes the world and the unit fails or compares nothing. Move the setting into an env var in the source and the target, then name it here.

A unit with a world runs one driver process per case, so code that opens its database at import time sees only its own case. The module coverage check lists the API with case 0's environment for the same reason.

## Rule: cloud SDKs record against an emulator

chief removes `AWS_*`, `AZURE_*`, `GOOGLE_*`, `GCLOUD_*` and `CLOUDSDK_*` from every driver, service, command and workflow run. It also points the SDKs' credential files and metadata lookups at nothing, so a recording cannot reach your real account. Build commands, the canonical test command and `chief capture` keep your full environment.

A unit that imports a cloud SDK (boto3, google.cloud, azure, redis, pymongo, kafka, or their npm and Go equivalents) plans as needs-world with `"env": {"TODO_CLOUD_ENDPOINT": "TODO"}`. Replace it with an emulator running in Docker and dummy keys, for example LocalStack:

```json
"env": {"AWS_ENDPOINT_URL": "http://127.0.0.1:4566", "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test", "AWS_DEFAULT_REGION": "us-east-1"}
```

You can also pass the client in as an argument and keep the SDK out of the unit. chief neither resets nor snapshots the emulator: give each case its own bucket or key prefix, and return what the code wrote when the writes matter.

## Sections

- `sqlite`: chief runs the seed SQL into a fresh `<env>.sqlite` file per case and sets `env` to its path.
- `files`: chief copies the seed dir (optional) to a fresh dir per case and sets `env` to it.
- `postgres`: needs `psql` on PATH and `CHIEF_PG_ADMIN_URL` (for example `postgresql://postgres:pw@127.0.0.1:5432/postgres`, a role that can create databases); without them chief stops and says so. chief builds a template database `chief_tpl_<8 hex of the seed hash>` from the seed with `psql -v ON_ERROR_STOP=1` once and reuses it while the seed is unchanged. Each case gets `chief_<run id>_c<i>` created `TEMPLATE` from it, and `env` is set to its URL (the admin URL with the database name swapped). Case databases are dropped when the run ends, also after a failure (`DROP DATABASE ... WITH (FORCE)` needs Postgres 13 or later). Every seed edit leaves the old `chief_tpl_*` database behind, and a SIGKILLed run can leak `chief_%` databases; clear them with `SELECT format('DROP DATABASE %I WITH (FORCE)', datname) FROM pg_database WHERE datname LIKE 'chief\_%'` and run the statements it returns (`\gexec` in psql). The code under test must connect with the URL in `env`; nothing else may hold a connection to the template. Only schema `public` is snapshotted, and `CHIEF_PG_ADMIN_URL` must be a `postgresql://` URL (keyword connection strings are not supported). Run the Postgres server in Docker, not on the host.
- `http`: each `{ENV_NAME: routes_file}` starts a fake upstream on 127.0.0.1. `ENV_NAME` is set to `http://127.0.0.1:PORT/c{i}`, a prefix unique to the case. The routes file is a JSON list of `{"method", "path", "status", "headers", "json" | "body"}`. `path` is an `fnmatch` glob against the request path (prefix and query removed), and the first match wins. A request no route matches gets status 599 with body `chief: no route for METHOD PATH`, and it is still logged, so the case cannot pass silently.
- `env`: copied into the process environment as is.
- `clock`: an ISO 8601 time. chief freezes wall-clock time there with libfaketime (`FAKETIME`, `FAKETIME_DONT_FAKE_MONOTONIC=1`, `TZ=UTC`, `LD_PRELOAD`). libfaketime reaches only programs that read the time through the C library on Linux: a Go program or a statically linked binary keeps the real time, and macOS strips injected libraries. Pass the time in as an argument instead (see [Determinism](#determinism)); `chief plan` never adds this section. chief finds libfaketime through `CHIEF_LIBFAKETIME` or the standard library paths and stops with a message when it is missing.

## Snapshot shape

Sections with nothing in them are left out.

```json
"world": {
  "sqlite": {"items": {"$table": {"columns": ["id", "name"], "rows": [[1, "a"]]}}},
  "postgres": {"items": {"$table": {"columns": ["id", "name"], "rows": [[1, "a"]]}}},
  "files":  {"out.txt": "text", "blob.bin": {"sha256": "..."}},
  "http":   {"PAYMENTS_URL": [{"method": "POST", "path": "/charges", "query": {}, "body": {"amount": 5}}]}
}
```

- Tables come from every non-`sqlite_` table, and compare as bags unless `compare.ordered_tables`. Blob values are `$bytes`.
- Postgres tables come from every base table in schema `public`, with the same bag comparison. Rows come from `row_to_json`, so text `"007"` stays a string and differs from the number 7, NULL is null, and the empty string stays `""`. JSON numbers read back as floats, so `NUMERIC` loses precision past 15 digits and `1.50` equals `1.5`; cast such columns to text in the schema if the digits matter. Columns come from `information_schema`, so an empty table still lists them.
- Files are text when they decode as UTF-8 and a sha256 otherwise.
- A request body is parsed JSON when the content type contains `json`, and text otherwise. Chunked bodies are decoded; a body that is not valid UTF-8 is logged as `{"$bytes": base64}`. Query values are lists.

## Determinism

`chief record` runs module units twice and fails when any case answers differently, naming up to five. Fix it by passing the clock, randomness or ids in as arguments, or by adding a world.

`chief plan` warns `nondeterministic: clock` when a source reads the current time. Give the function a parameter for that time and generate it like any other input; an `int` spec of epoch seconds works in every language. A default that reads the clock keeps existing callers unchanged. A command takes the time as a command-line argument or an env var in the case. The source and the target then read the same time from the case, on any OS. `--repeat N` overrides the count. Set `CHIEF_KEEP_WORLD=1` to keep the world directories for inspection; every kind then prints `chief: kept world dirs in <path>` to stderr, and command and service units keep their whole temp dir (`in`, `out` and `world`) there.
