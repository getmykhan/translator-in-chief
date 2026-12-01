/*
 * chief_json.h - single-header JSON reader and writer for the chief driver protocol.
 *
 * MIT License. Copyright (c) 2026 Translator in Chief contributors.
 * Permission is hereby granted, free of charge, to any person obtaining a copy of this software and
 * associated documentation files (the "Software"), to deal in the Software without restriction,
 * including without limitation the rights to use, copy, modify, merge, publish, distribute,
 * sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions: the above copyright notice and this
 * permission notice shall be included in all copies or substantial portions of the Software.
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT
 * NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
 * NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
 * DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT
 * OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
 *
 * Usage: #include "chief_json.h" in any C or C++ file. Every function is static, so each translation
 * unit gets its own copy and there is nothing to link. Needs only libc.
 *
 * Values: null, bool, integers as long long, other numbers as double, strings, arrays, objects.
 *  - Integer tokens that fit long long stay exact (CJ_INT); a larger integer, a fraction or an
 *    exponent parses as double (CJ_DOUBLE). No signed overflow happens on either path.
 *  - Strings carry an explicit length, so "\u0000" survives. s is also NUL-terminated for C callers.
 *  - Input accepts \uXXXX and surrogate pairs; a lone surrogate is an error. Output writes non-ASCII
 *    as raw UTF-8, escapes control characters, and replaces invalid UTF-8 bytes with U+FFFD.
 *  - cj_write writes a non-finite double as null; callers that need NaN/Inf send a tagged object.
 *  - cj_push and cj_set take ownership of the value. Running out of memory aborts.
 *  - cj_parse returns NULL on bad input and sets *err (when non-NULL) to a static message.
 *    Nesting deeper than CJ_MAX_DEPTH is rejected, so hostile input cannot overflow the stack.
 */
#ifndef CHIEF_JSON_H
#define CHIEF_JSON_H

#include <errno.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

#define CJ_MAX_DEPTH 200

typedef enum { CJ_NULL, CJ_BOOL, CJ_INT, CJ_DOUBLE, CJ_STRING, CJ_ARRAY, CJ_OBJECT } cj_type;

typedef struct cj_value cj_value;
struct cj_value {
    cj_type type;
    int b;                 /* CJ_BOOL */
    long long i;           /* CJ_INT */
    double d;              /* CJ_DOUBLE */
    char *s;               /* CJ_STRING: bytes, NUL-terminated */
    size_t len;            /* CJ_STRING: byte length, excluding the terminator */
    cj_value **items;      /* CJ_ARRAY elements, CJ_OBJECT values */
    cj_value **keys;       /* CJ_OBJECT keys (CJ_STRING values), parallel to items */
    size_t n, cap;         /* element count and capacity */
};

/* ---- construction ---- */

static inline cj_value *cj__new(cj_type t) {
    cj_value *v = (cj_value *)calloc(1, sizeof *v);
    if (!v) abort();
    v->type = t;
    return v;
}

static inline cj_value *cj_null(void) { return cj__new(CJ_NULL); }

static inline cj_value *cj_bool(int b) {
    cj_value *v = cj__new(CJ_BOOL);
    v->b = b != 0;
    return v;
}

static inline cj_value *cj_int(long long i) {
    cj_value *v = cj__new(CJ_INT);
    v->i = i;
    return v;
}

static inline cj_value *cj_double(double d) {
    cj_value *v = cj__new(CJ_DOUBLE);
    v->d = d;
    return v;
}

static inline cj_value *cj_str(const char *s, size_t len) {
    cj_value *v = cj__new(CJ_STRING);
    v->s = (char *)malloc(len + 1);
    if (!v->s) abort();
    if (len) memcpy(v->s, s, len);
    v->s[len] = '\0';
    v->len = len;
    return v;
}

static inline cj_value *cj_cstr(const char *s) { return cj_str(s, strlen(s)); }
static inline cj_value *cj_array(void) { return cj__new(CJ_ARRAY); }
static inline cj_value *cj_object(void) { return cj__new(CJ_OBJECT); }

static inline void cj__room(cj_value *c) {
    if (c->n < c->cap) return;
    c->cap = c->cap ? c->cap * 2 : 4;
    c->items = (cj_value **)realloc(c->items, c->cap * sizeof *c->items);
    if (c->type == CJ_OBJECT) c->keys = (cj_value **)realloc(c->keys, c->cap * sizeof *c->keys);
    if (!c->items || (c->type == CJ_OBJECT && !c->keys)) abort();
}

