# Contributing

Thanks for helping. Issues and pull requests are welcome.

## Ground rules

- `bin/chief` and `drivers/` use the standard library only and run on Python 3.9+ and Node 22.18+.
  New dependencies need a strong reason.
- Every behavior change comes with a test in `tests/`. Run `python3 -m unittest discover tests`.
- Lint with `ruff check` (config in `pyproject.toml`).
- Skills follow the [Agent Skills spec](https://agentskills.io/specification): the `name` matches
  the folder, starts with `chief-`, and the `description` starts with "Use when". `tests/test_repo.py`
  enforces this.
- The version lives in `bin/chief` (`__version__`) and `.claude-plugin/plugin.json`; bump both and
  add a `CHANGELOG.md` entry.

## Adding a language

1. Write a driver that speaks the protocol in `skills/chief-translate/references/protocol.md`.
2. Add a default entry to `LANGUAGES` in `bin/chief`.
3. Add a round-trip test like `WorkflowTest` in `tests/test_chief.py`.
4. Add the language's traps to `skills/chief-translate/references/traps.md`.

## Running the benchmark

See `bench/README.md`. Runs draw on your coding agent's usage limits, so start with one problem.
