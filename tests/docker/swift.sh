#!/bin/bash
# Swift as destination, end to end in Docker. Host needs only sh, docker, mktemp, cp, rm, sed, cat.
#   shipping: Python source -> Swift port, replayed through the Swift driver
# Pulls swift:6.0 if missing and removes it afterwards only if this script pulled it.
# CHIEF_KEEP_IMAGE=1 skips the removal while you iterate.
# SwiftPM builds the package inside the container; the first run is slow.
set -eu
REPO=$(cd "$(dirname "$0")/../.." && pwd)
FIX=$REPO/tests/docker/fixtures/swift
IMG=swift:6.0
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

# shipping repo: the quickstart's Python and recorded cases, retargeted at the Swift port
mkdir "$TMP/ship"
cp -R "$REPO/examples/quickstart/.chief" "$REPO/examples/quickstart/py" "$TMP/ship/"
cp -R "$FIX/canon" "$TMP/ship/swift"
cat > "$TMP/ship/.chief/config.json" <<'JSON'
{"version": 1, "canonical": "swift", "sources": ["py"], "exempt": {}, "people": {},
 "languages": {"swift": {"ext": [".swift"], "cwd": "swift",
   "build": "swift build -q",
   "driver": "\"$(swift build -q --package-path {cwd} --show-bin-path)/chief-driver\" {unit}"}}}
JSON
sed -i.bak 's#crate/src/shipping.rs#swift/Sources/Shipping/Shipping.swift#' "$TMP/ship/.chief/units/shipping/unit.json"
rm "$TMP/ship/.chief/units/shipping/unit.json.bak"

# protocol edges: garbage line, unknown function, a source error, a tagged big int
cat > "$TMP/edges.jsonl" <<'EOF'
not json
{"fn": "nope", "args": []}
{"fn": "quote_cents", "args": [0, "standard"]}
{"fn": "parcels", "args": [{"$int": "9007199254740993"}, 9007199254740993]}
EOF

# python3 is not in the swift image; chief itself is stdlib Python
if docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "$REPO":/chief:ro -v "$TMP":/w -w /w "$IMG" sh -c '
  set -e
  apt-get update -qq >/dev/null && apt-get install -y -qq --no-install-recommends python3 >/dev/null
  echo "== shipping: Python source, Swift destination"
  cd /w/ship && python3 /chief/bin/chief verify shipping
  echo "== protocol edges"
  cd /w/ship/swift && swift run -q chief-driver shipping < /w/edges.jsonl > /w/edges.out
  cat /w/edges.out
  for want in chief:protocol chief:missing:nope QuoteError elapsed_ns; do grep -q "$want" /w/edges.out; done
'; then
  echo "swift.sh: PASS"
else
  echo "swift.sh: FAIL"
  exit 1
fi
