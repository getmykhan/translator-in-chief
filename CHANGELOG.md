# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

Upgrading: run `chief record` on any unit whose JavaScript or TypeScript source returns class instances. Chief now sends only their public fields, so the gate fails on those units until you do. If a unit skips a function because it returns an object, drop the skip and record again.

### Added

- Chief records objects that functions hand back. A class instance travels as its public fields: names that do not start with `_`, minus methods. Python reads attributes and `__slots__`, JavaScript and TypeScript read own fields, and the Go driver template sends a struct's exported fields under their `json` tags. Before, Python refused such a value, and a port could only skip the function.
- A scenario can start from what a function returns: `{"fn": "open_ledger", "args": [...], "ops": [...]}`, generated from a function entry with `"methods"`. A step can also call into what an earlier step returned, `[method, args, n]`, so a factory's product gets checked through its own methods. The Python and Node drivers and the Go and Rust templates handle both.

### Changed

- When chief looks for an input that shows a source change, it varies a scenario step's arguments, never its method or the step it calls into.
- The Go driver template sends `time.Time` as `$time`. The C template answers `chief:missing` for a function scenario instead of the function's plain result.

### Fixed

- `chief record` no longer dies when one input's answer is huge. On humanize, a number from the team's tests landed in `intcomma`'s precision argument and asked for a billion decimals, and the run ran out of memory. An answer past 1 MB of JSON, or one that runs out of memory, now answers `chief:too-large`, and `chief record` leaves that input out and names it.

## [0.7.2] - 2026-12-18

### Changed

- Chief tells a porting agent what it may change: translations (files a unit targets) and their own tests. Code no unit targets belongs to the team that writes it by hand. When a port makes that code's tests fail, the agent leaves the code and its tests alone and tells the developer which tests fail and which unit's change broke them. If a port renames something that code uses, the agent keeps the old name working in the translation. Chief says this in the note it adds when an agent session starts, so the agent reads it before it edits, and again when `chief gate` fails on the canonical tests. The chief-translate skill carries the same rule.

## [0.7.1] - 2026-12-14

Upgrading: if you recorded on a machine set to a time zone other than UTC, run `chief record` on any unit that `chief gate` now fails. Recordings made in CI or in Docker already used UTC and need nothing.

### Fixed

- Chief runs every program in the UTC time zone: recording, the gate, your tests and builds. Before, a unit that formats a local date recorded one answer on a laptop in Chicago and another in CI, and the gate failed on a change nobody made. On validator.js, `toDate` failed the gate on Chicago time. A unit that needs another time zone can set `TZ` under `env` in its `world` block.

## [0.7.0] - 2026-12-14

Upgrading: run `chief record` on each module unit once. Until you do, `chief gate` fails with "inputs not recorded yet", because chief now calls each function with more values than your last recording holds.

### Changed

- Chief reads your test files for values. It finds the block of a test that names a unit's file or one of its functions, takes the strings and numbers written there, and calls each function with the ones that fit its argument types. Chief reads a test as text, so this works for tests in any language, Haskell included. On validator.js it caught a port that rejected US dates like `08/04/2011`.
- Chief knows test files in more languages: a `Tests` folder, a folder ending in `.Tests`, and names like `user_spec.rb`, `foo_test.exs` or `test_foo.rb`. The plan exempts them and the gate skips them, as it already did for Python, JavaScript and Go tests.

## [0.6.1] - 2026-12-11

### Fixed

- `chief record` ran the version recorded before in a copy of the repo made of links back to your files. Node follows a link to the real file, so a script or module reached through an unchanged file loaded today's source instead, both sides answered alike, and chief asked for an input or `--same` on a change that showed. The copy now holds real copies of the files git tracks; folders git does not track, such as `node_modules`, stay links.

## [0.6.0] - 2026-12-09

Upgrading: nothing to change until a source changes. After that, `chief record` may find a call that answers differently where 0.5 asked for an input or `--same`; the call joins the recorded cases, so the port has to match it before the gate passes.

### Changed

- When no recorded input shows a source change, `chief record` looks for one itself. It tries up to 2,000 calls that each move one value of a recorded call: a space before, after or inside a string, a number one up or down, or a string or number the change added. Calls that answer differently on the old and new source, the same way on a second run, join the recorded cases, and `--same` does not apply to that change.

## [0.5.1] - 2026-12-06

### Fixed

- `chief record` no longer asks for an input that shows the change, or for `--same`, when a source changed only in comments, blank lines or spaces at line ends. Python, JavaScript and TypeScript sources read this way; strings stay as written, so a changed docstring or template still counts. A language you add under `languages` can do the same with a `syntax` entry; without one, chief compares the files byte for byte.
- When the version a recording came from fails to run, `chief record` no longer also says git lacks it.

