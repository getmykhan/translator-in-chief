"""Held-out oracle scenarios for h3-buffer. Never shown to the agent."""
import json
import random
import sys

INITIAL = ["", "hello world", "line one\nline two\n", "naïve café", "emoji 😀 here", "a\n\nb", "x_1 y-2 z.3",
           "日本語\nテキスト", "tab\there", "👍🏽 thumbs", "éclair", "\n"]
SNIPPETS = ["", "a", "XYZ", "\n", " ", "😀", "é", "word_1", "中", "\r\n", "-", "ab cd"]


def scenario(r):
    text_len = 30
    ops = []
    for _ in range(r.randint(1, 18)):
        m = r.choices(["insert", "delete", "replace", "undo", "redo", "getText", "lineCol", "offsetOf", "wordAt"],
                      [4, 3, 2, 2, 2, 2, 2, 2, 2])[0]
        a, b = sorted([r.randint(-1, text_len), r.randint(-1, text_len)])
        if r.random() < 0.1:
            a, b = b, a
        if m == "insert":
            ops.append([m, [a, r.choice(SNIPPETS)]])
        elif m in ("delete",):
            ops.append([m, [a, b]])
        elif m == "replace":
            ops.append([m, [a, b, r.choice(SNIPPETS)]])
        elif m in ("lineCol", "wordAt"):
            ops.append([m, [a]])
        elif m == "offsetOf":
            ops.append([m, [r.randint(0, 5), r.randint(-1, 12)]])
        else:
            ops.append([m, []])
    ops.append(["getText", []])
    return {"new": "TextBuffer", "args": [r.choice(INITIAL)], "ops": ops}


def main(seed, n):
    r = random.Random(seed)
    for _ in range(n):
        print(json.dumps(scenario(r)))


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
