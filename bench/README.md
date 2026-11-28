# Benchmark

Does Translator in Chief make a coding agent's cross-language ports more correct? Each run hands a
headless agent one module written by a "team" in Python or TypeScript and asks for a Rust port behind
a fixed API. A held-out oracle then grades the Rust on inputs the agent never saw.

## Problems

| Tier | Problem | Source | What makes it hard |
|---|---|---|---|
| easy | `e1-money` | Python | floor division, round-half-even, NaN range checks, `abs(i64::MIN)` |
| easy | `e2-slug` | TypeScript | negative `slice`, non-ASCII lowercasing, fallback quirks |
| easy | `e3-luhn` | Python | `isdigit()` accepts Arabic-Indic digits and superscripts; `int()` accepts only some |
| medium | `m1-bucket` | Python | stateful scenarios, `round(x, 6)`, backwards clocks, infinities |
| medium | `m2-semver` | TypeScript | `Number()` precision past 2^53, ASCII-only `\d`, U+FEFF trimming |
| medium | `m3-invoice` | Python | `Decimal` parsing grammar, `-0.00`, half-up vs half-even rounding |
| hard | `h1-cron` | TypeScript | `Number("")` is 0, hex and exponents, Vixie day-of-month/day-of-week rules, calendar math |
| hard | `h2-expr` | Python | an interpreter with Python numerics: big ints, float floor-mod, exact int/float compares, overflow errors |
| hard | `h3-buffer` | TypeScript | UTF-16 offsets, undo/redo, ASCII `\w`, surrogate splits |

Each problem folder holds the source, `problem.json` (the Rust API and the traps), and `oracle/`.
The agent sees only the source file, the API, and a fresh Rust crate.

## Arms

| Arm | What the agent gets |
|---|---|
| `baseline` | the prompt and the repo; no plugin |
| `plugin` | the same, plus the Translator in Chief plugin; the repo was set up with `chief init` |
| `plugin-notraps` | the plugin without `references/traps.md` (ablation) |

The prompt is identical across arms and never mentions the plugin. In the plugin arm, the agent finds
it through the skill descriptions and the session hook.

## Grading

`score.py` runs in the bench container after the agent stops:

1. `oracle/gen.py` produces 1,500+ inputs with seed 9001: adversarial cases first, then random ones.
   Neither the agent nor chief ever sees this seed.
2. The pristine original source answers every input through the bundled drivers.
3. The oracle harness (`oracle/prelude.rs` plus the problem's `driver.rs`) is compiled into a copy of
   the agent's crate. It calls the fixed API, so the agent's own tests and drivers play no part.
   It parses inputs with serde_json's `float_roundtrip` feature: the default parser can read a float
   one ULP off and hand the port an input the source never saw.
4. Answers compare with chief's comparator. Errors match on presence (the API returns
   `Result<_, String>`), and panics count as wrong. `h2-expr` compares strictly: `2` is not `2.0`.
5. Expected answers containing a lone UTF-16 surrogate are excluded and counted as
   `unrepresentable`: no Rust `String` can hold them.

The plugin arm also records the verdict of `chief gate`, so we can see whether the gate ever passed
code the oracle failed.

## Isolation

- The agent runs on the host in Claude Code's Bash sandbox: writes only inside its workspace, network
  only through the Docker socket.
- `python3`, `node`, `cargo` and `chief` resolve to wrappers that run inside a per-run container
  (`bench/Dockerfile`: Rust stable, Node 24, Python 3.13).
- `--setting-sources project,local` keeps the operator's personal plugins and hooks out of the run.
- Transcripts are scanned for any read of the oracle files (`oracle_peeks` in the results).

## Limits

- One author wrote the problems, the oracle, and the plugin's `traps.md`. The traps file names
  pitfalls these problems contain, so the `plugin-notraps` arm exists to measure its share.
- n is small: one run per problem and arm unless `--reps` says otherwise.
- The agent model is the CLI default at run time; `results/summary.json` records which.
- The first full run graded with serde_json's default float parser. It misread inputs by one ULP and
  failed 16 correct `m1-bucket` cases in both arms. `run.py rescore` regraded every run with the
  fixed oracle; the published numbers are the regraded ones.

## Run it

```sh
docker build -t chief-bench:dev bench
python3 bench/run.py selftest                       # oracles compile; sources run
python3 bench/run.py run --problems e1-money        # one problem, both arms
python3 bench/run.py run --arms baseline plugin --jobs 3
python3 bench/run.py rescore                        # regrade finished runs after an oracle fix
python3 bench/run.py report                         # writes results/summary.json
```

Runs draw on your agent's usage limits. A full pass is 18 agent sessions.