static inline cj_value *cj_push(cj_value *arr, cj_value *v) {
    cj__room(arr);
    arr->items[arr->n++] = v;
    return v;
}

/* key becomes the object's; used by cj_set and the parser */
static inline cj_value *cj__put(cj_value *obj, cj_value *key, cj_value *v) {
    cj__room(obj);
    obj->keys[obj->n] = key;
    obj->items[obj->n++] = v;
    return v;
}

static inline cj_value *cj_set(cj_value *obj, const char *key, cj_value *v) { return cj__put(obj, cj_cstr(key), v); }

/* first value stored under key, or NULL when obj is not an object or has no such key */
static inline cj_value *cj_get(const cj_value *obj, const char *key) {
    size_t i, len = strlen(key);
    if (!obj || obj->type != CJ_OBJECT) return NULL;
    for (i = 0; i < obj->n; i++)
        if (obj->keys[i]->len == len && memcmp(obj->keys[i]->s, key, len) == 0) return obj->items[i];
    return NULL;
}

static inline void cj_free(cj_value *v) {
    size_t i;
    if (!v) return;
    for (i = 0; i < v->n; i++) {
        cj_free(v->items[i]);
        if (v->keys) cj_free(v->keys[i]);
    }
    free(v->items);
    free(v->keys);
    free(v->s);
    free(v);
}

/* ---- parsing ---- */

typedef struct {
    const char *p, *end;
    int depth;
    const char *err;
} cj__parser;

#define CJ__DIGIT(c) ((c) >= '0' && (c) <= '9')

static inline cj_value *cj__fail(cj__parser *p, const char *msg) {
    if (!p->err) p->err = msg;
    return NULL;
}

static inline void cj__ws(cj__parser *p) {
    while (p->p < p->end && (*p->p == ' ' || *p->p == '\t' || *p->p == '\n' || *p->p == '\r')) p->p++;
}

static inline int cj__hex4(cj__parser *p, unsigned *out) {
    unsigned v = 0;
    int i;
    if (p->end - p->p < 4) return 0;
    for (i = 0; i < 4; i++) {
        char c = p->p[i];
        v <<= 4;
        if (CJ__DIGIT(c)) v |= (unsigned)(c - '0');
        else if (c >= 'a' && c <= 'f') v |= (unsigned)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') v |= (unsigned)(c - 'A' + 10);
        else return 0;
    }
    p->p += 4;
    *out = v;
    return 1;
}

/* writes the UTF-8 form of cp to o and returns the byte count */
static inline size_t cj__utf8(char *o, unsigned cp) {
    if (cp < 0x80) {
        o[0] = (char)cp;
        return 1;
    }
    if (cp < 0x800) {
        o[0] = (char)(0xC0 | (cp >> 6));
        o[1] = (char)(0x80 | (cp & 0x3F));
        return 2;
    }
    if (cp < 0x10000) {
        o[0] = (char)(0xE0 | (cp >> 12));
        o[1] = (char)(0x80 | ((cp >> 6) & 0x3F));
        o[2] = (char)(0x80 | (cp & 0x3F));
        return 3;
    }
    o[0] = (char)(0xF0 | (cp >> 18));
    o[1] = (char)(0x80 | ((cp >> 12) & 0x3F));
    o[2] = (char)(0x80 | ((cp >> 6) & 0x3F));
    o[3] = (char)(0x80 | (cp & 0x3F));
    return 4;
}

/* p->p is just past the opening quote */
static inline cj_value *cj__string(cj__parser *p) {
    const char *q = p->p, *msg = "bad escape";
    char *buf, *o;
    cj_value *v;
    while (q < p->end && *q != '"') q += (*q == '\\') ? 2 : 1;
    if (q >= p->end) return cj__fail(p, "unterminated string");
    buf = (char *)malloc((size_t)(q - p->p) + 1); /* escapes only shrink, so this bounds the output */
    if (!buf) abort();
    o = buf;
    while (p->p < q) {
        unsigned char c = (unsigned char)*p->p++;
        if (c < 0x20) {
            msg = "control character in string";
            goto bad;
        }
        if (c != '\\') {
            *o++ = (char)c;
            continue;
        }
        c = (unsigned char)*p->p++;
        switch (c) {
        case '"': case '\\': case '/': *o++ = (char)c; break;
        case 'b': *o++ = '\b'; break;
        case 'f': *o++ = '\f'; break;
        case 'n': *o++ = '\n'; break;
        case 'r': *o++ = '\r'; break;
        case 't': *o++ = '\t'; break;
        case 'u': {
            unsigned cp, lo;
            if (!cj__hex4(p, &cp)) goto bad;
            if (cp >= 0xD800 && cp <= 0xDBFF) {
                if (p->end - p->p < 2 || p->p[0] != '\\' || p->p[1] != 'u') goto bad;
                p->p += 2;
                if (!cj__hex4(p, &lo) || lo < 0xDC00 || lo > 0xDFFF) goto bad;
                cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
            } else if (cp >= 0xDC00 && cp <= 0xDFFF) {
                goto bad;
            }
            o += cj__utf8(o, cp);
            break;
        }
        default: goto bad;
        }
    }
    v = cj__new(CJ_STRING);
    v->s = buf;
    v->len = (size_t)(o - buf);
    *o = '\0';
    p->p = q + 1;
    return v;
bad:
    free(buf);
    return cj__fail(p, msg);
}

