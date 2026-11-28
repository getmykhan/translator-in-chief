---
name: chief-view
description: Use when a developer wants to read, review, debug, or change canonical code in a language they know better - "show me this Rust in Python", "explain the TypeScript version of this module", or editing a unit someone else wrote in another language.
---

# chief-view

Show canonical code in the developer's own language, proven equivalent by the same recorded cases. A view is for reading; changes go through a source file the developer owns.

## Steps

1. **Find the language.** `chief me` prints it. If it is unset, ask and run `chief me --lang <language>`.
2. **Find the unit.** `chief status` lists units with their source and target files.
3. **Write the view** at `.chief/views/<language>/<unit>.<ext>`, translated from the canonical file, not from the unit's original source: the canonical code is what ships. Keep the same public names, adjusted to the view language's conventions only where the driver can still find them.
4. **Prove it.** `chief verify <unit> --impl .chief/views/<language>/<unit>.<ext>`. Fix the view until it passes, so the developer reads exactly what runs.
5. **Walk the developer through it.** Point out where the canonical code differs in structure from what a native author would write, and why.

## When the developer wants to change behavior

1. Copy the view into their source directory (for example `py/pricing.py`).
2. Point the unit at it: set `"source"` in `.chief/units/<unit>/unit.json` to the new path. The unit now records its behavior from their file.
3. Delete the old source file once its owner agrees; otherwise `chief status` reports it as untranslated.
4. They edit their file. Then follow chief-translate from step 4: `chief record`, update the canonical code, `chief verify`, `chief gate`.

The recorded cases diff in the pull request shows the behavior change. Reviewers read that diff alongside the code.

## Rules

- Views stay out of git (`.chief/views/` is ignored); regenerate them when the canonical file changes.
- Never edit canonical code to match a view. Behavior changes start from a source file.
