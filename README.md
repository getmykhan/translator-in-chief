<p align="center">
  <img src=".claude-plugin/icon.png" alt="" width="96" height="96">
</p>

<h1 align="center">Translator in Chief</h1>

<p align="center"><b>Write in your language. Ship in one.</b></p>

<p align="center">
  <a href="https://github.com/getmykhan/translator-in-chief/actions/workflows/ci.yml"><img src="https://github.com/getmykhan/translator-in-chief/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/getmykhan/translator-in-chief/releases"><img src="https://img.shields.io/github/v/release/getmykhan/translator-in-chief?include_prereleases" alt="release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
  <a href="https://agentskills.io"><img src="https://img.shields.io/badge/Agent%20Skills-4-purple" alt="4 Agent Skills"></a>
</p>

Your Python people write Python. Your TypeScript people write TypeScript. Your deploy target is Rust. Translator in Chief lets each of them keep working in the language they know: it records what their code does, has your coding agent translate it into the one language you ship, and blocks the merge until the translation answers every recorded case the same way.

```text
/plugin marketplace add getmykhan/translator-in-chief
/plugin install translator-in-chief@translator-in-chief
```

## Why

Mixed-language teams split into silos. A TypeScript engineer can't fix the Python service, and a rule both sides need gets written twice. The usual workaround, an API contract with generated types, carries only the shape of the data. Behavior still lives on one side.

Coding agents now port code between languages in minutes. A port that compiles can still answer differently: Python's `-7 // 2` is `-4`, Rust's `-7 / 2` is `-3`. Nobody reviews a thousand edge cases by eye.

| Without | With Translator in Chief |
|---|---|
| Each team ships its own stack, or one team rewrites the other's code by hand | Everyone writes in their language; one canonical language ships |
| A port passes review because it reads right | A port merges when it answers every recorded case like the original |
| Behavior changes hide in diffs of code you can't read | Behavior changes show up as a diff of recorded answers |
| Agents grade their own translations | A deterministic gate grades them, and re-runs the source to catch tampered expectations |

## How it works

```text
  py/billing.py ─┐                                  ┌─ chief gate ─▶ merge
  ts/slug.ts ────┼─▶ capture ─▶ translate ─▶ optimize ─┤
  web/cart.js ───┘   (cases)    (agent)      (agent)    └─ red ─▶ blocked, with the failing inputs
```

1. **Capture.** `chief record` runs the original on hand-picked edge cases plus hundreds of generated inputs and stores every answer, errors included, as cases.
2. **Translate.** Your agent writes the canonical version and a small driver; `chief verify` replays every case and prints each mismatch with its input.
3. **Optimize.** With the cases as a safety net, the agent refactors toward idiomatic, faster code. `chief verify` reports time per call in both languages.
4. **Gate.** `chief gate` re-runs the source to confirm the cases are honest, replays every unit, and runs the canonical tests. CI and pre-commit call the same command.

The originals stay in the repo as the record of intent. When an author changes `py/billing.py`, the unit goes stale until someone records and re-verifies it.

## Install

