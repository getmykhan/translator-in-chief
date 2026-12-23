# C and C++ driver

`chief` calls your C code through one program, `chief_driver.c`, so C works as a source (`chief record`) and as the destination (`chief verify`). It needs only libc and [`drivers/c/chief_json.h`](../../../../drivers/c/chief_json.h), a single-header JSON codec. The pattern is the one in [README.md](README.md).

Set it up:

1. Copy `drivers/c/chief_json.h` next to your sources, create `chief_driver.c` beside it and paste the template below.
2. Replace the `luhn.h` include with your headers, write one handler per public function, list them in `fns`, and describe each unit in `listings`. Leave the plumbing alone.
3. Configure the language. C has no built-in entry, so declare all four fields (add `.cpp` to `ext` for C++):

```json
{"canonical": "python", "sources": ["c"],
 "languages": {"c": {"ext": [".c"], "cwd": "c",
   "build": "gcc -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=undefined -g -o chief_driver chief_driver.c luhn.c",
   "driver": "{cwd}/chief_driver {unit}"}}}
```

When C is a source, the driver sits inside `sources`, and `chief gate` otherwise counts it as unported code: run `chief exempt c/chief_driver.c --why "chief driver"`, and a person approves it once with `--approve`. A C destination does not need it.

`chief` runs `build` once per run from `cwd`, then `{cwd}/chief_driver UNIT` from the original code's folder for the calls and with `CHIEF_MODE=list` for the API listing. List mode receives the unit too (argv and `CHIEF_UNIT`) and prints that unit's API, so two units never see each other's functions. One driver serves every unit. Build with the sanitizers on and `-fno-sanitize-recover=undefined` (UBSan only prints and carries on by default): an out-of-bounds read or signed overflow in the C source then fails the run with a report on stderr instead of recording a lucky answer. For C++, compile the driver with `g++ -std=c++17`; the header is `extern "C"` guarded and includes unchanged, and the template needs no edits beyond your own handlers (wrap C++ calls in `try`/`catch` and set `*err` to the exception's class name). A bad argument unwinds with `longjmp`, which skips C++ destructors: keep handlers free of objects that own memory or locks. The build has AddressSanitizer on, so LeakSanitizer fails the driver on any leak at exit; set `ASAN_OPTIONS=detect_leaks=0` to waive it.

## The JSON codec

`chief_json.h` is header-only: every function is `static inline`, so each translation unit gets its own copy and nothing needs linking. It reads and writes null, bool, `long long`, `double`, strings, arrays and objects, in under 600 lines.

- Strings carry an explicit length (`cj_value.len`), so `\u0000` survives. `s` is NUL-terminated too, for C callers.
- `\uXXXX` and surrogate pairs decode to UTF-8. A lone surrogate is a parse error. Output writes raw UTF-8, escapes control characters, and replaces an invalid byte with U+FFFD, so a stray byte cannot break the line.
- An integer that fits `long long` stays exact, `-9223372036854775808` included. A larger one parses as `double` without overflow.
- `cj_parse(text, len, &err)` returns `NULL` and a message for bad input, and rejects nesting deeper than `CJ_MAX_DEPTH` (200).
- Unused functions do not warn, so a file that uses few of them still builds under `-Wall -Wextra -Werror`.
- `cj_push` and `cj_set` take ownership. `cj_free` frees a whole tree.

