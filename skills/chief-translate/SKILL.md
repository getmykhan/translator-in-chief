---
name: chief-translate
description: Use when code written in one language has to land in a repo's canonical language with identical behavior - porting a Python or TypeScript module to Rust (or any pair), a Translator in Chief hook reports untranslated or stale code, `chief status` or `chief gate` is red, or a source file behind a translation unit changed.
---

# chief-translate

Bring a module into the canonical language and prove it behaves the same. The proof is mechanical: `chief` runs the original on many inputs, stores the answers as cases, and replays them against your translation. You never grade your own work.

`chief` is on PATH when the plugin is installed. If it is not, run `python3 <plugin-dir>/bin/chief`.

## Steps

1. **See what is pending.** `chief status`. Each line names a file or unit and the command that clears it.
2. **Register the module** (skip if it already has a unit): `chief add py/billing.py --target crate/src/billing.rs`. This writes `.chief/units/billing/unit.json` with one entry per public function and class.
3. **Capture intent.** Read the source closely, then:
   - Replace every `TODO` in `unit.json` with an input spec covering what callers can pass, edges included (spec reference below).
   - Write `inputs.jsonl` next to it: hand-picked calls that hit every branch, every error path, boundaries, empty values, negative numbers, and non-ASCII text. For classes, write realistic call sequences; a short script that prints them is fine.
4. **Record.** `chief record billing`. Read the summary. A function whose cases all give the same answer cannot catch a wrong translation: add inputs and record again. A function whose cases all fail never ran its success path, often because setup the code needs never happened while recording: make it succeed on some inputs (set up its state, add a world, pass the dependency in) and record again. `chief gate` fails until one succeeds. If the function never succeeds by design, propose `chief exempt UNIT::FN --why TEXT` for a person to approve.
5. **Translate.** Write idiomatic canonical code with the same behavior. Check [references/traps.md](references/traps.md) for the language pair before you start.
6. **Write the driver** for the canonical language so `chief` can call your code. Rust: [references/rust-driver.md](references/rust-driver.md). Any other language: [references/protocol.md](references/protocol.md).
7. **Verify and iterate.** `chief verify billing`. Every mismatch is a behavior your code gets wrong. Fix the translation, not the cases.
8. **Finish with the gate.** `chief gate` must print `pass`. It re-runs the source to check the cases are honest, replays every unit, and runs the canonical tests. If the only failures are tests of code no unit targets, stop there (see Rules).

## Rules

- Edit only translations (files a unit targets) and their own tests. Code in the canonical language that no unit targets is written by hand, and its team owns that code and its tests. When your port makes those tests fail, the source's behavior changed for real: leave that code and its tests alone, even though `chief gate` stays red, and tell the developer which tests fail, what the new answer is, and which unit's change caused it. That team updates its own code. If the change also breaks how their code calls yours (a renamed function, say), keep the old name working in your translation and say so.
- Never edit `cases.jsonl`. Only `chief record` writes it, and `chief gate` re-runs the source to catch hand edits.
- `chief record` keeps the calls an earlier recording held and records them again against the current source. Pass `--drop` only when those inputs are wrong, and say so in the commit: a port that breaks on them passes from then on.
- When the source changed, `chief record` runs the version the last recording came from (git keeps it) on the same inputs. If no input answers differently, chief tries calls one value away from the recorded ones (a space added to a string, a number one up or down, a value the change added) and records any that answer differently. If none does, the gate stays red: add an input that shows the change and record again. Pass `--same` only when the change keeps behavior (a refactor, a speedup) and say so in the commit; `chief gate` names every unit recorded that way so the reviewer can check. An edit that only touches comments or blank lines needs neither.
- When the source changes, record again before you touch the translation.
- When the canonical language cannot represent a behavior (a lone UTF-16 surrogate in a Rust `String`, say), stop and tell the developer. Offer the fixes in this order: change the source; declare the difference in `unit.json` (`"compare": {"lone_surrogates": "replace"}` compares each lone surrogate as U+FFFD, the way `String::from_utf16_lossy` writes it, and keeps every other input checked); or narrow the input spec and write the reason under `"notes"`. Never paper over it in the driver.
- Training code (torch, sklearn) stays native; `chief plan` exempts it. Inference ports ([ml-inference](references/frameworks/ml-inference.md)). Otherwise library-bound code usually stays native. Propose it with `chief exempt FILE --why "reason"` and ask the developer; only a person approves an exemption (`chief exempt FILE --approve`).
- A function that returns an object records the object's public fields. When those fields are internals (a parser, a client), check the object through its methods instead: give its entry `"methods"`, or write the scenario in `inputs.jsonl`. Propose a skip only for an object passed in as an argument, which has no wire form yet.
- Raised errors are compared by kind: the driver reports the source's exception class name (`ValueError`, `RangeError`).

## References

- [references/kinds.md](references/kinds.md): command, service and workflow units, their `unit.json` and their answers.
- [references/world.md](references/world.md): the per-case `world` block (SQLite, Postgres, files, HTTP fakes, env).
- [references/drivers/README.md](references/drivers/README.md): drivers for languages other than Rust.
- Framework guides: [web](references/frameworks/web.md), [databases](references/frameworks/databases.md), [dataframes](references/frameworks/dataframes.md), [airflow](references/frameworks/airflow.md), [ml-inference](references/frameworks/ml-inference.md).
- [chieflib/packages.json](../../chieflib/packages.json): source package to destination package, per canonical language (`crate` and `features` for Rust, `module` for Go, or a `note`). Add a row for a package the plan reports with `dest: null`.

## Input specs

| Spec | Generates |
|---|---|
| `{"int": [lo, hi]}` / `{"float": [lo, hi]}` | numbers; bounds, 0, ±1 and -0.0 come up often |
| `"bool"`, `"null"` | that value |
| `{"str": {"chars": "ascii", "max": 12}}` | `chars`: `ascii`, `alnum`, `lower`, `digits`, `unicode`, or literal characters; `min` too |
| `{"list": SPEC, "max": 8}` / `{"tuple": [SPEC, ...]}` | arrays |
| `{"record": {"qty": SPEC}}` / `{"dict": SPEC, "max": 5}` | objects with fixed / random keys |
| `{"enum": [values]}` / `{"oneof": [SPECS]}` / `{"optional": SPEC}` / `{"const": v}` | choices |

A function entry is `{"args": [SPEC, ...]}`. A class entry is `{"new": [SPEC, ...], "methods": {"name": [SPEC, ...]}, "ops": [min, max]}`. A function entry with `"methods"` calls the function, then runs those methods on what it returns. For steps on what a method returns (a factory's product), write the scenario in `inputs.jsonl`: a step `[method, args, n]` calls into what step `n` returned ([protocol](references/protocol.md)). `"count"` overrides the per-function case count (default 200, set under `"random"`). On top of those, chief tries the numbers written in the source (each one, one below and one above) and its short quoted strings, crossed across a function's arguments and kept inside each spec; `"count": 0` turns these off too. `chief add` widens number ranges to reach the largest number in the source, so narrow a range only when the code cannot take values past it. Add `"compare": {"rel_tol": 1e-9}` to a unit only when the source's float results are inexact by design. Inside `"compare"`, `"strict_numbers": true` makes `2` and `2.0` differ.

## Done means

- `chief gate` prints `pass`, or it fails only on tests of code no unit targets and you reported those tests.
- You told the developer what you could not match, if anything, and where you wrote it down.