static inline cj_value *cj__number(cj__parser *p) {
    const char *s = p->p, *q = s;
    int is_int = 1;
    size_t n;
    char *t;
    cj_value *v;
    if (q < p->end && *q == '-') q++;
    if (q < p->end && *q == '0') q++;
    else if (q < p->end && CJ__DIGIT(*q)) while (q < p->end && CJ__DIGIT(*q)) q++;
    else return cj__fail(p, "bad number");
    if (q < p->end && *q == '.') {
        is_int = 0;
        q++;
        if (q >= p->end || !CJ__DIGIT(*q)) return cj__fail(p, "bad number");
        while (q < p->end && CJ__DIGIT(*q)) q++;
    }
    if (q < p->end && (*q == 'e' || *q == 'E')) {
        is_int = 0;
        q++;
        if (q < p->end && (*q == '+' || *q == '-')) q++;
        if (q >= p->end || !CJ__DIGIT(*q)) return cj__fail(p, "bad number");
        while (q < p->end && CJ__DIGIT(*q)) q++;
    }
    n = (size_t)(q - s);
    t = (char *)malloc(n + 1);
    if (!t) abort();
    memcpy(t, s, n);
    t[n] = '\0';
    p->p = q;
    if (is_int) {
        long long i;
        errno = 0;
        i = strtoll(t, NULL, 10); /* ERANGE clamps instead of overflowing */
        if (errno != ERANGE) {
            free(t);
            return cj_int(i);
        }
    }
    v = cj_double(strtod(t, NULL));
    free(t);
    return v;
}

static inline cj_value *cj__value(cj__parser *p);

static inline cj_value *cj__container(cj__parser *p, int is_obj) {
    char close = is_obj ? '}' : ']';
    cj_value *c, *key, *v;
    p->p++;
    if (++p->depth > CJ_MAX_DEPTH) return cj__fail(p, "nesting too deep");
    c = is_obj ? cj_object() : cj_array();
    cj__ws(p);
    if (p->p < p->end && *p->p == close) {
        p->p++;
        p->depth--;
        return c;
    }
    for (;;) {
        key = NULL;
        if (is_obj) {
            cj__ws(p);
            if (p->p >= p->end || *p->p != '"') {
                cj__fail(p, "expected object key");
                goto bad;
            }
            p->p++;
            key = cj__string(p);
            if (!key) goto bad;
            cj__ws(p);
            if (p->p >= p->end || *p->p != ':') {
                cj_free(key);
                cj__fail(p, "expected ':'");
                goto bad;
            }
            p->p++;
        }
        v = cj__value(p);
        if (!v) {
            cj_free(key);
            goto bad;
        }
        if (is_obj) cj__put(c, key, v);
        else cj_push(c, v);
        cj__ws(p);
        if (p->p < p->end && *p->p == ',') {
            p->p++;
            continue;
        }
        if (p->p < p->end && *p->p == close) {
            p->p++;
            p->depth--;
            return c;
        }
        cj__fail(p, "expected ',' or closing bracket");
        goto bad;
    }
bad:
    cj_free(c);
    return NULL;
}

static inline int cj__lit(cj__parser *p, const char *word) {
    size_t n = strlen(word);
    if ((size_t)(p->end - p->p) < n || memcmp(p->p, word, n) != 0) return 0;
    p->p += n;
    return 1;
}

static inline cj_value *cj__value(cj__parser *p) {
    cj__ws(p);
    if (p->p >= p->end) return cj__fail(p, "unexpected end of input");
    switch (*p->p) {
    case '"': p->p++; return cj__string(p);
    case '[': return cj__container(p, 0);
    case '{': return cj__container(p, 1);
    case 't': return cj__lit(p, "true") ? cj_bool(1) : cj__fail(p, "bad literal");
    case 'f': return cj__lit(p, "false") ? cj_bool(0) : cj__fail(p, "bad literal");
    case 'n': return cj__lit(p, "null") ? cj_null() : cj__fail(p, "bad literal");
    default: return cj__number(p);
    }
}

