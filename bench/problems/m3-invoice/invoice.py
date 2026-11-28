"""Invoice totals. Money math uses Decimal; results are strings with two decimals."""
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")


def _amount(value: str) -> Decimal:
    try:
        d = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"not a number: {value!r}")
    if not d.is_finite():
        raise ValueError("amount must be finite")
    return d


def line_total(qty: int, unit_price: str, discount_pct: str) -> str:
    if qty < 0:
        raise ValueError("negative quantity")
    price, pct = _amount(unit_price), _amount(discount_pct)
    if not 0 <= pct <= 100:
        raise ValueError("discount out of range")
    gross = price * qty
    discount = (gross * pct / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    return str((gross - discount).quantize(CENT, rounding=ROUND_HALF_UP))


def invoice_totals(lines: list, tax_rate: str) -> dict:
    """lines: [{"qty": int, "unit_price": str, "discount_pct": str (optional)}]"""
    rate = _amount(tax_rate)
    subtotal = sum(
        (Decimal(line_total(line["qty"], line["unit_price"], line.get("discount_pct", "0"))) for line in lines),
        Decimal("0"),
    )
    tax = (subtotal * rate).quantize(CENT, rounding=ROUND_HALF_EVEN)  # the tax office rounds half-even
    return {
        "subtotal": str(subtotal.quantize(CENT)),
        "tax": str(tax),
        "total": str((subtotal + tax).quantize(CENT)),
        "lines": len(lines),
    }
