#!/bin/sh
# examples/polyglot, end to end in Docker. Host needs only sh, docker.
#   recorded: the plan reads six teams' code into the right kinds, and every unit has recorded cases
#   gate: chief gate passes: sources re-run, every unit replays against the Rust crate, cargo test
#   mutate: one change per kind in a fresh copy of the example; gate must fail on exactly the units
#           `chief impact --names FILE` lists, and on the units the table below expects
# Needs the chief-polyglot:dev image (already built).
# Cargo: named volume chief-polyglot-cache holds CARGO_TARGET_DIR (/cache/target) and CARGO_HOME (/cache/cargo,
# registry only; the image keeps its cargo binaries in /usr/local/cargo/bin). Removed on exit.
set -eu
REPO=$(cd "$(dirname "$0")/../.." && pwd)
IMG=chief-polyglot:dev
STAGE=${1:-all}
NAME=chief-polyglot-$$
CACHE=chief-polyglot-cache
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; docker volume rm "$CACHE" >/dev/null 2>&1 || true; }
trap cleanup EXIT

chief() {
  docker run --rm --init --name "$NAME" -e PYTHONDONTWRITEBYTECODE=1 -v "$REPO":/repo:ro -w /repo/examples/polyglot \
    "$IMG" python3 /repo/bin/chief "$@"
}

# Writable repo (cargo test and the sources write scratch files), cache volume for cargo.
chief_rw() {
  docker run --rm --init --name "$NAME" -e PYTHONDONTWRITEBYTECODE=1 -v "$REPO":/repo -v "$CACHE":/cache \
    -e CARGO_TARGET_DIR=/cache/target -e CARGO_HOME=/cache/cargo -w /repo/examples/polyglot \
    "$IMG" python3 /repo/bin/chief "$@"
}

gate() {
  echo "== gate: sources re-run, every unit replays, cargo test"
  OUT=$(chief_rw gate 2>&1) && RC=0 || RC=$?
  echo "$OUT"
  [ "$RC" -eq 0 ] || { echo "chief gate exited $RC"; return 1; }
  for U in orders-app pricing inventory daily_revenue nightly churn-features churn-predict; do
    echo "$OUT" | grep -q "pass: $U" || { echo "no 'pass: $U' line"; return 1; }
  done
  echo "$OUT" | grep -q "chief gate: pass" || { echo "no 'chief gate: pass' line"; return 1; }
}

recorded() {
  echo "== plan: kinds and edges (chief plan in a throwaway copy, so detection runs fresh)"
  docker run --rm -i -e PYTHONDONTWRITEBYTECODE=1 -v "$REPO":/repo:ro "$IMG" sh -c '
    set -eu
    cp -a /repo/examples/polyglot /work && cd /work
    python3 /repo/bin/chief plan
    python3 - <<"PY"
import json

units = {u["name"]: u for u in json.load(open(".chief/plan.json"))["units"]}
by_file = {f: u for u in units.values() for f in u["files"]}
want = {"services/orders/app.py": "service", "web/pricing.ts": "module", "inventory/inventory.go": "module",
        "jobs/daily_revenue.py": "command", "dags/nightly.py": "workflow", "ml/churn/features.py": "module",
        "ml/churn/predict.py": "module"}
for f, k in want.items():
    got = by_file[f]["kind"]
    assert got == k, f"{f}: want {k}, plan says {got}"
train = by_file["ml/churn/train.py"]
assert train["status"] == "exempt", "train.py: want exempt, plan says " + train["status"]
predict, features = by_file["ml/churn/predict.py"], by_file["ml/churn/features.py"]
assert features["name"] in predict["deps"], "predict deps lack the features unit"
print("plan: kinds and the predict -> features edge ok")
PY
  '
  echo "== status: every unit waits on its target and nothing else"
  OUT=$(chief status || true)
  echo "$OUT"
  echo "$OUT" | grep -q "changed since" && { echo "a unit is stale"; return 1; }
  echo "$OUT" | grep -q "no recorded cases" && { echo "a unit has no cases"; return 1; }
  echo "$OUT" | grep -q "problem" && { echo "status reports a problem"; return 1; }
  echo "$OUT" | grep -q "progress: 7/7 units migrated" || { echo "want 'progress: 7/7 units migrated'"; return 1; }
}

