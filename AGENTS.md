# Working on translator-in-chief

- Layout: `bin/chief` (entry point), `chieflib/` (the CLI), `drivers/` (protocol drivers), `skills/` (Agent Skills), `hooks/`
  (Claude Code hooks), `action.yml` (CI gate), `bench/` (benchmark), `examples/quickstart/`.
- Test: `python3 -m unittest discover tests`. Lint: `ruff check`.
- Stdlib only in `bin/chief`, `chieflib/` and `drivers/`; Python 3.9 compatible (no `match`, no `X | Y` at runtime).
- The wire protocol in `skills/chief-translate/references/protocol.md` is a contract. Change the
  drivers, the Rust template and the doc together.
- Keep `__version__`, `plugin.json` and `CHANGELOG.md` in step; `tests/test_repo.py` checks it.
