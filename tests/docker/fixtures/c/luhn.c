/* The C source side of the source-recording test; py/luhn.py is its translation. */
#include <limits.h>
#include <string.h>

#include "luhn.h"

#define IS_DIGIT(c) ((c) >= '0' && (c) <= '9') /* not isdigit(): a negative char is undefined there */

/* Luhn sum over the digits of s, doubling every second digit from the right; the digit at
 * `offset` positions from the right is the first one doubled. */
static int sum_digits(const char *s, int offset) {
    int sum = 0, pos = offset;
    for (size_t i = strlen(s); i-- > 0;) {
        if (!IS_DIGIT(s[i])) continue;
        int d = s[i] - '0';
        if (pos % 2) {
            d *= 2;
            if (d > 9) d -= 9;
        }
        sum += d;
        pos++;
    }
    return sum;
}

bool luhn_valid(const char *s) {
    int digits = 0;
    for (size_t i = 0; s[i]; i++) {
        if (IS_DIGIT(s[i])) digits++;
        else if (s[i] != ' ' && s[i] != '-') return false;
    }
    return digits >= 2 && sum_digits(s, 0) % 10 == 0;
}

int checksum(const char *s) {
    int digits = 0;
    for (size_t i = 0; s[i]; i++) digits += IS_DIGIT(s[i]);
    if (digits == 0) return -1; /* the caller maps this to a ValueError */
    return (10 - sum_digits(s, 1) % 10) % 10;
}

long long digits_value(const char *s) {
    long long n = 0;
    for (size_t i = 0; s[i]; i++) {
        if (!IS_DIGIT(s[i])) continue;
        int d = s[i] - '0';
        if (n > (LLONG_MAX - d) / 10) return LLONG_MAX; /* signed overflow is undefined, so saturate */
        n = n * 10 + d;
    }
    return n;
}
