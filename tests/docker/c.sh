#!/bin/bash
# C as source, end to end in Docker. Host needs only sh, docker, mktemp, cp, rm, sed, cat.
#   codec: chief_json.h round-trips NUL, accents, emoji, nesting and large ints, and compiles as C++17
#   inventory-style: recorded from C through the C driver, replayed against a Python translation
# Pulls gcc:14 if missing and removes it afterwards only if this script pulled it.
# CHIEF_KEEP_IMAGE=1 skips the removal while you iterate.
set -eu
REPO=$(cd "$(dirname "$0")/../.." && pwd)
FIX=$REPO/tests/docker/fixtures/c
IMG=gcc:14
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

# the codec round-trip test, a C program that is also valid C++
cat > "$TMP/codec_test.c" <<'EOF'
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "chief_json.h"

static int failures;
#define CHECK(cond) do { if (!(cond)) { printf("FAIL line %d: %s\n", __LINE__, #cond); failures++; } } while (0)

/* parse text, write it back, and return the written bytes (malloc'd) */
static char *rewrite(const char *text, size_t len, cj_value **out) {
    const char *err = NULL;
    cj_value *v = cj_parse(text, len, &err);
    char *buf = NULL;
    size_t size = 0;
    FILE *f;
    if (!v) { printf("FAIL parse: %s (%.40s)\n", err, text); failures++; return NULL; }
    f = open_memstream(&buf, &size);
    cj_write(f, v);
    fclose(f);
    if (out) *out = v; else cj_free(v);
    return buf;
}

static void same(const char *json) { /* compact JSON in, identical bytes out */
    char *w = rewrite(json, strlen(json), NULL);
    if (w && strcmp(w, json)) { printf("FAIL round trip:\n  in  %s\n  out %s\n", json, w); failures++; }
    free(w);
}

static void rejects(const char *json) {
    const char *err = NULL;
    cj_value *v = cj_parse(json, strlen(json), &err);
    if (v || !err) { printf("FAIL accepted bad input: %.40s\n", json); failures++; }
    cj_free(v);
}

