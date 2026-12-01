#ifndef PRIMS_H
#define PRIMS_H
#include <stdbool.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

long long negate_sat(long long n);            /* -n, saturating at LLONG_MAX */
double half(double x);
bool invert(bool b);
void reverse_bytes(const unsigned char *in, size_t n, unsigned char *out);

#ifdef __cplusplus
}
#endif
#endif
