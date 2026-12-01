"""Python translation of c/luhn.c."""

DIGITS = "0123456789"


def _sum(digits: list, offset: int) -> int:
    total = 0
    for pos, d in enumerate(reversed(digits), start=offset):
        if pos % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total


def luhn_valid(s: str) -> bool:
    if any(c not in DIGITS + " -" for c in s):
        return False
    digits = [int(c) for c in s if c in DIGITS]
    return len(digits) >= 2 and _sum(digits, 0) % 10 == 0


def checksum(s: str) -> int:
    digits = [int(c) for c in s if c in DIGITS]
    if not digits:
        raise ValueError("no digits")
    return (10 - _sum(digits, 1) % 10) % 10


def digits_value(s: str) -> int:
    return min(int("".join(c for c in s if c in DIGITS) or "0"), 2**63 - 1)