## [0.5.0] - 2026-12-02

Upgrading: a port's driver now runs from the original code's folder. A custom language whose `driver` reaches its files with a relative path (`./chief_driver`, `cabal run`) needs `{cwd}` instead, as in the driver guides. A command, service or workflow unit with `target_cwd` set apart from `source_cwd` now fails the gate until both name the same folder. `chief gate` and `chief status` now fail a unit whose inputs hold calls its cases do not (0.4.2 printed a `warn:` line), and a unit whose every case of some function fails, and the new literal inputs count: run `chief record` on each unit they name. A source change that no recorded input shows now fails the gate too; add an input that shows it, or `chief record UNIT --same` for a refactor. Code in the source language outside `sources` now fails the gate: add its folder to `sources`, or have a person approve an exemption (`chief exempt 'bin/*' --why TEXT`, then `--approve`).

### Changed
- `chief init` writes only the canonical language's folder under `languages`, so chief's built-in build, test and driver commands keep their fixes. A config that still holds the Rust or Go driver an earlier `chief init` copied in loads today's driver; no edit needed.
- When a source changes, `chief record` runs the version the last recording came from (found in git by its hash, in a symlinked copy of the repo so your files stay put) on the same inputs. If no input answers differently, a port that never picked up the change would still pass, so the gate fails until an input shows the change or `chief record UNIT --same` says the behavior did not change. With no such version in git, chief says so and skips the check.
- `chief gate` checks source-language code across the whole repo, not only under `sources`. A file outside `sources` fails until a person approves an exemption, so narrowing `sources` no longer waives code nobody signed for. Tests and vendored code pass by chief's own rules, as in the plan, and files git ignores stay out.
- `chief gate` fails on a unit the plan marks blocked even before it has a unit folder, the same as one that has one.
- `chief gate` and `chief status` fail a unit with a function or command whose every recorded case fails: its success path never ran, so a port that breaks it would pass. Add an input that succeeds, or have a person approve skipping it (`chief exempt UNIT::FN`). 0.4.x printed a `warn:` line.
- `chief gate` and `chief status` fail a unit whose inputs or specs hold calls its recorded cases do not, as after `chief capture` or a new number in the source. The plan, `next` and the agent's stop hook count it as not done.
- `chief record` keeps the calls the last recording held and records them again against the current source, so coverage never shrinks by accident. Calls to a function the source no longer has go. 0.4.2 dropped the rest with a `warn:` line.
- The original and its port run from the same folder, so code that reads the working directory or a relative path answers alike on both sides. Before, the port ran from its own language folder (`dest`), and a correct port could fail while a wrong one built to match that folder passed.
- The built-in Rust and Go drivers build in the language folder and run from the original code's folder.

### Removed
- `world.clock`. libfaketime froze time only for programs that read it through the C library on Linux, so it missed Go, static binaries and macOS. A unit that still sets it fails the gate with the fix: pass the time in as an argument. The e2e image no longer installs faketime.

### Added
- `chief record --same`: the source changed but its behavior did not. `chief gate` names each unit recorded this way (`pass: UNIT (N cases; behavior declared unchanged with --same)`) until its source changes again, so a reviewer sees every one.
- Integer arguments also try the width limits where ports break: 2^31, 2^32, 2^53, 2^63 and 2^64, one below and one above, either sign, kept inside each spec. A Rust or Go port that overflows where Python does not, or a JS source that loses precision past 2^53, now shows up when the spec's range reaches that far.
- `chief record --drop` discards recorded calls the inputs no longer hold.
- Inputs from the source's own literals. chief tries each number written in a module's source, one below and one above, and its short quoted strings, crossed across each function's arguments and kept inside each spec (up to 200 calls per function). A port that gets a threshold like `weight > 1000` wrong now fails on 999, 1000 or 1001. `"count": 0` turns these off along with the random calls. Re-record to pick them up: `chief status` lists the units with new inputs.
- `chief add` widens each number range it writes to reach the largest number in the source, plus one, so recorded cases cross every threshold the code names.
- `{cwd}` in a language's `driver` command: the language's own folder.
- `chief gate` fails a command, service or workflow unit whose `target_cwd` differs from its `source_cwd`, and names the fix.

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

[0.7.2]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.7.2
[0.7.1]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.7.1
[0.7.0]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.7.0
[0.6.1]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.6.1
[0.6.0]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.6.0
[0.5.1]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.5.1
[0.5.0]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.5.0
[0.4.2]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.4.2
[0.4.1]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.4.1
[0.4.0]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.4.0
[0.3.0]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.3.0
