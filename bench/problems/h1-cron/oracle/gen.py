"""Held-out oracle inputs for h1-cron. Never shown to the agent."""
import json
import random
import sys

MINUTE = ["*", "0", "*/15", "5,35", "0-10/3", "59", "-5", "7/20", "60", "a", "0x1F", "1e1", "*/7", "30", "0,30"]
HOUR = ["*", "0", "12", "9-17", "*/6", "23", "22-2", "8,20", "*/1", "24"]
DAY = ["*", "1", "15", "31", "29", "*/2", "1-7", "L", "0", "10-20/5", "30"]
MONTH = ["*", "JAN", "feb", "1-3", "*/4", "13", "Dec", "2", "6-8", "jan-mar", "FEB,AUG"]
WEEKDAY = ["*", "MON-FRI", "0", "7", "SUN", "1-5/2", "sun,wed", "6", "*/2", "8", "fri-mon", "5-7"]
FIXED = ["0 0 30 2 *", "0 0 29 2 *", "* * * * *", "0 9 1 * MON", "15 14 1 * *", "0 22 * * 1-5",
         "23 0-20/2 * * *", "5 4 * * sun", "0 0,12 1 */2 *", "0 4 8-14 * *", "a b c d e", "* * * *",
         " 0  0 * * * ", "0 0 * * * *", "1/2/3 * * * *"]
STARTS = [0, 59, 60, 86399, 951782400, 1709208000, 1735689599, 1767225600, 4102444799, -86400, -1, 1.5, 1700000123.75]


def main(seed, n):
    r = random.Random(seed)
    calls = [{"fn": "nextRuns", "args": [e, s, 5]} for e in FIXED for s in (1709208000, -86400)]
    for _ in range(n):
        if r.random() < 0.15:
            expr = r.choice(FIXED)
        else:
            expr = " ".join(r.choice(f) for f in (MINUTE, HOUR, DAY, MONTH, WEEKDAY))
        start = r.choice(STARTS) if r.random() < 0.4 else r.randint(-10**8, 4102444800)
        calls.append({"fn": "nextRuns", "args": [expr, start, r.choice([0, 1, 3, 6])]})
    for c in calls:
        print(json.dumps(c))


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
