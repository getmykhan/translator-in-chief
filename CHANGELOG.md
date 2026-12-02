# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.4.2] - 2026-12-01

Upgrading from 0.4.1: nothing to change. `chief status` and `chief gate` may print new `warn:` lines for inputs not recorded yet, and `chief record` for calls a new recording drops. The gate still passes on both; 0.5 will not. `chief exempt --approve` now refuses when it finds no name to sign with.

### Added
- `chief status` and `chief gate` warn when a unit's inputs hold calls its recorded cases do not, as after `chief capture`, and name one. `chief record` clears it.
- `chief record` warns when a new recording drops calls the last one held: a port that breaks on them would pass from then on.
- `chief add` prints the driver guide when the target language has no bundled driver.
- `chief init` adds `!/.chief/`, and the same line for the canonical dir, when `.gitignore` would hide them, as a `/*` rule does.
- README: a "Without an agent" walkthrough, the pre-push hook install, `--agent` for `npx skills add`, a dependency step in the CI snippet, and the packages the polyglot example needs.

### Changed
- `chief gate` reports one problem per cause. An edited source gets only "changed since its cases were recorded". A source that cannot start gets "the source did not run" and the fix. An unchanged source that answers differently gets all three causes: an edited `cases.jsonl`, nondeterministic code, or a different environment.
- `chief record` leaves `cases.jsonl` untouched when the answers did not change, so re-recording no longer rewrites `cases.jsonl` and `verified.json` with a new timing.
- `chief plan` counts done units as done in its summary, the same as `status`, `why`, `next` and the map.
- `chief exempt --approve` refuses without a git `user.name` or `$USER` instead of signing as "unknown".
- Counts read "1 unit", "1 case", "1 problem".

### Fixed
- A workflow whose shape command crashes shows the command's stderr and "make the command run here" instead of advice about the shape JSON.
- The JavaScript driver lists a CommonJS `module.exports = fn` file once, as `default`, instead of twice.
- `chief capture` with a test command that is not installed says so (exit 127) instead of suggesting a PYTHONPATH problem.
- The example `.gitignore` files cover `.chief/map.html`, and the quickstart's covers `crate/Cargo.lock`.

## [0.4.1] - 2026-12-01

Upgrading from 0.4.0: nothing to change. `chief record` and `chief gate` may print new `warn:` lines for functions whose recorded cases all fail; the gate still passes on them, and 0.5 will not.

### Added
- `chief record` and `chief gate` warn when every recorded case of a function or command fails: its success path never ran, so a port that breaks it would still pass. The gate still passes on it for now. On a real Flask app this flagged whole modules whose every call raised because their storage was never set up while recording.

### Changed
- `chief plan` treats a clock read like randomness: it warns `nondeterministic: clock; pass it in as an argument` and no longer adds a `clock` world. libfaketime reaches only programs that read the time through the C library on Linux, so a Go or statically linked target kept the real time and never matched. A `clock` world you already wrote keeps working.
- The README shows `chief map` with a screenshot, and the `chief-migrate` skill runs it after `chief plan --apply` and again before the final report, so the developer gets the map's path both times.

### Fixed
- `chief plan` finds clock reads in Go (`time.Now()`), JavaScript and TypeScript (`new Date()`) and Python (`date.today()`, `datetime.today()`, `time.time_ns()`).
- `chief next` no longer hands out a ported unit whose only open items are skips a person must approve. `chief why` and the map show it as `needs-approval` with the command to run, units that depend on it go ahead, and an empty queue names the units waiting on a person.
- `chief gate` and `chief status` report a blocked unit as `blocked: <reason>` instead of its TODO markers and missing target. The gate stays red on it.

## [0.4.0] - 2026-11-30

Upgrading from 0.3: an exemption in `.chief/config.json` is now a proposal until a person signs it, so run `chief exempt PATH --approve` for each one. Then run `chief gate`: it now runs the canonical language's tests and refuses answers a driver could not record, and `chief status` names what to fix.

