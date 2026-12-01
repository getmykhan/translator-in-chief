# Dataframes and batch jobs (PySpark, pandas)

Unit kind: `command` ([kinds.md](../kinds.md)). Input files go in, output tables come out.

## Stays native

Cluster configuration and anything that needs a distributed runtime at scale. The port proves the job's logic on case-sized data.

## Ports

The transformation: columns, aggregates, filters, joins, and the output table.

## Compare options

Tables compare as bags: row order is free, column names and cell values count. Set `compare.ordered_tables` only when the job sorts for a reason. `outputs.tables.NAME` takes `format` (`csv`, `jsonl`, `parquet`) and `header`.

## Packages (Rust)

`python:pyspark` maps to `datafusion`. `python:pandas` maps to `polars`. `python:numpy` maps to `ndarray`.

## Runtime

Spark units run in the image built from `docker/e2e.Dockerfile`. Each Spark case takes about 1.5 s, and `record` runs it twice.

## Traps

| Source behavior | Port must | Note |
|---|---|---|
| `df.write.csv` writes a directory of `part-*` files plus `_SUCCESS` and `.crc` | write one CSV file or a directory of parts | the table path points at the directory; chief reads parts sorted and skips `_SUCCESS`, `*.crc`, dotfiles |
| Parts with different headers | write the same header in every part | a part with another header reads as `chief:unreadable` |
| `coalesce(1)` and `spark.sql.shuffle.partitions=1` | keep one part in the source | stable part layout |
| Header-only input | write a header-only CSV | the table has its columns and zero rows |
| Schema inference | give the source an explicit read schema (`day string, sku string, amount_cents long`) | inference breaks on a header-only file |
| Column order | match the source: `day, revenue_cents, orders` | columns compare in order |
| CSV cells | expect int, then float, else string; empty is null | leading zeros stay strings |
| Hardcoded paths | read `--in` and write `--out` from the template | a fixed path escapes the case |