```c
/* chief driver (wire protocol v2): lets `chief verify` and `chief record` call this C code.
 * Build it next to chief_json.h and run it as `./chief_driver UNIT`. Edit the dispatch table; leave the plumbing alone. */
#define _POSIX_C_SOURCE 200809L
#include <setjmp.h>
#include <stdint.h>
#include <time.h>
#include <unistd.h>

#include "chief_json.h"
#include "luhn.h" /* your headers */
#include "prims.h"

/* ---- plumbing, part 1: argument and result helpers (used by the table below) ---- */

#define MAX_SAFE 9007199254740991LL /* the largest integer JSON consumers read exactly */
#define MAX_LINE (64u << 20)        /* a longer request line answers chief:protocol */

static jmp_buf bad_arg; /* a missing or mistyped argument jumps back to invoke() and answers chief:panic */

static inline const cj_value *arg(const cj_value *a, size_t i) {
    if (!a || i >= a->n) longjmp(bad_arg, 1);
    return a->items[i];
}

static inline const cj_value *tagged(const cj_value *v, const char *tag) {
    const cj_value *t = (v->type == CJ_OBJECT) ? cj_get(v, tag) : NULL;
    return (t && t->type == CJ_STRING) ? t : NULL;
}

static inline long long arg_int(const cj_value *a, size_t i) {
    const cj_value *v = arg(a, i), *t = tagged(v, "$int");
    if (t) {
        char *end;
        errno = 0;
        long long n = strtoll(t->s, &end, 10);
        if (errno || *end || !t->len) longjmp(bad_arg, 1); /* does not fit long long */
        return n;
    }
    if (v->type == CJ_INT) return v->i;
    /* a whole number written as a float: range-check before converting, since an out-of-range cast is undefined */
    if (v->type == CJ_DOUBLE && v->d >= -9223372036854775808.0 && v->d < 9223372036854775808.0 &&
        (double)(long long)v->d == v->d)
        return (long long)v->d;
    longjmp(bad_arg, 1);
}

static inline double arg_float(const cj_value *a, size_t i) {
    const cj_value *v = arg(a, i), *t = tagged(v, "$float");
    if (t) {
        if (!strcmp(t->s, "nan")) return NAN;
        if (!strcmp(t->s, "inf")) return INFINITY;
        if (!strcmp(t->s, "-inf")) return -INFINITY;
        longjmp(bad_arg, 1);
    }
    if (v->type == CJ_DOUBLE) return v->d;
    if (v->type == CJ_INT) return (double)v->i;
    longjmp(bad_arg, 1);
}

static inline int arg_bool(const cj_value *a, size_t i) {
    const cj_value *v = arg(a, i);
    if (v->type != CJ_BOOL) longjmp(bad_arg, 1);
    return v->b;
}

/* The string's bytes, NUL-terminated; *len (optional) is the true length. A C function that takes a
 * plain char* stops at the first NUL, so a request with an embedded NUL reaches it truncated. */
static inline const char *arg_str(const cj_value *a, size_t i, size_t *len) {
    const cj_value *v = arg(a, i);
    if (v->type != CJ_STRING) longjmp(bad_arg, 1);
    if (len) *len = v->len;
    return v->s;
}

static const char B64[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

/* Decodes a {"$bytes": base64} argument into a malloc'd buffer; the caller frees it. */
static inline unsigned char *arg_bytes(const cj_value *a, size_t i, size_t *len) {
    const cj_value *t = tagged(arg(a, i), "$bytes");
    unsigned char *out;
    size_t n = 0, bits = 0, acc = 0;
    if (!t) longjmp(bad_arg, 1);
    out = (unsigned char *)malloc(t->len / 4 * 3 + 3);
    if (!out) abort();
    for (size_t k = 0; k < t->len && t->s[k] != '='; k++) {
        const char *p = (const char *)memchr(B64, t->s[k], 64);
        if (!p) {
            free(out);
            longjmp(bad_arg, 1);
        }
        acc = (acc << 6) | (size_t)(p - B64);
        bits += 6;
        if (bits >= 8) out[n++] = (unsigned char)(acc >> (bits -= 8));
    }
    *len = n;
    return out;
}

static inline cj_value *ret_int(long long n) { /* beyond +-(2^53-1) an int travels as {"$int": "..."} */
    char buf[32];
    cj_value *o;
    if (n <= MAX_SAFE && n >= -MAX_SAFE) return cj_int(n);
    snprintf(buf, sizeof buf, "%lld", n);
    o = cj_object();
    cj_set(o, "$int", cj_cstr(buf));
    return o;
}

static inline cj_value *ret_float(double d) { /* NaN and Inf are not JSON */
    cj_value *o;
    if (isfinite(d)) return cj_double(d);
    o = cj_object();
    cj_set(o, "$float", cj_cstr(isnan(d) ? "nan" : d > 0 ? "inf" : "-inf"));
    return o;
}

static inline cj_value *ret_bytes(const unsigned char *b, size_t n) {
    char *out = (char *)malloc((n + 2) / 3 * 4 + 1), *o = out;
    cj_value *v = cj_object();
    if (!out) abort();
    for (size_t k = 0; k < n; k += 3) {
        unsigned long w = (unsigned long)b[k] << 16 | (k + 1 < n ? (unsigned long)b[k + 1] << 8 : 0) | (k + 2 < n ? b[k + 2] : 0u);
        *o++ = B64[w >> 18];
        *o++ = B64[(w >> 12) & 63];
        *o++ = k + 1 < n ? B64[(w >> 6) & 63] : '=';
        *o++ = k + 2 < n ? B64[w & 63] : '=';
    }
    cj_set(v, "$bytes", cj_str(out, (size_t)(o - out)));
    free(out);
    return v;
}

/* ---- dispatch table: edit this part ---- */

/* A handler decodes args, calls your code, and returns the answer value (a cj_value the driver frees).
 * To report an error, set *err to the source's error kind (name it like the source's exception class) and
 * return NULL. C has no exceptions, so map each return code to a kind here, explicitly. */
typedef cj_value *(*handler)(const cj_value *args, const char **err);

static cj_value *h_luhn_valid(const cj_value *a, const char **err) {
    (void)err;
    return cj_bool(luhn_valid(arg_str(a, 0, NULL)));
}

static cj_value *h_checksum(const cj_value *a, const char **err) {
    int digit = checksum(arg_str(a, 0, NULL));
    if (digit < 0) {
        *err = "ValueError"; /* the Python port raises ValueError for input with no digits */
        return NULL;
    }
    return ret_int(digit);
}

static cj_value *h_digits_value(const cj_value *a, const char **err) {
    (void)err;
    return ret_int(digits_value(arg_str(a, 0, NULL)));
}

static cj_value *h_negate_sat(const cj_value *a, const char **err) {
    (void)err;
    return ret_int(negate_sat(arg_int(a, 0)));
}

static cj_value *h_half(const cj_value *a, const char **err) {
    (void)err;
    return ret_float(half(arg_float(a, 0)));
}

static cj_value *h_invert(const cj_value *a, const char **err) {
    (void)err;
    return cj_bool(invert(arg_bool(a, 0)));
}

static cj_value *h_reverse_bytes(const cj_value *a, const char **err) {
    size_t n;
    unsigned char *in = arg_bytes(a, 0, &n), *out = (unsigned char *)malloc(n + 1);
    cj_value *v;
    (void)err;
    if (!out) abort();
    reverse_bytes(in, n, out);
    v = ret_bytes(out, n);
    free(in);
    free(out);
    return v;
}

/* "unit.function" is the name on the wire: name it the way the other side names its functions. */
typedef struct { const char *name; handler fn; } entry;
static const entry fns[] = {
    {"luhn.luhn_valid", h_luhn_valid},
    {"luhn.checksum", h_checksum},
    {"luhn.digits_value", h_digits_value},
    {"prims.negate_sat", h_negate_sat},
    {"prims.half", h_half},
    {"prims.invert", h_invert},
    {"prims.reverse_bytes", h_reverse_bytes},
    {NULL, NULL},
};

/* What CHIEF_MODE=list prints: the public API of one unit, with an input spec per parameter, so `chief add` and
 * the coverage check can see it. chief passes the unit (argv and CHIEF_UNIT); each unit lists only its own
 * functions. Hand-written, since C cannot list its own functions. */
#define STR "[{\"name\": \"s\", \"spec\": {\"str\": {\"chars\": \"00112233445566778899  --abcé\", \"max\": 24}}}]"
static const struct { const char *unit; const char *json; } listings[] = {
    {"luhn", "{\"functions\": {\"luhn_valid\": " STR ", \"checksum\": " STR ", \"digits_value\": " STR "}, \"classes\": {}}"},
    /* reverse_bytes has no input spec kind, so it is not listed; record it from inputs.jsonl */
    {"prims", "{\"functions\": {"
              "\"negate_sat\": [{\"name\": \"n\", \"spec\": {\"int\": [-100, 100]}}], "
              "\"half\": [{\"name\": \"x\", \"spec\": {\"float\": [-100.0, 100.0]}}], "
              "\"invert\": [{\"name\": \"b\", \"spec\": {\"bool\": null}}]}, \"classes\": {}}"},
    {NULL, NULL},
};

/* the unit's listing; an empty unit gets the only entry when there is exactly one, an unknown unit an empty API */
static const char *listing_for(const char *unit) {
    size_t count = 0;
    for (; listings[count].unit; count++) {
        if (!strcmp(listings[count].unit, unit)) return listings[count].json;
    }
    return (!*unit && count == 1) ? listings[0].json : "{\"functions\": {}, \"classes\": {}}";
}

/* ---- plumbing, part 2: leave as is ---- */

static cj_value *invoke(handler h, const cj_value *args, const char **err) {
    if (setjmp(bad_arg)) {
        *err = "chief:panic";
        return NULL;
    }
    return h(args, err);
}

static cj_value *answer(const char *unit, const char *line, size_t len) {
    cj_value *req = cj_parse(line, len, NULL), *ans = cj_object(), *result = NULL;
    const cj_value *fn = cj_get(req, "fn"), *cls = cj_get(req, "new");
    const char *err = NULL;
    char kind[256];
    if (!req || req->type != CJ_OBJECT || (!cls && (!fn || fn->type != CJ_STRING))) {
        err = "chief:protocol";
    } else if (cls || cj_get(req, "ops")) { /* no scenarios here; keep a stateful API behind functions */
        const cj_value *name = cls ? cls : fn;
        snprintf(kind, sizeof kind, "chief:missing:%s", name->type == CJ_STRING ? name->s : "");
        err = kind;
    } else {
        size_t size = strlen(unit) + fn->len + 2;
        char *key = (char *)malloc(size);
        const entry *f;
        if (!key) abort();
        snprintf(key, size, "%s.%s", unit, fn->s);
        for (f = fns; f->name && strcmp(f->name, key); f++) {}
        free(key);
        if (f->name) {
            result = invoke(f->fn, cj_get(req, "args"), &err);
            if (!result && !err) err = "Error";
        } else {
            snprintf(kind, sizeof kind, "chief:missing:%s", fn->s);
            err = kind;
        }
    }
    if (result) cj_set(ans, "ok", result);
    else cj_set(ans, "err", cj_cstr(err));
    cj_free(req);
    return ans;
}

static void reply(FILE *out, cj_value *ans) {
    cj_write(out, ans);
    fputc('\n', out);
    fflush(out);
    cj_free(ans);
}

int main(int argc, char **argv) {
    const char *unit = argc > 1 ? argv[1] : getenv("CHIEF_UNIT");
    FILE *out = fdopen(dup(1), "w"); /* answers go to the real stdout... */
    char *line = NULL;
    size_t cap = 0;
    ssize_t n;
    long long elapsed = 0;
    if (!out) return 1;
    dup2(2, 1); /* ...and prints from the code under test land on stderr, not in the protocol */
    if (!unit) unit = "";
    if (getenv("CHIEF_MODE") && !strcmp(getenv("CHIEF_MODE"), "list")) {
        fprintf(out, "%s\n", listing_for(unit));
        fflush(out);
        return 0;
    }
    while ((n = getline(&line, &cap, stdin)) != -1) {
        struct timespec t0, t1;
        cj_value *ans;
        while (n > 0 && (line[n - 1] == '\n' || line[n - 1] == '\r')) n--;
        if (n == 0) continue;
        clock_gettime(CLOCK_MONOTONIC, &t0);
        if ((size_t)n > MAX_LINE) {
            ans = cj_object();
            cj_set(ans, "err", cj_cstr("chief:protocol"));
        } else {
            ans = answer(unit, line, (size_t)n);
        }
        clock_gettime(CLOCK_MONOTONIC, &t1);
        elapsed += (long long)(t1.tv_sec - t0.tv_sec) * 1000000000LL + (t1.tv_nsec - t0.tv_nsec);
        reply(out, ans);
    }
    free(line);
    fprintf(out, "{\"$elapsed_ns\": %lld}\n", elapsed);
    fflush(out);
    return 0;
}
```

