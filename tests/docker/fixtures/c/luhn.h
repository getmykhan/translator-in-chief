#ifndef LUHN_H
#define LUHN_H
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

bool luhn_valid(const char *s);
int checksum(const char *s);              /* check digit 0-9, or -1 when s holds no digits */
long long digits_value(const char *s);    /* digits read as a number, saturating at LLONG_MAX */

#ifdef __cplusplus
}
#endif
#endif
