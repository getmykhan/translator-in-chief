"""Held-out oracle inputs for m3-invoice. Never shown to the agent."""
import json
import random
import sys

PRICES = ["19.99", "0.005", "0.015", "0.025", "1e2", "2.5E-1", " 3.50 ", "1_000.5", "abc", "NaN", "Infinity",
          "-0", "0.125", "100", "0", "-4.995", "+7.25", "12.", ".5", "1,000", "", "0.333333333333333333333333333333"]
PCTS = ["0", "10", "12.5", "33.333", "50", "100", "100.01", "-1", "7.5", "0.5", "abc", "1e1", " 15 "]
RATES = ["0", "0.05", "0.0825", "0.13", "0.2", "1", "-0.1", "x", "0.125", "0.07"]


def price(r):
    if r.random() < 0.4:
        return r.choice(PRICES)
    return f"{r.randint(0, 99999) / r.choice([1, 10, 100, 1000]):.{r.choice([0, 1, 2, 3])}f}"


def line(r):
    out = {"qty": r.choice([0, 1, 2, 3, 7, 12, 100, -1, 999999]), "unit_price": price(r)}
    if r.random() < 0.7:
        out["discount_pct"] = r.choice(PCTS)
    return out


def main(seed, n):
    r = random.Random(seed)
    calls = []
    for _ in range(n):
        if r.random() < 0.5:
            calls.append({"fn": "line_total", "args": [r.choice([0, 1, 3, 7, -2, 1000]), price(r), r.choice(PCTS)]})
        else:
            calls.append({"fn": "invoice_totals", "args": [[line(r) for _ in range(r.randint(0, 5))], r.choice(RATES)]})
    for c in calls:
        print(json.dumps(c))


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
