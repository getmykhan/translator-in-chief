<p align="center">
  <img src=".claude-plugin/icon.png" alt="" width="96" height="96">
</p>

<h1 align="center">Translator in Chief</h1>

<p align="center"><b>Write in your language. Ship in one.</b></p>

<p align="center">
  <a href="https://github.com/getmykhan/translator-in-chief/actions/workflows/ci.yml"><img src="https://github.com/getmykhan/translator-in-chief/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/getmykhan/translator-in-chief/releases"><img src="https://img.shields.io/github/v/release/getmykhan/translator-in-chief?include_prereleases" alt="release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
  <a href="https://agentskills.io"><img src="https://img.shields.io/badge/Agent%20Skills-5-purple" alt="5 Agent Skills"></a>
</p>

Translator in Chief lets a polyglot team ship one codebase. Engineers keep writing Python, TypeScript or Go. On every commit, chief records what the changed code does and your coding agent carries the change into the language you deploy. A deterministic gate holds the merge until the port matches every recorded answer.

```text
/plugin marketplace add getmykhan/translator-in-chief
/plugin install translator-in-chief@translator-in-chief
```

## Case study: validator.js to Go

An agent ported [validator.js](https://github.com/validatorjs/validator.js), 6,200 lines of JavaScript, to Go in 39 minutes with chief. Then it replayed the next nine months of upstream work, 34 commits, and kept the Go matching the JavaScript after every one for $8.78. The code, every commit and the CI gate live in [getmykhan/validator-js-to-go](https://github.com/getmykhan/validator-js-to-go).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/validator-js/stats-dark.svg">
  <img alt="Port in 39 minutes. 34 of 34 upstream commits kept in sync. Median 70 seconds of agent time per commit. 99.9% of validator.js test calls matched." src=".github/validator-js/stats-light.svg">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/validator-js/flow-dark.svg">
  <img alt="The loop for each upstream commit. 1: the commit lands in src. 2: chief record runs the old and new JavaScript and asks whether any answer changed. If none did, the gate stays red until the agent adds an input that shows the change or chief's own search finds one, then back to 2. 3: the agent updates the Go until it matches every recorded call. 4: chief gate passes and the commit lands." src=".github/validator-js/flow-light.svg">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/validator-js/commits-dark.svg">
  <img alt="Agent time for each of the 34 upstream commits, colored by how chief saw the change. 21 were shown by a recorded input, 8 needed the agent to add an input, 2 were found by chief's own search, 3 changed no behavior. Six are marked as changes upstream's own tests can't see. The median is 70 seconds." src=".github/validator-js/commits-light.svg">
</picture>

- **31 of the 34 commits changed behavior**, and chief named an input showing each one before the gate let the Go through.
- **Upstream's own tests miss 6 of those changes** (rings), such as a Danish tax ID century rule. chief caught all six.
- **On 10, no recorded input showed the change at first.** The agent wrote one for 8, and chief's own search found the other 2.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/validator-js/drift-dark.svg">
  <img alt="Go answers that differ from the JavaScript on validator.js's 13,902 test calls: 24 after the port, flat until upstream commit 7d42ed2, then 18 through the last commit, then 14 after the chief 0.7.0 upgrade." src=".github/validator-js/drift-light.svg">
</picture>

A separate script graded the Go with validator.js's own mocha tests: 13,902 calls that chief never runs. The Go's wrong answers started at 24 and never went up. After the replay, chief 0.7.0 read `08/04/2011` from the `isBefore` tests, and the agent fixed the Go's US dates in 5 minutes. The 14 left use dates the tests build while they run, which no test file spells out. [Full write-up](https://github.com/getmykhan/validator-js-to-go#readme)

## Why

Mixed-language teams split into silos. A TypeScript engineer can't fix the Python service, and a rule both sides need gets written twice. The usual workaround, an API contract with generated types, carries only the shape of the data. Behavior still lives on one side.

Coding agents now port code between languages in minutes. A port that compiles can still answer differently: Python's `-7 // 2` is `-4`, Rust's `-7 / 2` is `-3`. Nobody reviews a thousand edge cases by eye.

| Without | With Translator in Chief |
|---|---|
| Each team ships its own stack, or one team rewrites the other's code by hand | Everyone writes in their language; one canonical language ships |
| A port passes review because it reads right | A port merges when it answers every recorded case like the original |
| Behavior changes hide in diffs of code you can't read | Behavior changes show up as a diff of recorded answers |
| Agents grade their own translations | A deterministic gate grades them, and re-runs the source to catch tampered expectations |

## Who it's for

Startups and small teams: one product, two or three languages. Chief stays on for the life of the repo, and every commit that touches a source file passes through it.

Your code will hit edge cases chief can't port by itself. Chief catches them and your agent fixes them:

1. Chief turns the gate red on anything it can't prove, such as a value it can't record, a cloud call, or a file no unit covers. The message names the fix and the command to run next.
2. Your agent makes the fix and runs chief again, the same loop as a failing test.
3. A person signs off only on code that stays in its original language.

If a wrong port passes the gate, chief has a bug, so report it. When every recorded case of a function fails, its success path never ran, so the gate fails until an input succeeds or a person approves skipping that function.

## Status

Chief is at 0.7, and it's early. Here is what it has been tested on:

- **In CI on every push:** the quickstart, and `examples/polyglot`, six teams landing in one Rust crate. An end-to-end test changes one source per unit kind and expects the gate to fail on that unit and on everything that depends on it.
- **The benchmark below:** nine single-file ports, with and without the plugin.
- **validator.js to Go:** 114 files ported and 34 upstream commits replayed, gate green after each ([above](#case-study-validatorjs-to-go)).
- **Two whole-repo migrations** of a 3.7k-line open-source Flask app, one into Rust and one into Go. Each landed 14 or 15 units under 0.4's gate. The gate stayed red on the rest, and each failure named its reason.

validator.js, at 6,200 lines of JavaScript, is the biggest repo chief has met so far. If you try chief on your own repo, [open an issue](https://github.com/getmykhan/translator-in-chief/issues) with what broke.

## How it works

```text
  py/billing.py ─┐                                  ┌─ chief gate ─▶ merge
  ts/slug.ts ────┼─▶ record  ─▶ translate ─▶ optimize ─┤
  web/cart.js ───┘   (cases)    (agent)      (agent)    └─ red ─▶ blocked, with the failing inputs
```

1. **Record.** `chief record` runs the original on hand-picked edge cases plus hundreds of generated inputs and stores every answer, errors included, as cases.
2. **Translate.** Your agent writes the canonical version and a small driver; `chief verify` replays every case and prints each mismatch with its input.
3. **Optimize.** With the cases as a safety net, the agent refactors toward idiomatic, faster code. `chief verify` reports time per call in both languages.
4. **Gate.** `chief gate` re-runs the source to confirm the cases are honest, replays every unit, and runs the canonical tests. CI and pre-commit call the same command.

**Every commit after that.** The originals stay in the repo as the record of intent. When an author changes `py/billing.py`, its unit and every unit that imports it go stale. The author's agent re-records, updates the port and verifies it before the commit lands. Claude Code hooks prompt the agent; pre-commit and CI run the same check for every other harness.

## Install

**Claude Code** (skills, hooks, and the `chief` CLI on the agent's PATH):

```text
/plugin marketplace add getmykhan/translator-in-chief
/plugin install translator-in-chief@translator-in-chief
```

<details>
<summary><b>Other agents</b> (Codex, Cursor, Gemini CLI, Copilot and others via <code>npx skills</code>)</summary>

```sh
npx skills add getmykhan/translator-in-chief -y --agent codex   # or cursor, gemini-cli, github-copilot
git clone https://github.com/getmykhan/translator-in-chief ~/.translator-in-chief
export PATH="$HOME/.translator-in-chief/bin:$PATH"   # puts `chief` on PATH
```

You get the skills and the CLI. The Claude Code hooks don't apply, so lean on the CI gate and pre-commit below. Name your agent with `--agent`: without it, `-y` installs into every agent it detects, Claude Code included, and next to the plugin every skill shows up twice.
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
      - run: pip install -r requirements.txt  # whatever your source code imports: the gate runs it again
      - uses: getmykhan/translator-in-chief@v0
```
</details>

<details>
<summary><b>pre-commit</b></summary>

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/getmykhan/translator-in-chief
    rev: v0.7.2
    hooks:
      - id: chief-status   # fast: runs no code
      - id: chief-gate     # full replay, on pre-push
```

`chief-gate` runs at pre-push, which a plain `pre-commit install` skips. Install both hook types:

```sh
pre-commit install --hook-type pre-commit --hook-type pre-push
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

### Without an agent

The same loop by hand, for `py/billing.py` into a Rust crate:

```sh
chief init --canonical rust --canonical-dir crate --sources py
cargo new --lib crate --name canon   # `crate` is a Rust keyword, so name the package; the driver template imports canon
chief add py/billing.py --target crate/src/billing.rs
```

`chief add` writes `.chief/units/billing/unit.json`, with one input spec per argument inferred from type hints, and an empty `inputs.jsonl` next to it. Then:

1. Narrow the specs in `unit.json`. A float argument starts at `{"float": [-1000, 1000]}`, and most of those draws hit the source's error paths. Set the ranges your callers use.
2. Add edge cases to `inputs.jsonl`, one call per line: `{"fn": "split_evenly", "args": [100, 3]}`. Or let your tests supply them: `chief capture billing -- pytest tests/`.
3. `chief record billing` runs the source on every input and stores the answers.
4. Port the module into `crate/src/billing.rs` and add `pub mod billing;` to `crate/src/lib.rs`. Once per crate, write the driver at `crate/examples/chief_driver.rs` from the [Rust driver guide](skills/chief-translate/references/rust-driver.md). For any language without a bundled driver, `chief add` prints its guide.
5. `chief verify billing`, then `chief gate`.

`examples/quickstart` holds this setup finished, with Python and TypeScript sources.

## What a run looks like

[`examples/quickstart`](examples/quickstart) has two teams and one crate: billing writes Python (`py/shipping.py`), the web team writes TypeScript (`ts/labels.ts`), and both ship as Rust.

```console
$ chief record shipping
chief: recorded 659 cases from py/shipping.py
  parcels: 398 cases, 2 errors, 270 distinct answers
  quote_cents: 261 cases, 163 errors, 47 distinct answers

$ chief verify shipping
chief: crate/src/shipping.rs matches all 659 recorded cases; time in calls 0.1 µs/case vs source 0.7 µs/case (6.4x)
```

Swap Python's floor division for Rust's truncating `/` and the gate names the inputs that break:

```console
$ chief verify shipping
crate/src/shipping.rs: 140/659 cases differ (parcels 140)
  parcels[-5, 3]
    want {"ok": [1]}
    got  {"ok": [-2]}
  ...
```

The first Rust port of `labels.ts` used `split_whitespace()`. JavaScript's `\s` disagrees with it on two characters, and the gate caught both:

```console
$ chief verify labels
crate/src/labels.rs: 2/463 cases differ (labelLine 2)
  labelLine["﻿acme", 750]
    want {"ok": "ACME....................    0.8 kg"}
    got  {"ok": "﻿ACME...................    0.8 kg"}
  labelLine["acme\u0085corp", 2000]
    want {"ok": "ACME\u0085CORP...............    2.0 kg"}
    got  {"ok": "ACME CORP...............    2.0 kg"}

$ chief gate
  pass: labels (463 cases)
  pass: shipping (659 cases)
chief gate: pass (2 units, 0 problems)
```

## Skills

| Skill | Invoke | Use when |
|---|---|---|
| [`chief-setup`](skills/chief-setup/SKILL.md) | you, once per repo | choosing the canonical language, source folders, per-developer languages, exemptions, CI |
| [`chief-translate`](skills/chief-translate/SKILL.md) | the agent, on its own | code in one language has to land in the canonical one with identical behavior |
| [`chief-optimize`](skills/chief-optimize/SKILL.md) | the agent or you | a passing translation should get faster or more idiomatic without changing behavior |
| [`chief-view`](skills/chief-view/SKILL.md) | you | reading, reviewing, or changing canonical code in the language you know |
| [`chief-migrate`](skills/chief-migrate/SKILL.md) | you or the agent | bringing a whole repo in: plan it, then land one proven unit per commit |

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
| `chief capture billing -- pytest tests/` | turn your test run into recorded inputs |
| `chief plan` | scan the repo into `.chief/plan.json`: units, kinds, worlds, edges |
| `chief next` | the next unit to migrate, leaves first |
| `chief block billing --why "reason"` | park a unit in the plan; `chief block billing --clear` unparks it |
| `chief exempt FILE --why "reason"` | propose leaving a file in its language; the gate stays red until a person runs `chief exempt FILE --approve` |
| `chief exempt billing::render --why "reason"` | propose skipping one function or class a unit can't record; same sign-off |
| `chief impact FILE... [--names]` | which units re-verify when these files change; `--names` prints migrated units only |
| `chief why billing` | why a unit is not done, and what holds it up |
| `chief map [--out PATH]` | write `.chief/map.html`, the migration map, and print its path |
| `chief status` | what blocks a merge, without running code |
| `chief gate` | the full check CI runs; exit 1 on any problem |
| `chief me --lang python` | the language you work in, kept out of git |

## Whole stacks

A repo rarely holds one module. `examples/polyglot` carries six teams into one Rust crate in `dest/`:

| Team | Source | Kind | Destination |
|---|---|---|---|
| Orders | `services/orders` FastAPI + SQLite + payments upstream | service, world sqlite + http | `src/bin/orders_api.rs` (axum + rusqlite) |
| Web | `web/pricing.ts` | module | `src/pricing.rs` |
| Inventory | `inventory/` Go package | module | `src/inventory.rs` |
| Data | `jobs/daily_revenue.py` PySpark | command, tables | `src/bin/daily_revenue.rs` |
| Orchestration | `dags/nightly.py` Airflow | workflow | `src/bin/nightly.rs` |
| ML | `ml/churn/predict.py` + `weights.json` | module with assets | `src/churn.rs` |

A team runs six commands:

```sh
chief plan             # scan the repo: units, kinds, worlds, dependency edges
chief next             # the next unit, leaves first
chief capture UNIT -- COMMAND...   # inputs from your own tests
chief record UNIT      # run the source, store the answers
chief verify UNIT      # replay them against the port
chief gate             # the check CI runs
```

The sources import FastAPI, PySpark, Airflow and PyTorch, and the gate runs them again, so install those first. `docker build -f docker/e2e.Dockerfile -t chief-polyglot:dev .` builds an image with every package and toolchain the example needs.

`chief plan --apply` writes a unit dir for every planned unit, and the gate checks every unit dir in full, so commit one unit at a time. `chief impact FILE...` lists the units that re-verify when files change. `chief why UNIT` names what holds a unit up. An agent can propose an exemption but can't approve one: the gate stays red until a person signs it with `chief exempt FILE --approve`, and progress counts exempt units (`progress: 7/7 units migrated, 3 exempt`). The `chief-migrate` skill drives the loop for an agent, one commit per unit. CI builds an image with every toolchain, runs `chief gate` in `examples/polyglot`, and mutates one source file per kind to check that the gate fails on that unit and on everything that depends on it. Guides cover [web, databases, dataframes, Airflow and ML inference](skills/chief-translate/references/frameworks/).

### The migration map

`chief map` writes the whole migration to one HTML file and prints its path. The file needs no server and no network, so you can open it straight from disk or attach it to a PR:

```sh
chief plan
chief map               # prints the path to .chief/map.html
open .chief/map.html    # xdg-open on Linux
```

![chief map on examples/polyglot partway through: 3 of 7 units migrated, 3 exempt, one ready, one blocked](.github/map.png)

Each column is a dependency depth: a unit sits one column right of its deepest dependency, so you port left to right. The color shows where each unit stands right now: done, ready, needs world, waits, blocked, needs a person, or exempt. Click a unit to see its files, its target, what it needs, and which units a change to it reaches. The map is a snapshot, so run `chief map` again after each unit lands. `chief init` adds `.chief/map.html` to `.gitignore`.

## Languages

| | Source (bundled driver) | Canonical |
|---|---|---|
| Python | ✅ | ✅ |
| TypeScript, JavaScript | ✅ | ✅ |
| Rust, Go | [driver template](skills/chief-translate/references/drivers/README.md) | ✅ (config presets) |
| C and C++ | [driver template](skills/chief-translate/references/drivers/README.md) | source only |
| Haskell, Swift | no | [driver template](skills/chief-translate/references/drivers/README.md), destination only |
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

A green gate means the translation gives the same answer as the original on every recorded case. It doesn't prove equivalence on inputs nobody recorded. Wide input specs, hand-picked edge cases, and `chief-optimize`'s deliberate-bug check narrow that gap; they don't close it. Code that reads clocks, randomness, the network, or files needs those passed in as arguments, or a world block, before chief can record it. An answer chief failed to capture, such as an object its driver can't encode, never counts as a match.

## Privacy

chief makes no network calls and sends no telemetry. Recording, replay, and the gate run on your machine or your CI runner. Code chief runs to record or verify never sees your cloud credentials: chief strips `AWS_*`, `AZURE_*`, `GOOGLE_*`, `GCLOUD_*` and `CLOUDSDK_*` first, so a recording can't touch a live account.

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