### Added
- Unit kinds beyond modules: `service` (HTTP, one world per session), `command` (table inputs and outputs) and `workflow` (an Airflow shape exporter).
- Per-case world: sqlite, files, http fakes, env and clock, plus Postgres through `psql`. Chief checks that a recording is deterministic.
- Wire protocol v2: list mode receives the unit, mismatch reports name the first differing path, and values gain `$table`, `$tensor`, `$time`, `$date` and `$map`, plus `compare.ignore`.
- `chief plan` scans the repo into `.chief/plan.json` (units, kinds, worlds, packages, edges); `chief next` hands out leaves first; `chief block` parks a unit with a reason. The ratchet waives only planned files.
- `chief impact` lists the units that re-verify when files change, and `chief why` says what holds a unit up.
- `chief map` writes the migration map as one offline HTML file: units by dependency depth, live status, and what a change reaches.
- `chief capture` turns a team's own test run into recorded inputs, with a recording proxy for upstream calls.
- Driver templates for Go, C and C++, Haskell and Swift, each proven against the quickstart.
- Framework guides for web, databases, dataframes, Airflow and ML inference.
- `chief-migrate` skill: plan, apply, then loop over `chief next`, one commit per unit.
- `chief block UNIT --clear` unparks a blocked unit.
- Polyglot proof in `examples/polyglot`: six teams across FastAPI, TypeScript, Go, PySpark, Airflow and PyTorch land in one Rust crate. A CI job runs the gate, and an end-to-end test mutates one source per kind and expects the gate to fail on that unit and its dependents.
- `chief exempt PATH --why TEXT` proposes an exemption and `--approve` signs it with your git name and the date. An unsigned exemption, or a unit marked exempt by hand in `.chief/plan.json`, keeps the gate red: an agent can propose one, only a person can waive a file. `progress` counts exempt units.
- `chief exempt UNIT::NAME` skips one function or class a unit cannot cover, so the rest of the file still ports. The gate's pass line lists the skips.

### Changed
- A configured language now merges over chief's built-in entry. An existing `rust` or `go` config without `test` now runs `cargo test` or `go test` in the gate.
- `chief add` builds the language first, then lists the API, and shows a build failure.
- `progress` counts a migrated unit that has no `verified.json` stamp, matching what the gate counts.
- `chief plan` exempts test files (`test_*.py`, `*_test.py`, `conftest.py`, `*_test.go`, `*.test.ts`, `*.spec.ts`, `*.test.js`, `*.spec.js` and anything under `__tests__/`). Tests stay native; `chief capture` turns them into cases.
- `chief impact --names` prints only units that have a unit dir, so `xargs -n1 chief verify` runs clean. The text output marks the others `(planned)`.
- chief removes cloud credentials (`AWS_*`, `AZURE_*`, `GOOGLE_*`, `GCLOUD_*`, `CLOUDSDK_*`) from every recorded and verified run, so a recording cannot reach a live account. Builds, the canonical tests and `chief capture` keep them.
- `chief plan` exempts browser and vendored code (`static/`, `vendor/`, `third_party/`, `*.min.js`), files under a `tests/` directory, and package `__init__.py` files that only import, with no sign-off needed.
- The Stop hook and the chief-migrate skill keep a migrating agent on `chief next` until nothing is left. It blocks what it cannot finish and saves questions for its final report, instead of stopping after the first unit to ask.
- `chief plan` marks a unit that imports a cloud SDK (boto3, google.cloud, azure, redis, pymongo, kafka, or their npm and Go equivalents) needs-world and tells you to record against an emulator.

### Fixed
- A plan unit keeps its identity by files. `chief plan` names it after the unit dir that covers its files, then after the old plan unit with the same files, so a `chief add` unit from 0.3 keeps its name and a new file never takes a migrated unit's name.
- A source or target path that exists is literal: `ts/routes/[id].ts` no longer reads as a glob.
- A value that only looks like a v2 tag, such as a Mongo `$map` stage or a bad `$time`, compares as a plain object. `chief record` and `chief gate` no longer crash on it.
- A module unit with several source files records every file and checks coverage for each. `chief plan --apply` stops when two of its files export the same name.
- `chief status` names a unit's unfilled `TODO` markers. An unfilled world used to report "source is missing".
- `chief status` goes red when a file a unit depends on through the plan changes, not only the unit's own source.
- The gate refuses recorded `chief:unencodable`, `chief:missing` and `chief:protocol` answers. Two drivers that both failed to encode a value used to match, so the case passed without seeing anything.
- The Python driver imports a module inside a package by its dotted name, so the package's own imports work without setting PYTHONPATH.
- Go builds skip VCS stamping. A CI checkout owned by another user used to fail `go build` before chief ran a single case.

## [0.3.0] - 2026-11-28

### Added
- `chief` CLI (stdlib Python 3.9+): `init`, `add`, `record`, `verify`, `status`, `gate`, `me`, `hook`.
- Wire protocol v1 with drivers for Python, JavaScript and TypeScript, and a Rust driver template.
- Input specs with edge-biased random generation; `chief add` infers specs from Python type hints.
- Gate integrity check: `chief gate` re-runs the source on every stored case, so hand-edited
  expectations fail.
- Skills: `chief-setup`, `chief-translate`, `chief-optimize`, `chief-view`.
- Claude Code hooks: session context, a note on every non-canonical edit, and a Stop hook that
  holds the session while the gate is red.
- GitHub Action (`action.yml`) and pre-commit hooks (`chief-status`, `chief-gate`).
- Benchmark: nine problems in three tiers, baseline vs. plugin, scored by a held-out oracle in Docker.
- Quickstart with two source languages: a Python and a TypeScript module carried into one Rust crate.

[0.4.2]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.4.2
[0.4.1]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.4.1
[0.4.0]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.4.0
[0.3.0]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.3.0
