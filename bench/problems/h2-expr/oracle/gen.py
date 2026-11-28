"""Held-out oracle inputs for h2-expr: random expressions from a grammar. Never shown to the agent."""
import json
import random
import sys

FIXED = ["-2 ** 2", "2 ** -1", "2 ** 3 ** 2", "7 // -2", "-7 % 3", "7.5 % -2", "1 // 0.1", "1 % 0.1",
         "1 / 0", "1.0 / 0.0", "5 // 0", "0 ** -1", "10.0 ** 400", "1e308", "1.5e3", "2 ** 100", "2 ** 100 / 3",
         "10 ** 400 / 10 ** 399", "(2 ** 1000) * 1.0", "9007199254740993 == 9007199254740992.0",
         "9007199254740993 > 9007199254740992.0", "1 < 2 < 3", "3 > 2 > 2", "1 == 1.0", "true + true",
         "not 0", "0 or 5", "3 and 0", "0 and 1 / 0", "1 or 1 / 0", "x * (y + 1)", "unknown + 1", "(1 + 2",
         "1 +", "", "   ", "2 *** 3", "(-8) ** 0.5", "-(3)", "+-+-1", "true == 1", "0.1 + 0.2", "0.1 + 0.2 == 0.3",
         "100 * 1.1", "-0.0", "0.0 * -1", "7 // 2.0", "-7 // 2.0", "2 ** 0.5", "1e400", "4 / 2", "4 // 2",
         "x // y % z", "big + 1", "big * big", "big / 3", "big > 1e300", "neg % 7", "rate * qty", "1 2"]
NAMES = ["x", "y", "z", "rate", "qty", "big", "neg", "flag"]


def env(r):
    return {"x": r.choice([0, 1, 2, 3, -4, 7, 10]), "y": r.choice([0, 1, 2.5, -1.5, 3]),
            "z": r.choice([1, 2, 3, -3, 0]), "rate": r.choice([0.1, 0.0825, 1.5, 0.0]),
            "qty": r.choice([0, 1, 12, 1000]), "big": r.choice([2**64, -(2**70), 10**30, 2**53 + 1]),
            "neg": r.choice([-7, -1, -100]), "flag": r.choice([True, False])}


def expr(r, depth=0):
    if depth > 3 or r.random() < 0.3:
        return r.choice([str(r.randint(0, 20)), f"{r.randint(0, 99) / 10}", r.choice(NAMES),
                         r.choice(["true", "false", "0", "0.0", "1e2", ".5", "3."])])
    form = r.random()
    if form < 0.45:
        op = r.choice(["+", "-", "*", "/", "//", "%", "**", "+", "*"])
        return f"{expr(r, depth + 1)} {op} {expr(r, depth + 1)}"
    if form < 0.6:
        return f"({expr(r, depth + 1)})"
    if form < 0.7:
        return f"-{expr(r, depth + 1)}"
    if form < 0.85:
        ops = [r.choice(["<", ">", "<=", ">=", "==", "!="]) for _ in range(r.randint(1, 2))]
        parts = [expr(r, depth + 1) for _ in range(len(ops) + 1)]
        return " ".join(p for pair in zip(parts, ops + [""]) for p in pair if p)
    if form < 0.95:
        return f"{expr(r, depth + 1)} {r.choice(['and', 'or'])} {expr(r, depth + 1)}"
    return f"not {expr(r, depth + 1)}"


def main(seed, n):
    r = random.Random(seed)
    calls = [{"fn": "evaluate", "args": [src, env(r)]} for src in FIXED]
    for _ in range(n):
        calls.append({"fn": "evaluate", "args": [expr(r), env(r)]})
    for c in calls:
        print(json.dumps({"fn": c["fn"], "args": [c["args"][0], {k: enc(v) for k, v in c["args"][1].items()}]}))


def enc(v):
    return v if isinstance(v, (bool, float)) or abs(v) <= 2**53 - 1 else {"$int": str(v)}


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
