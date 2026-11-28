---
name: chief-optimize
description: Use when a translated unit already passes `chief verify` and the canonical code should become faster, leaner, or more idiomatic without changing behavior - literal translations that read like the source language, slow hot paths, needless clones or allocations, or a developer asking to clean up or speed up translated code.
---

# chief-optimize

Make a passing translation idiomatic and fast while the recorded cases hold it to the original behavior. Every change is re-verified, so you can refactor boldly and still never ship a behavior change.

## Steps

1. **Start green.** `chief verify <unit>` must pass. If it does not, use chief-translate first.
2. **Measure.** The verify line reports time per case for the translation and the source. Keep that line as the baseline.
3. **Check the cases can catch you.** Introduce one deliberate bug in the hot path (flip a comparison, drop a branch), run `chief verify <unit>`, and confirm it fails. If it passes, the cases are too thin: add inputs to `inputs.jsonl`, run `chief record <unit>`, then revert the bug.
4. **Change one thing at a time**, verifying after each:
   - replace literal ports of source idioms with the target's own (iterators, pattern matching, borrowing instead of cloning, enums instead of string tags);
   - remove allocations in loops, precompile regexes, pick the right collection;
   - keep the public API and every error kind exactly as they are.
5. **Run the gate.** `chief gate` must print `pass`.
6. **Report** before/after time per case, the changes made, and anything you chose not to change because the cases could not protect it.

## Rules

- A faster result that changes any recorded answer is a regression, even when the new answer looks more correct. Raise it with the developer; the source changes first.
- Never touch `cases.jsonl` or narrow the input specs to make an optimization pass.
- Timing covers time inside calls only, so small units with few cases give noisy numbers. Treat differences under 20% as noise.