int main(void) {
    cj_value *v;
    char *w;
    const char nul[] = "\"a\\u0000b\"";
    size_t i;

    /* NUL inside a string keeps its length */
    w = rewrite(nul, sizeof nul - 1, &v);
    CHECK(v->type == CJ_STRING && v->len == 3 && v->s[0] == 'a' && v->s[1] == '\0' && v->s[2] == 'b');
    CHECK(w && strcmp(w, nul) == 0);
    free(w); cj_free(v);

    /* accents and emoji: raw UTF-8 and escapes parse to the same bytes; output is raw UTF-8 */
    w = rewrite("\"\\u00e9\\ud83d\\ude00\"", 20, &v);
    CHECK(v->len == 6 && memcmp(v->s, "\xC3\xA9\xF0\x9F\x98\x80", 6) == 0);
    CHECK(w && strcmp(w, "\"\xC3\xA9\xF0\x9F\x98\x80\"") == 0);
    free(w); cj_free(v);
    same("\"\xC3\xA9 \xF0\x9F\x98\x80 caf\xC3\xA9\"");
    same("\"tab\\t nl\\n quote\\\" back\\\\ bell\\u0007 del\x7f\"");

    /* nesting, objects, literals */
    same("[[1,[2,[]]],{\"a\":{\"b\":[true,false,null]},\"\xC3\xA9\":\"\"},{}]");
    w = rewrite(" { \"k\" : [ 1 , 2 ] } ", 21, &v);
    CHECK(cj_get(v, "k") && cj_get(v, "k")->n == 2 && !cj_get(v, "missing"));
    free(w); cj_free(v);

    /* integers: long long extremes and 2^53+1 stay exact */
    same("[9223372036854775807,-9223372036854775808,9007199254740993,-9007199254740993,0,-1]");
    w = rewrite("[9223372036854775807,-9223372036854775808,9007199254740993]", 59, &v);
    CHECK(v->items[0]->type == CJ_INT && v->items[0]->i == 9223372036854775807LL);
    CHECK(v->items[1]->type == CJ_INT && v->items[1]->i == (-9223372036854775807LL - 1));
    CHECK(v->items[2]->type == CJ_INT && v->items[2]->i == 9007199254740993LL);
    free(w); cj_free(v);

    /* beyond long long: parses as double, no overflow */
    w = rewrite("[9223372036854775808,-9223372036854775809,18446744073709551616]", 63, &v);
    for (i = 0; i < 3; i++) CHECK(v->items[i]->type == CJ_DOUBLE);
    CHECK(v->items[0]->d == 9223372036854775808.0 && v->items[2]->d == 18446744073709551616.0);
    free(w); cj_free(v);

    /* doubles round-trip, and 2.0 stays a float */
    same("[0.1,2.0,-0.5,1.5]");
    w = rewrite("[1e3,2.5E-3]", 12, &v);
    CHECK(v->items[0]->type == CJ_DOUBLE && v->items[0]->d == 1000.0 && v->items[1]->d == 0.0025);
    free(w); cj_free(v);

    /* a value built in code writes the same way */
    v = cj_object();
    cj_set(v, "ok", cj_str("x\0y", 3));
    cj_push(cj_set(v, "list", cj_array()), cj_double(0.5));
    { char *buf = NULL; size_t size = 0; FILE *f = open_memstream(&buf, &size);
      cj_write(f, v); fclose(f);
      CHECK(strcmp(buf, "{\"ok\":\"x\\u0000y\",\"list\":[0.5]}") == 0);
      free(buf); }
    cj_free(v);

    /* malformed input is rejected with a message, never a crash */
    rejects("\"abc");           /* truncated string */
    rejects("\"\\q\"");         /* bad escape */
    rejects("\"\\u12\"");       /* short \u escape */
    rejects("\"\\ud83d\"");     /* lone high surrogate */
    rejects("\"\\ude00\"");     /* lone low surrogate */
    rejects("\"a\nb\"");        /* raw control character */
    rejects("\"\\");            /* backslash at the very end */
    rejects("[1,2");
    rejects("{\"a\":1,}");
    rejects("{\"a\" 1}");
    rejects("{1:2}");
    rejects("tru");
    rejects("01");
    rejects("1.");
    rejects("-");
    rejects("[1] x");
    rejects("");
    { char *deep = (char *)malloc(100001); memset(deep, '[', 100000); deep[100000] = '\0';
      rejects(deep); free(deep); }

    if (failures) { printf("codec_test: %d failure(s)\n", failures); return 1; }
    printf("codec_test: ok\n");
    return 0;
}
EOF

# repo to record from: C source, Python translation
mkdir -p "$TMP/rec/.chief/units/luhn" "$TMP/rec/.chief/units/prims" "$TMP/rec/c" "$TMP/rec/py"
cp "$FIX/luhn.h" "$FIX/luhn.c" "$FIX/prims.h" "$FIX/prims.c" "$FIX/chief_driver.c" "$REPO/drivers/c/chief_json.h" "$TMP/rec/c/"
cp "$FIX/py/luhn.py" "$FIX/py/prims.py" "$TMP/rec/py/"
cat > "$TMP/rec/.chief/config.json" <<'EOF'
{"version": 1, "canonical": "python", "sources": ["c"], "exempt": {"c/chief_driver.c": {"why": "chief driver", "approved_by": "Dana", "approved_on": "2026-11-30"}}, "people": {},
 "languages": {"c": {"ext": [".c"], "cwd": "c",
   "build": "gcc -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=undefined -g -o chief_driver chief_driver.c luhn.c prims.c",
   "driver": "{cwd}/chief_driver {unit}"}}}
EOF
cat > "$TMP/rec/.chief/units/luhn/unit.json" <<'EOF'
{"source": "c/luhn.c", "target": "py/luhn.py",
 "api": {
  "luhn_valid": {"args": [{"str": {"chars": "00112233445566778899  --abcé", "max": 24}}]},
  "checksum": {"args": [{"str": {"chars": "00112233445566778899  --abcé", "max": 24}}]},
  "digits_value": {"args": [{"str": {"chars": "00112233445566778899  --abcé", "max": 24}}]}},
 "random": {"seed": 1, "count": 200}}
