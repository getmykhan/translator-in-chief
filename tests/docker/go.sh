#!/bin/bash
# Go as source and as destination, end to end in Docker. Host needs only sh, docker, mktemp, cp, rm, sed, cat.
#   shipping: Python source -> Go port, replayed through the Go driver (Go is the destination)
#   inventory: recorded from Go through the Go driver, replayed against a Python translation (Go is the source)
# Pulls golang:1.23-bookworm if missing and removes it afterwards only if this script pulled it.
# CHIEF_KEEP_IMAGE=1 skips the removal while you iterate.
set -eu
REPO=$(cd "$(dirname "$0")/../.." && pwd)
FIX=$REPO/tests/docker/fixtures/go
IMG=golang:1.23-bookworm
TMP=$(mktemp -d)
pulled=0
cleanup() {
  if [ "$pulled" = 1 ] && [ -z "${CHIEF_KEEP_IMAGE:-}" ]; then docker rmi "$IMG" >/dev/null 2>&1 || true; fi
  rm -rf "$TMP" || true  # root-owned files from a container must not stop the image removal above
}
trap cleanup EXIT

if ! docker image inspect "$IMG" >/dev/null 2>&1; then
  pulled=1
  docker pull -q "$IMG" >/dev/null
fi

# shipping repo: the quickstart's Python and recorded cases, retargeted at the Go port
mkdir "$TMP/ship"
cp -R "$REPO/examples/quickstart/.chief" "$REPO/examples/quickstart/py" "$TMP/ship/"
cp -R "$FIX/canon" "$TMP/ship/go"
cat > "$TMP/ship/.chief/config.json" <<'EOF'
{"version": 1, "canonical": "go", "sources": ["py"], "exempt": {}, "people": {},
 "languages": {"go": {"cwd": "go"}}}
EOF
sed -i.bak 's#crate/src/shipping.rs#go/shipping/shipping.go#' "$TMP/ship/.chief/units/shipping/unit.json"
rm "$TMP/ship/.chief/units/shipping/unit.json.bak"

# inventory repo: Go source, Python translation
mkdir -p "$TMP/inv/.chief/units/inventory"
cp -R "$FIX/inventory" "$TMP/inv/go"
mv "$TMP/inv/go/py" "$TMP/inv/py"
cat > "$TMP/inv/.chief/config.json" <<'EOF'
{"version": 1, "canonical": "python", "sources": ["go"], "exempt": {}, "people": {},
 "languages": {"go": {"cwd": "go"}}}
EOF
cat > "$TMP/inv/.chief/units/inventory/unit.json" <<'EOF'
{"source": "go/inventory/inventory.go", "target": "py/inventory.py",
 "api": {
  "pack": {"args": [{"int": [-20, 200]}, {"int": [-2, 30]}]},
  "reorder": {"args": [{"int": [-20, 200]}, {"int": [-20, 200]}, {"int": [-2, 30]}]},
  "double_big": {"args": [{"int": [-20, 200]}]},
  "stock": {"args": [{"str": {"chars": "alnum", "max": 6}}, {"int": [-5, 50]}]},
  "open_bin": {"args": [{"int": [-2, 50]}], "methods": {"add": [{"int": [-5, 30]}], "level": []}, "ops": [1, 6]},
  "Bin": {"new": [{"int": [-2, 50]}],
          "methods": {"add": [{"int": [-5, 30]}], "remove": [{"int": [-5, 30]}], "level": []},
          "ops": [1, 12]}},
 "random": {"seed": 1, "count": 200}}
EOF
cat > "$TMP/inv/.chief/units/inventory/inputs.jsonl" <<'EOF'
{"fn": "pack", "args": [0, 3]}
{"fn": "pack", "args": [-5, 3]}
{"fn": "pack", "args": [7, 0]}
{"fn": "reorder", "args": [5, 5, 4]}
{"fn": "double_big", "args": [{"$int": "9007199254740993"}]}
{"fn": "double_big", "args": [{"$int": "-9007199254740993"}]}
{"fn": "double_big", "args": [{"$int": "4611686018427387903"}]}
{"fn": "double_big", "args": [{"$int": "4611686018427387904"}]}
{"fn": "double_big", "args": [{"$int": "-4611686018427387904"}]}
{"fn": "double_big", "args": [{"$int": "-4611686018427387905"}]}
{"fn": "stock", "args": ["ab1", 3]}
{"fn": "open_bin", "args": [0], "ops": [["add", [1]]]}
{"new": "Bin", "args": [10], "ops": [["add", [3]], ["split", []], ["add", [4], 2], ["level", [], 2], ["level", []]]}
{"fn": "open_bin", "args": [6], "ops": [["split", []], ["add", [6], 1], ["add", [1], 1], ["level", []]]}
EOF

# python3 is not in the golang image; chief itself is stdlib Python
if docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "$REPO":/chief:ro -v "$TMP":/w -w /w "$IMG" sh -c '
  set -e
  apt-get update -qq >/dev/null && apt-get install -y -qq --no-install-recommends python3 >/dev/null
  echo "== shipping: Python source, Go destination"
  cd /w/ship && python3 /chief/bin/chief verify shipping
  echo "== inventory: Go source, Python destination"
  cd /w/inv/go && CHIEF_MODE=list go run ./cmd/chief_driver | grep -q "\"Bin\"" && echo "list mode: ok"
  cd /w/inv && python3 /chief/bin/chief record inventory | tee /w/record.out
  if grep -q "no cases for" /w/record.out; then echo "record warned: no cases for some API"; exit 1; fi
  grep -q 18014398509481986 /w/inv/.chief/units/inventory/cases.jsonl || { echo "no doubled big int recorded"; exit 1; }
  grep -qF "{\"ok\": {\"qty\": 3, \"sku\": \"ab1\"}}" /w/inv/.chief/units/inventory/cases.jsonl \
    || { echo "struct fields not recorded"; exit 1; }
  grep -qF "{\"ok\": {\"\$obj\": true}}, {\"ok\": 4}, {\"ok\": 4}, {\"ok\": 3}" /w/inv/.chief/units/inventory/cases.jsonl \
    || { echo "steps on a step result not recorded"; exit 1; }
  python3 /chief/bin/chief verify inventory
'; then
  echo "go.sh: PASS"
else
  echo "go.sh: FAIL"
  exit 1
fi
