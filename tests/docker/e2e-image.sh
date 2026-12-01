#!/bin/sh
# Smoke test for the polyglot e2e image: builds chief-polyglot:dev when missing (or when REBUILD=1), then checks each toolchain.
set -eu
REPO=$(cd "$(dirname "$0")/../.." && pwd)
IMG=chief-polyglot:dev

if [ -n "${REBUILD:-}" ] || ! docker image inspect "$IMG" >/dev/null 2>&1; then
  docker build -q -f "$REPO/docker/e2e.Dockerfile" -t "$IMG" "$REPO" >/dev/null
fi

docker run --rm "$IMG" sh -ec '
  python3 -c "from airflow.models import DagBag"
  python3 -c "
from pyspark.sql import SparkSession
s = SparkSession.builder.master(\"local[1]\").getOrCreate()
n = s.range(3).count()
s.stop()
assert n == 3, n"
  python3 -c "import torch"
  v=$(node --version | sed "s/^v//")
  [ "$(printf "22.18.0\n%s\n" "$v" | sort -V | head -n1)" = "22.18.0" ] || { echo "node $v < 22.18"; exit 1; }
  go version
  cargo --version
  psql --version
  y=$(FAKETIME="@2026-01-01 00:00:00" LD_PRELOAD="$CHIEF_LIBFAKETIME" date -u +%Y)
  [ "$y" = 2026 ] || { echo "faketime gave $y"; exit 1; }
  echo "e2e image ok"
'