EOF
cat > "$TMP/rec/.chief/units/luhn/inputs.jsonl" <<'EOF'
{"fn": "luhn_valid", "args": ["79927398713"]}
{"fn": "luhn_valid", "args": ["4539 1488 0343 6467"]}
{"fn": "luhn_valid", "args": ["4539-1488-0343-6468"]}
{"fn": "luhn_valid", "args": ["0"]}
{"fn": "luhn_valid", "args": ["00"]}
{"fn": "luhn_valid", "args": ["é"]}
{"fn": "luhn_valid", "args": ["7992739871x"]}
{"fn": "checksum", "args": ["7992739871"]}
{"fn": "checksum", "args": ["abc é -"]}
{"fn": "checksum", "args": [""]}
{"fn": "digits_value", "args": ["9223372036854775807"]}
{"fn": "digits_value", "args": ["9223372036854775808"]}
{"fn": "digits_value", "args": ["9007199254740993"]}
{"fn": "digits_value", "args": ["-12 é"]}
EOF
cat > "$TMP/rec/.chief/units/prims/unit.json" <<'EOF'
{"source": "c/prims.c", "target": "py/prims.py", "api": {}, "random": {"seed": 1, "count": 0}}
EOF
cat > "$TMP/rec/.chief/units/prims/inputs.jsonl" <<'EOF'
{"fn": "negate_sat", "args": [5]}
{"fn": "negate_sat", "args": [0]}
{"fn": "negate_sat", "args": [{"$int": "9007199254740993"}]}
{"fn": "negate_sat", "args": [{"$int": "-9007199254740993"}]}
{"fn": "negate_sat", "args": [{"$int": "9223372036854775807"}]}
{"fn": "negate_sat", "args": [{"$int": "-9223372036854775808"}]}
{"fn": "negate_sat", "args": [3.0]}
{"fn": "half", "args": [4.0]}
{"fn": "half", "args": [3]}
{"fn": "half", "args": [0.1]}
{"fn": "half", "args": [-0.0]}
{"fn": "half", "args": [1e308]}
{"fn": "half", "args": [{"$float": "inf"}]}
{"fn": "half", "args": [{"$float": "-inf"}]}
{"fn": "half", "args": [{"$float": "nan"}]}
{"fn": "invert", "args": [true]}
{"fn": "invert", "args": [false]}
{"fn": "reverse_bytes", "args": [{"$bytes": ""}]}
{"fn": "reverse_bytes", "args": [{"$bytes": "aGk="}]}
{"fn": "reverse_bytes", "args": [{"$bytes": "AGEAYg=="}]}
{"fn": "reverse_bytes", "args": [{"$bytes": "AAECAwQFBgcICQ=="}]}
EOF

# a unit that includes the header and calls two functions must still build under -Werror
cat > "$TMP/min.c" <<'EOF'
#include "chief_json.h"
int main(void) {
    cj_value *v = cj_parse("[1]", 3, NULL);
    cj_free(v);
    return 0;
}
EOF

if docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -e UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1 \
  -v "$REPO":/chief:ro -v "$TMP":/w -w /w "$IMG" sh -c '
  set -e
  FLAGS="-Wall -Wextra -Werror -fsanitize=address,undefined -g"
  echo "== codec round trip, C"
  gcc $FLAGS -I/chief/drivers/c -o codec_c codec_test.c
  ./codec_c
  echo "== codec compiles as C++17"
  g++ -std=c++17 -Wall -Wextra -Werror -fsanitize=address,undefined -g -x c++ -I/chief/drivers/c -o codec_cpp codec_test.c
  ./codec_cpp
  echo "== header builds clean when most helpers are unused"
  gcc -Wall -Wextra -Werror -I/chief/drivers/c -o min_c min.c
  g++ -std=c++17 -Wall -Wextra -Werror -x c++ -I/chief/drivers/c -o min_cpp min.c
  apt-get update -qq >/dev/null && apt-get install -y -qq --no-install-recommends python3 >/dev/null
  echo "== driver compiles as C++17"
  cp /w/rec/c/* /w/cpp/ 2>/dev/null || { mkdir -p /w/cpp; cp /w/rec/c/* /w/cpp/; }
  cd /w/cpp
  g++ -std=c++17 -Wall -Wextra -Werror -fsanitize=address,undefined -g -x c++ -I. -o driver_cpp chief_driver.c luhn.c prims.c
  echo "{\"fn\": \"luhn_valid\", \"args\": [\"79927398713\"]}" | CHIEF_UNIT=luhn ./driver_cpp | head -n 1 | grep -q "{\"ok\":true}"
  echo "== C source, Python destination"
  cd /w/rec/c
  gcc $FLAGS -I. -o chief_driver chief_driver.c luhn.c prims.c
  CHIEF_MODE=list ./chief_driver luhn | grep -q "\"luhn_valid\""
  echo "list mode: ok"
  cd /w/rec && python3 /chief/bin/chief record luhn | tee /w/record.out
  if grep -q "no cases for" /w/record.out; then echo "record warned: no cases for some API"; exit 1; fi
  if ! grep -q "\"\$int\": \"9223372036854775807\"" /w/rec/.chief/units/luhn/cases.jsonl; then echo "no saturated big int recorded"; exit 1; fi
  if ! grep -q "ValueError" /w/rec/.chief/units/luhn/cases.jsonl; then echo "no ValueError recorded"; exit 1; fi
  python3 /chief/bin/chief verify luhn
  echo "== prims: every driver helper, end to end"
  python3 /chief/bin/chief record prims | tee /w/prims.out
  for want in "\"\$int\": \"-9223372036854775807\"" "\"\$float\": \"inf\"" "\"\$float\": \"nan\"" "\"\$bytes\": \"YgBhAA==\""; do
    if ! grep -qF "$want" /w/rec/.chief/units/prims/cases.jsonl; then echo "prims cases miss $want"; exit 1; fi
  done
  if grep -q "no cases for" /w/prims.out; then echo "prims record warned: list mode leaked a second unit API"; exit 1; fi
  python3 /chief/bin/chief verify prims
  echo "== gate: two units on one driver"
  gate_code=0
  python3 /chief/bin/chief gate > /w/gate.out 2>&1 || gate_code=$?
  cat /w/gate.out
  if grep -q "no cases cover" /w/gate.out; then echo "gate: coverage names functions of another unit"; exit 1; fi
  if [ "$gate_code" != 0 ]; then echo "gate exited $gate_code"; exit 1; fi
  echo "== driver protocol"
  printf "%s\n" "not json" "[1]" "{\"fn\": \"nope\", \"args\": []}" "{\"new\": \"Thing\", \"args\": []}" \
    "{\"fn\": \"luhn_valid\", \"args\": [5]}" "{\"fn\": \"luhn_valid\", \"args\": [\"7992 7398-713\\u0000x\"]}" \
    "{\"fn\": \"digits_value\", \"args\": [\"99999999999999999999\"]}" > /w/proto.in
  cd /w/rec/c && CHIEF_UNIT=luhn ./chief_driver < /w/proto.in > /w/proto.out
  cat /w/proto.out
  want="{\"err\":\"chief:protocol\"}
{\"err\":\"chief:protocol\"}
{\"err\":\"chief:missing:nope\"}
{\"err\":\"chief:missing:Thing\"}
{\"err\":\"chief:panic\"}
{\"ok\":true}
{\"ok\":{\"\$int\":\"9223372036854775807\"}}"
  if [ "$(sed "\$d" /w/proto.out)" != "$want" ]; then echo "protocol answers differ"; exit 1; fi
  if ! tail -n 1 /w/proto.out | grep -q "^{\"\$elapsed_ns\": [0-9]*}$"; then echo "no elapsed line"; exit 1; fi
'; then
  echo "c.sh: PASS"
else
  echo "c.sh: FAIL"
  exit 1
fi
