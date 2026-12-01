"""Python translation of c/prims.c."""


def negate_sat(n: int) -> int:
    return min(-n, 2**63 - 1)


def half(x: float) -> float:
    return x / 2


def invert(b: bool) -> bool:
    return not b


def reverse_bytes(b: bytes) -> bytes:
    return bytes(reversed(b))
