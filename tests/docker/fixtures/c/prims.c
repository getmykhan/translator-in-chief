/* Primitive-type functions that exercise every driver helper; py/prims.py is the translation. */
#include <limits.h>

#include "prims.h"

long long negate_sat(long long n) {
    if (n == LLONG_MIN) return LLONG_MAX; /* -LLONG_MIN overflows, which is undefined */
    return -n;
}

double half(double x) { return x / 2; }

bool invert(bool b) { return !b; }

void reverse_bytes(const unsigned char *in, size_t n, unsigned char *out) {
    for (size_t i = 0; i < n; i++) out[i] = in[n - 1 - i];
}
