"""Held-out oracle inputs for e2-slug. Never shown to the agent."""
import json
import random
import sys

TITLES = ["Hello World", "Don't Panic!", "  --Rust & Python--  ", "Ünïcödé Tïtle", "İstanbul’s Best",
          "ALL CAPS 2026", "a", "", "!!!", "already-a-slug", "Straße", "日本語のタイトル", "emoji 😀 party",
          "tab\tand\nnewline", "x" * 60]
TAKEN = ["hello-world", "hello-world-2", "hello-wo", "hello--2", "untitled", "untitled-2", "a", "a-2",
         "-2", "-3", "dont-panic", "rust-python", "all-caps-2026", ""]
ADVERSARIAL = [
    {"fn": "slugify", "args": ["Hello World", -2]},
    {"fn": "slugify", "args": ["Hello World", 0]},
    {"fn": "slugify", "args": ["Hello World", 6]},
    {"fn": "slugify", "args": ["İ", 10]},
    {"fn": "uniqueSlug", "args": ["Hello World", ["hello-world", "hello-world-2"], 40]},
    {"fn": "uniqueSlug", "args": ["Hello World", ["hello-wo"], 8]},
    {"fn": "uniqueSlug", "args": ["!!!", ["untitled"], 3]},
    {"fn": "uniqueSlug", "args": ["a", ["a", "-2"], 1]},
]
ALPHABET = list("abcXYZ019 -_'’!&.") + ["é", "İ", "ß", "😀", "​", "中"]


def title(r):
    if r.random() < 0.5:
        return r.choice(TITLES)
    return "".join(r.choice(ALPHABET) for _ in range(r.randint(0, 24)))


def main(seed, n):
    r = random.Random(seed)
    calls = list(ADVERSARIAL)
    for _ in range(n):
        max_len = r.choice([r.randint(-6, 40), r.randint(0, 12)])
        if r.random() < 0.5:
            calls.append({"fn": "slugify", "args": [title(r), max_len]})
        else:
            taken = r.sample(TAKEN, r.randint(0, 6))
            calls.append({"fn": "uniqueSlug", "args": [title(r), taken, max_len]})
    for c in calls:
        print(json.dumps(c))


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
