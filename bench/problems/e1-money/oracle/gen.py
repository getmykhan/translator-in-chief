"""Held-out oracle inputs for e1-money. Never shown to the agent."""
import json
import random
import sys

I64_MIN = -(2**63)
ADVERSARIAL = [
    {"fn": "split_evenly", "args": [-100, 3]},
    {"fn": "split_evenly", "args": [-1, 2]},
    {"fn": "split_evenly", "args": [7, 0]},
    {"fn": "split_evenly", "args": [5, -1]},
    {"fn": "split_evenly", "args": [-7, 7]},
    {"fn": "apply_discount", "args": [5, 50.0]},
    {"fn": "apply_discount", "args": [15, 50.0]},
    {"fn": "apply_discount", "args": [1, 50.0]},
    {"fn": "apply_discount", "args": [-5, 50.0]},
    {"fn": "apply_discount", "args": [100, {"$float": "nan"}]},
    {"fn": "apply_discount", "args": [100, 100.0]},
    {"fn": "apply_discount", "args": [100, 100.0000001]},
    {"fn": "format_cents", "args": [{"$int": str(I64_MIN)}]},
    {"fn": "format_cents", "args": [-5]},
    {"fn": "format_cents", "args": [0]},
    {"fn": "format_cents", "args": [123456789]},
]


def main(seed: int, n: int):
    r = random.Random(seed)
    calls = list(ADVERSARIAL)
    for _ in range(n):
        f = r.choice(["format_cents", "split_evenly", "apply_discount"])
        cents = r.choice([r.randint(-10**12, 10**12), r.randint(-1000, 1000), r.randint(-9, 9) * 5])
        if f == "format_cents":
            calls.append({"fn": f, "args": [cents]})
        elif f == "split_evenly":
            calls.append({"fn": f, "args": [cents, r.randint(-2, 40)]})
        else:
            pct = r.choice([r.uniform(-5, 105), r.randint(0, 100), r.randint(0, 200) / 2, round(r.uniform(0, 100), 2)])
            calls.append({"fn": f, "args": [cents, float(pct)]})
    for c in calls:
        print(json.dumps(c))


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