**Claude Code** (skills, hooks, and the `chief` CLI on the agent's PATH):

```text
/plugin marketplace add getmykhan/translator-in-chief
/plugin install translator-in-chief@translator-in-chief
```

<details>
<summary><b>Other agents</b> (Codex, Cursor, Gemini CLI, Copilot and others via <code>npx skills</code>)</summary>

```sh
npx skills add getmykhan/translator-in-chief
git clone https://github.com/getmykhan/translator-in-chief ~/.translator-in-chief
export PATH="$HOME/.translator-in-chief/bin:$PATH"   # puts `chief` on PATH
```

You get the skills and the CLI. The Claude Code hooks don't apply, so lean on the CI gate and pre-commit below. Don't install both the plugin and `npx skills` into Claude Code, or every skill shows up twice.
</details>

<details>
<summary><b>CI gate</b> (GitHub Actions)</summary>

```yaml
# .github/workflows/chief.yml
on: pull_request
jobs:
  gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: dtolnay/rust-toolchain@stable   # your canonical language's toolchain
      - uses: actions/setup-node@v7           # only if a source language is TypeScript or JavaScript
        with: { node-version: 24 }
      - uses: getmykhan/translator-in-chief@v0
```
</details>

<details>
<summary><b>pre-commit</b></summary>

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/getmykhan/translator-in-chief
    rev: v0.3.0
    hooks:
      - id: chief-status   # fast: runs no code
      - id: chief-gate     # full replay, on pre-push
```
</details>

Requirements: Python 3.9+ for `chief`. Node 22.18+ for TypeScript sources. The canonical language's toolchain for builds.

## First run

In Claude Code, inside your repo:

```text
/translator-in-chief:chief-setup
```

It asks for the canonical language and the source folders, writes `.chief/config.json`, and records the language you work in. Then try:

```text
Bring py/billing.py into the Rust crate.
```

The agent should pick up `chief-translate` on its own, record cases, translate, and finish on a green `chief gate`.

## What a run looks like

[`examples/quickstart`](examples/quickstart) has two teams and one crate: billing writes Python (`py/shipping.py`), the web team writes TypeScript (`ts/labels.ts`), and both ship as Rust.

```console
$ chief record shipping
chief: recorded 376 cases from py/shipping.py
  parcels: 198 cases, 2 errors, 178 distinct answers
  quote_cents: 178 cases, 104 errors, 47 distinct answers

$ chief verify shipping
chief: crate/src/shipping.rs matches all 376 recorded cases; time in calls 0.1 µs/case vs source 0.7 µs/case (5.8x)
```

Swap Python's floor division for Rust's truncating `/` and the gate names the inputs that break:

```console
$ chief verify shipping
crate/src/shipping.rs: 53/376 cases differ (parcels 53)
  parcels[-5, 3]
    want {"ok": [1]}
    got  {"ok": [-2]}
  ...
```

The first Rust port of `labels.ts` used `split_whitespace()`. JavaScript's `\s` disagrees with it on two characters, and the gate caught both:

```console
$ chief verify labels
crate/src/labels.rs: 2/371 cases differ (labelLine 2)
  labelLine["﻿acme", 750]
    want {"ok": "ACME....................    0.8 kg"}
    got  {"ok": "﻿ACME...................    0.8 kg"}
  labelLine["acme\u0085corp", 2000]
    want {"ok": "ACME\u0085CORP...............    2.0 kg"}
    got  {"ok": "ACME CORP...............    2.0 kg"}

$ chief gate
  pass: labels (371 cases)
  pass: shipping (376 cases)
chief gate: pass (2 units, 0 problems)
```

## Skills

| Skill | Invoke | Use when |
|---|---|---|
| [`chief-setup`](skills/chief-setup/SKILL.md) | you, once per repo | choosing the canonical language, source folders, per-developer languages, exemptions, CI |
| [`chief-translate`](skills/chief-translate/SKILL.md) | the agent, on its own | code in one language has to land in the canonical one with identical behavior |
| [`chief-optimize`](skills/chief-optimize/SKILL.md) | the agent or you | a passing translation should get faster or more idiomatic without changing behavior |
| [`chief-view`](skills/chief-view/SKILL.md) | you | reading, reviewing, or changing canonical code in the language you know |

`chief-translate` ships three references: the [wire protocol](skills/chief-translate/references/protocol.md), a [Rust driver template](skills/chief-translate/references/rust-driver.md), and a table of [translation traps](skills/chief-translate/references/traps.md).

## Hooks (Claude Code)

| Event | What happens | Turn it off |
|---|---|---|
| Session start | The agent learns the canonical language, your language, and what's pending | remove the plugin |
| After an edit | Editing a source file, a canonical file, or a new untranslated file adds a one-line note telling the agent what to run | remove the plugin |
| Stop | While `chief status` is red, the agent can't end its turn; it gets the list of what's pending. It fires once per stop, then lets go | `"block_stop": false` in `.chief/config.json` |

The hooks only read `.chief/` and hash files. They never run project code.

## CLI

| Command | Does |
|---|---|
| `chief init --canonical rust --canonical-dir crate --sources py ts` | make the repo a chief repo |
| `chief add py/billing.py --target crate/src/billing.rs` | register a translation unit; infers input specs from Python type hints |
| `chief record billing` | run the source on every input; store answers as cases |
| `chief verify billing [--impl FILE]` | build and replay against the target, or any file in any configured language |
| `chief status` | what blocks a merge, without running code |
| `chief gate` | the full check CI runs; exit 1 on any problem |
| `chief me --lang python` | the language you work in, kept out of git |

## Languages

| | Source (bundled driver) | Canonical |
|---|---|---|
| Python | ✅ | ✅ |
| TypeScript, JavaScript | ✅ | ✅ |
| Rust | driver template | ✅ |
| Go | write a driver | ✅ (config preset) |
| anything else | [write a driver](skills/chief-translate/references/protocol.md): JSON lines in, JSON lines out | ✅ |

Any pair works in either direction. A unit's source and target are files; chief picks each driver by extension.

## Benchmark

Nine porting jobs in three tiers, Python and TypeScript into Rust. Each job ran once with the plugin and once without. A held-out oracle graded every port on about 1,500 inputs that neither the agent nor chief ever saw. Model `claude-opus-5-5`, Claude Code 2.1.312, 2026-11-28. [Method](bench/README.md) · [raw results](bench/results/summary.json)

| Tier | Problems | Oracle pass rate<br>baseline / plugin | Avg cost<br>baseline / plugin | Avg time<br>baseline / plugin |
|---|---|---|---|---|
| easy | money formatting, slugs, Luhn | 100% / 100% | $0.79 / $0.92 | 124 s / 141 s |
| medium | token bucket, semver, invoice | 100% / 100% | $1.32 / $1.23 | 311 s / 249 s |
| hard | cron, expression interpreter, UTF-16 text buffer | 100% / 100% | $1.66 / $2.49 | 355 s / 460 s |

- **No correctness lift on a single port.** Every port in both arms passed every scored case. This model already tests its own work: one baseline agent replayed 160,000 random operations against the TypeScript before it stopped.
- **The plugin costs more.** 23% more overall and 50% more on the hard tier; the medium tier came in 6% cheaper.
- **Agents find it unprompted.** The prompt never names the plugin, and the agent loaded `chief-translate` in 9 of 9 runs.
- **The gate never passed a wrong port.** It went red once, on the text buffer: TypeScript can return half an emoji, and a Rust `String` can't hold one. The agent stopped and asked the developer, as the skill says. The baseline agent reported the same gap.
- **The plugin leaves the check in the repo.** Baseline runs left 16 Rust unit tests across all nine ports. Plugin runs left 612 to 34,063 recorded cases per module, and `chief gate` replays them in CI. When someone edits the Python or TypeScript next month, the plugin repo blocks the merge until the Rust catches up. This benchmark grades one port, so it doesn't measure that.

Limits: one run per problem and arm, and one author wrote the problems, the oracle and `traps.md`. With both arms at 100%, the `plugin-notraps` ablation had nothing to measure, so it didn't run. The first grading pass failed 16 `m1-bucket` cases in both arms. The fault sat in the oracle's float parsing, and the [regrade](bench/README.md#limits) passes them.

## What a pass proves

A green gate means the translation gives the same answer as the original on every recorded case. It doesn't prove equivalence on inputs nobody recorded. Wide input specs, hand-picked edge cases, and `chief-optimize`'s deliberate-bug check narrow that gap; they don't close it. Code that reads clocks, randomness, the network, or files needs those passed in as arguments before chief can record it.

## Privacy

chief makes no network calls and sends no telemetry. Recording, replay, and the gate run on your machine or your CI runner.

## Docs

| | |
|---|---|
| [Wire protocol](skills/chief-translate/references/protocol.md) | add any language |
| [Translation traps](skills/chief-translate/references/traps.md) | Python, TypeScript, and Rust behaviors that compile and still differ |
| [Benchmark method](bench/README.md) | problems, arms, oracle, isolation, limits |
| [Changelog](CHANGELOG.md) | releases |
| [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) | |

## License

[MIT](LICENSE)
