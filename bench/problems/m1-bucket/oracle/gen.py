"""Held-out oracle scenarios for m1-bucket: mostly forward-moving clocks. Never shown to the agent."""
import json
import random
import sys


def scenario(r):
    cap = r.choice([0.5, 1, 2, 3, 5, 10, 0.1, 0, -1, 7.25])
    refill = r.choice([0, 0.1, 0.25, 1, 1.5, 3, 1 / 3, -1, 0.7])
    now = r.choice([0.0, 1.5, 1000.0, r.uniform(0, 1e6)])
    ops = []
    for _ in range(r.randint(1, 25)):
        step = r.choice([0, 0.001, 0.1, 0.25, 1 / 3, 1, 2.5, 10, 0.3, 0.7])
        if r.random() < 0.05:
            step = -r.choice([0.001, 1, 5])
        now += step
        m = r.choices(["try_take", "available", "wait_time"], [5, 2, 2])[0]
        cost = r.choice([1, 1, 0.5, 2, 0.1, 0.3, 3, 0, -1, 11])
        ops.append([m, [now] if m == "available" else [now, float(cost)]])
    return {"new": "TokenBucket", "args": [float(cap), float(refill)], "ops": ops}


def main(seed, n):
    r = random.Random(seed)
    for _ in range(n):
        print(json.dumps(scenario(r)))


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
