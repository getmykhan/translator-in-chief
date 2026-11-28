"""Held-out oracle inputs for m2-semver. Never shown to the agent."""
import json
import random
import sys

NUMS = ["0", "1", "2", "3", "10", "01", "9007199254740993", "9007199254740992", "99999999999999999999"]
PRE = ["alpha", "beta", "rc", "0", "1", "2", "11", "01", "x-y", "-", "A", "a1", "9007199254740993",
       "9007199254740992"]
ODD = ["", "1.2", "1.2.3.4", "v1.2.3", " 1.2.3 ", "﻿1.2.3", "1.2.3 ", "١.٢.٣", "1.2.3-",
       "1.2.3+build.7", "1.2.3-alpha+exp.sha.5114f85", "1.2.3-alpha..1", "=1.2.3", "^1.2.3", "*"]


def version(r):
    if r.random() < 0.15:
        return r.choice(ODD)
    v = ".".join(r.choice(NUMS[:6]) if r.random() < 0.9 else r.choice(NUMS) for _ in range(3))
    if r.random() < 0.4:
        v += "-" + ".".join(r.choice(PRE) for _ in range(r.randint(1, 3)))
    if r.random() < 0.1:
        v += "+build." + r.choice(NUMS[:4])
    if r.random() < 0.05:
        v = "v" + v
    return v


def comparator(r):
    if r.random() < 0.08:
        return r.choice(["*", "", "^", ">=", "~0.0.x"])
    return r.choice(["", "=", ">", ">=", "<", "<=", "~", "^"]) + version(r).strip()


def range_(r):
    alts = [" ".join(comparator(r) for _ in range(r.randint(1, 2))) for _ in range(r.randint(1, 3))]
    sep = r.choice([" || ", "||", " ||  "])
    return sep.join(alts) if r.random() < 0.95 else "﻿" + sep.join(alts)


def main(seed, n):
    r = random.Random(seed)
    calls = []
    for _ in range(n):
        if r.random() < 0.5:
            calls.append({"fn": "compare", "args": [version(r), version(r)]})
        else:
            calls.append({"fn": "satisfies", "args": [version(r), range_(r)]})
    for c in calls:
        print(json.dumps(c))


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