static inline cj_value *cj_parse(const char *text, size_t len, const char **err) {
    cj__parser p;
    cj_value *v;
    p.p = text;
    p.end = text + len;
    p.depth = 0;
    p.err = NULL;
    v = cj__value(&p);
    if (v) {
        cj__ws(&p);
        if (p.p != p.end) {
            cj_free(v);
            v = NULL;
            p.err = "trailing characters after value";
        }
    }
    if (!v && err) *err = p.err;
    return v;
}

/* ---- writing ---- */

/* byte length of the valid UTF-8 sequence at s (n bytes left), or 0 when it is not valid */
static inline size_t cj__seq(const unsigned char *s, size_t n) {
    unsigned char c = s[0];
    unsigned cp;
    size_t k, i;
    if (c < 0x80) return 1;
    if (c >= 0xC2 && c <= 0xDF) { k = 2; cp = c & 0x1Fu; }
    else if ((c & 0xF0) == 0xE0) { k = 3; cp = c & 0x0Fu; }
    else if (c >= 0xF0 && c <= 0xF4) { k = 4; cp = c & 0x07u; }
    else return 0;
    if (n < k) return 0;
    for (i = 1; i < k; i++) {
        if ((s[i] & 0xC0) != 0x80) return 0;
        cp = (cp << 6) | (s[i] & 0x3Fu);
    }
    if (k == 3 && (cp < 0x800 || (cp >= 0xD800 && cp <= 0xDFFF))) return 0;
    if (k == 4 && (cp < 0x10000 || cp > 0x10FFFF)) return 0;
    return k;
}

static inline void cj__wstr(FILE *f, const char *str, size_t len) {
    const unsigned char *s = (const unsigned char *)str;
    size_t i = 0, k;
    fputc('"', f);
    while (i < len) {
        unsigned char c = s[i];
        if (c == '"' || c == '\\') fprintf(f, "\\%c", c), i++;
        else if (c == '\n') fputs("\\n", f), i++;
        else if (c == '\r') fputs("\\r", f), i++;
        else if (c == '\t') fputs("\\t", f), i++;
        else if (c == '\b') fputs("\\b", f), i++;
        else if (c == '\f') fputs("\\f", f), i++;
        else if (c < 0x20) fprintf(f, "\\u%04x", c), i++;
        else if (c < 0x80) fputc(c, f), i++;
        else if ((k = cj__seq(s + i, len - i)) != 0) fwrite(s + i, 1, k, f), i += k;
        else fputs("\\ufffd", f), i++; /* a stray byte must not corrupt the line */
    }
    fputc('"', f);
}

static inline void cj__wdouble(FILE *f, double d) {
    char buf[40];
    int prec;
    size_t i;
    if (!isfinite(d)) {
        fputs("null", f);
        return;
    }
    for (prec = 15; prec <= 17; prec++) {
        snprintf(buf, sizeof buf, "%.*g", prec, d);
        if (strtod(buf, NULL) == d) break;
    }
    for (i = 0; buf[i] == '-' || CJ__DIGIT(buf[i]); i++) {}
    fputs(buf, f);
    if (buf[i] == '\0') fputs(".0", f); /* keep 2.0 a float on the wire */
}

/* writes v as compact JSON to f, with no trailing newline */
static inline void cj_write(FILE *f, const cj_value *v) {
    size_t i;
    switch (v->type) {
    case CJ_NULL: fputs("null", f); break;
    case CJ_BOOL: fputs(v->b ? "true" : "false", f); break;
    case CJ_INT: fprintf(f, "%lld", v->i); break;
    case CJ_DOUBLE: cj__wdouble(f, v->d); break;
    case CJ_STRING: cj__wstr(f, v->s, v->len); break;
    case CJ_ARRAY:
        fputc('[', f);
        for (i = 0; i < v->n; i++) {
            if (i) fputc(',', f);
            cj_write(f, v->items[i]);
        }
        fputc(']', f);
        break;
    case CJ_OBJECT:
        fputc('{', f);
        for (i = 0; i < v->n; i++) {
            if (i) fputc(',', f);
            cj__wstr(f, v->keys[i]->s, v->keys[i]->len);
            fputc(':', f);
            cj_write(f, v->items[i]);
        }
        fputc('}', f);
        break;
    }
}

#ifdef __cplusplus
}
#endif

#endif /* CHIEF_JSON_H */
