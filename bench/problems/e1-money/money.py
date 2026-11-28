"""Money helpers for invoices. Amounts are integer cents."""


def format_cents(cents: int) -> str:
    """-123456 -> '-$1,234.56'"""
    sign = "-" if cents < 0 else ""
    dollars, rem = divmod(abs(cents), 100)
    return f"{sign}${dollars:,}.{rem:02d}"


def split_evenly(total_cents: int, parts: int) -> list[int]:
    """Split an amount into `parts` shares that differ by at most one cent.
    Earlier shares get the extra cents."""
    if parts <= 0:
        raise ValueError("parts must be positive")
    base, extra = divmod(total_cents, parts)
    return [base + 1 if i < extra else base for i in range(parts)]


def apply_discount(cents: int, percent: float) -> int:
    """Discounted price, rounded to the nearest cent."""
    if not 0 <= percent <= 100:
        raise ValueError("percent out of range")
    return round(cents * (100 - percent) / 100)