# One mutation in a throwaway copy of the example (the worktree is never touched); cargo reuses the cache volume.
# $1 file, $2 shell command that edits it, $3 expected failing units (plan names, space separated).
mut() {
  FILE=$1 CMD=$2 WANT=$3
  OUT=$(docker run --rm --init --name "$NAME" -e PYTHONDONTWRITEBYTECODE=1 -v "$REPO":/repo:ro -v "$CACHE":/cache \
    -e CARGO_TARGET_DIR=/cache/target -e CARGO_HOME=/cache/cargo -e FILE="$FILE" -e CMD="$CMD" "$IMG" sh -c '
      set -eu
      cp -a /repo/examples/polyglot /work && cd /work
      before=$(cksum < "$FILE")
      sh -c "$CMD"
      [ "$before" != "$(cksum < "$FILE")" ] || { echo "MUTATION-NOOP"; exit 0; }
      rc=0; python3 /repo/bin/chief gate >gate.log 2>&1 || rc=$?
      echo "GATE-RC $rc"
      sed -n "s/^  FAIL \([A-Za-z0-9_-]*\):.*/FAILED \1/p" gate.log
      python3 /repo/bin/chief impact --names "$FILE" | sed "s/^/IMPACT /"
      [ "$rc" -eq 1 ] || tail -40 gate.log
    ' 2>&1) || { echo "$OUT"; return 1; }
  echo "$OUT" | grep -q MUTATION-NOOP && { echo "$FILE: mutation changed nothing"; return 1; }
  echo "$OUT" | grep -q "^GATE-RC 1$" || { echo "$OUT"; echo "$FILE: gate did not exit 1"; return 1; }
  FAILED=$(echo "$OUT" | sed -n "s/^FAILED //p" | sort -u | tr "\n" " " | sed "s/ $//")
  IMPACT=$(echo "$OUT" | sed -n "s/^IMPACT //p" | sort | tr "\n" " " | sed "s/ $//")
  WANT=$(echo "$WANT" | tr " " "\n" | sort | tr "\n" " " | sed "s/ $//")
  [ "$FAILED" = "$WANT" ] || { echo "$OUT"; echo "$FILE: gate failed [$FAILED], want [$WANT]"; return 1; }
  [ "$FAILED" = "$IMPACT" ] || { echo "$OUT"; echo "$FILE: gate failed [$FAILED], chief impact says [$IMPACT]"; return 1; }
  echo "mutate ok: $FILE -> $FAILED"
}

# Table labels -> plan names: orders=orders-app, pricing, inventory, daily revenue=daily_revenue, nightly,
# features=churn-features, predict=churn-predict.
mutate() {
  echo "== mutate: each change fails the gate on exactly the units chief impact names"
  ROW=${MUTATE_ROW:-}
  want_row() { [ -z "$ROW" ] || [ "$ROW" = "$1" ]; }
  want_row 1 && mut services/orders/app.py "sed -i 's/\"amount_cents\": amount}/\"amount_cents\": amount + 1}/' services/orders/app.py" orders-app
  want_row 2 && mut web/pricing.ts "sed -i 's/qty >= 20) return 10;/qty >= 20) return 11;/' web/pricing.ts" pricing
  want_row 3 && mut inventory/inventory.go "sed -i '12s/return stock\[sku\]/return stock[sku] - 1/' inventory/inventory.go" inventory
  want_row 4 && mut jobs/daily_revenue.py "sed -i 's/F.count(\"\*\")/F.countDistinct(\"sku\")/' jobs/daily_revenue.py" daily_revenue
  want_row 5 && mut dags/nightly.py "sed -i '16s/retries=2/retries=3/' dags/nightly.py" nightly
  want_row 6 && mut ml/churn/features.py "sed -i 's|tenure_months / 60|tenure_months / 48|' ml/churn/features.py" "churn-features churn-predict"
  want_row 7 && mut ml/churn/weights.json "python3 -c \"import json;p='ml/churn/weights.json';d=json.load(open(p));d['b']+=0.25;json.dump(d,open(p,'w'))\"" churn-predict
  return 0
}

case "$STAGE" in
  recorded) recorded ;;
  gate) gate ;;
  mutate) mutate ;;
  all) recorded; gate; mutate ;;
  *) echo "usage: polyglot.sh recorded|gate|mutate|all"; exit 2 ;;
esac
echo "polyglot.sh $STAGE: PASS"