## Fill in the table

- The keys are the names on the wire, written `unit.function`. Choose them to match how the other side names its functions (see checklist item 1 in [README.md](README.md)).
- Decode arguments with `arg_int`, `arg_float`, `arg_bool`, `arg_str` and `arg_bytes`. A missing or mistyped argument answers `chief:panic`.
- Return `cj_bool`, `cj_str`, `cj_array` and friends, or `ret_int`, `ret_float` and `ret_bytes` for values that need a tag. `ret_int` writes `{"$int": "..."}` beyond 2^53-1.
- C has no exceptions. Map each return code or `errno` to the source's error kind by hand: set `*err = "ValueError"` and return `NULL`. A handler that returns `NULL` with no kind answers `Error`.
- Every request gets an answer. A line that is not a JSON object, or has no `fn`, answers `chief:protocol`, as does a line over 64 MiB. An unknown name answers `chief:missing:name`.
- The template has no classes, so a `new` request answers `chief:missing:Name`, and so does a function with `ops`. Put stateful C APIs behind functions that take and return plain values.
- The driver redirects fd 1 to stderr while calls run, so a `printf` in your code cannot corrupt the protocol.

## Traps

The C rows live in [traps.md](../traps.md). The ones the template and fixture already handle:

| Trap | The template |
|---|---|
| signed integer overflow is undefined behavior; the compiler may delete the check you wrote after it | guard before the arithmetic (`digits_value` tests `n > (LLONG_MAX - d) / 10`); build with `-fsanitize=undefined -fno-sanitize-recover=undefined` |
| C `/` and `%` truncate toward zero (`-7 / 2` is `-3`, `-7 % 2` is `-1`); Python `//` and `%` floor (`-7 // 2` is `-4`, `-7 % 2` is `1`) | divide the absolute values and restore the sign; record negative operands |
| C `round` and `lround` round half away from zero (`round(2.5)` is `3`); Python `round(2.5)` is `2` (half to even) | `math.copysign(math.floor(abs(x) + 0.5), x)`; record `.5` inputs |
| `char` is signed on x86 and unsigned on ARM; `isdigit(c)` on a negative `char` is undefined | compare against `'0'` and `'9'`, or cast to `unsigned char` first |
| `strlen` and every `char *` API stop at the first NUL, so `"ab\u0000cd"` reaches your function as `"ab"` | the codec keeps the true length; `arg_str` returns it through `len`. Keep NUL out of the unit's input spec unless the function takes a length |
| no exceptions: a failure is a return code, `NULL` or `errno` | the handler sets `*err` to the source's kind; the port raises the same kind |
| an `int` beyond 2^53-1 loses digits in JSON consumers | `ret_int` writes `{"$int": "..."}` |
| NaN and Inf are not JSON | `ret_float` writes `{"$float": ...}` |
| non-ASCII text is bytes, not characters: `strlen("é")` is 2 | the codec reads and writes UTF-8; record a non-ASCII input |
