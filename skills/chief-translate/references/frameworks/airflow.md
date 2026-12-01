# Airflow DAGs

Unit kind: `workflow` ([kinds.md](../kinds.md)). Chief compares the DAG's shape. Each task's behavior is proven by its own unit, named in `tasks`.

## Stays native

The scheduler, operators' runtime and connections. The port is a binary that prints the DAG's shape.

## Ports

Task ids, upstream edges, retries, and the schedule string, plus one parity unit for each task's work.

## Compare options

`compare.ignore: ["ok.dags.*.tasks.*.kind"]`. Operator class names differ by language: the source reports `BashOperator`, and `nightly.rs` reports `Task`.

## Packages (Rust)

`python:airflow` has a note and no crate: port the shape and the tasks.

## Runtime

The source exporter `drivers/airflow_shape.py` needs `airflow` importable where chief runs: use the image built from `docker/e2e.Dockerfile`.

## Traps

| Source behavior | Port must | Note |
|---|---|---|
| Task ids and `>>` edges | print the same ids and sorted upstream lists | the shape sorts them |
| `schedule="@daily"` | print `"@daily"` | exported as a string; the timetable `"None"` exports as null |
| The DAG imports nothing from the repo | list the units its tasks run in `tasks` | the plan finds no edge to those units |
| `--chief-shape` | print the JSON as the last stdout line | earlier lines are ignored |
| The workflow has one case | accept the "cannot catch a wrong translation" warning | expected for this kind |
