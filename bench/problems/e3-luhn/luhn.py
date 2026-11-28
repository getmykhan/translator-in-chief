"""Card number checks used at checkout."""


def normalize(number: str) -> str:
    """Strip spaces and dashes; reject anything else that isn't a digit."""
    digits = number.replace(" ", "").replace("-", "")
    if not digits.isdigit():
        raise ValueError("card number must contain only digits, spaces and dashes")
    return digits


def luhn_valid(number: str) -> bool:
    try:
        digits = normalize(number)
    except ValueError:
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return len(digits) >= 12 and total % 10 == 0


def card_brand(number: str) -> str:
    digits = normalize(number)
    if digits.startswith("4"):
        return "visa"
    if digits[:2] in {"51", "52", "53", "54", "55"} or 2221 <= int(digits[:4]) <= 2720:
        return "mastercard"
    if digits[:2] in {"34", "37"}:
        return "amex"
    return "unknown"
