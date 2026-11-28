"""Held-out oracle inputs for e3-luhn. Never shown to the agent."""
import json
import random
import sys

REAL = ["4111 1111 1111 1111", "5555-5555-5555-4444", "378282246310005", "2223003122003222",
        "4012888888881881", "6011111111111117", "4111111111111112", "0000 0000 0000", "79927398713"]
ODD = ["٤١١١١١١١١١١١١١١١", "4²", "²", "١٢٣٤", "4111 1111 1111 111١", "", " ", "--", "4111\t1111",
       "4111.1111", "+4111111111111111", "２２２１", "①②", "4111 1111 1111 1111 "]
ALPHABET = list("0123456789") * 6 + [" ", "-", " ", "-", "a", "٣", "²", "٠", "５", " "]


def main(seed, n):
    r = random.Random(seed)
    calls = [{"fn": f, "args": [s]} for s in REAL + ODD for f in ("normalize", "luhn_valid", "card_brand")]
    for _ in range(n):
        if r.random() < 0.3:
            s = r.choice(REAL)
            s = s[:-1] + r.choice("0123456789") if r.random() < 0.5 else s
        else:
            s = "".join(r.choice(ALPHABET) for _ in range(r.randint(0, 20)))
        calls.append({"fn": r.choice(["normalize", "luhn_valid", "card_brand"]), "args": [s]})
    for c in calls:
        print(json.dumps(c))


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
