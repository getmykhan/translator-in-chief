"""Shipping quotes for the checkout page."""

RATES = {"standard": 499, "express": 1299}


class QuoteError(Exception):
    pass


def quote_cents(weight_grams: int, speed: str) -> int:
    """Flat rate per speed, plus 85 cents for each started 500 g above the first kilogram."""
    if weight_grams <= 0:
        raise QuoteError("weight must be positive")
    if speed not in RATES:
        raise QuoteError(f"unknown speed {speed!r}")
    extra = max(0, -(-(weight_grams - 1000) // 500))
    return RATES[speed] + 85 * extra


def parcels(weight_grams: int, max_grams: int) -> list[int]:
    """Split a shipment into full parcels plus the remainder."""
    if max_grams <= 0:
        raise QuoteError("max_grams must be positive")
    full, rest = divmod(weight_grams, max_grams)
    return [max_grams] * full + ([rest] if rest else [])
