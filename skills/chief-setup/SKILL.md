---
name: chief-setup
description: Use when setting up Translator in Chief in a repository, choosing or changing the canonical (destination) language, adding a team's source language or directory, recording which language each developer works in, exempting library-bound code, or wiring the chief gate into CI and pre-commit.
---

# chief-setup

Make a repo a Translator in Chief repo: one canonical language that ships, any number of source languages that people write in, and a gate that keeps them equivalent. Run once per repo; rerun pieces when the team changes.

`chief` is on PATH when the plugin is installed. If it is not, run `python3 <plugin-dir>/bin/chief`.

## Steps

1. **Ask the developer** three things, unless they already said: the canonical language, where the canonical project lives (`crate`, `.`), and which directories hold code that must be translated in (`py`, `ts`, `services/pricing`).
2. **Initialize.** `chief init --canonical rust --canonical-dir crate --sources py ts`. This writes `.chief/config.json` and ignores `.chief/local.json` and `.chief/views/`.
3. **Plan an existing repo.** `chief plan` writes `.chief/plan.json` with every unit, its kind and its target. The chief-migrate skill takes it from there.
   **Check the toolchains.** Run each configured `build`/`driver` command's tool once (`cargo --version`, `python3 --version`, `node --version`). TypeScript sources need Node 22.18 or newer. World prerequisites: Postgres units need `psql` and `CHIEF_PG_ADMIN_URL`.
4. **Record the developer's language.** `chief me --lang python`. Each person sets their own; it stays out of git.
5. **Exempt what must run natively**, with a reason the reviewer can judge: `chief exempt "py/models/*" --why "PyTorch training; ships as its own service"`. A person signs each one with `chief exempt "py/models/*" --approve`, which records their git name; until then the gate stays red. Put `.chief/ @your-team` in CODEOWNERS so every exemption gets a reviewer.
6. **Add a language chief does not know** (Kotlin, Swift, Java) under `languages` with `ext`, `driver`, and optional `build`, `test`, and `cwd`. The driver contract is in `skills/chief-translate/references/protocol.md`. Authors of a non-Rust driver start at `skills/chief-translate/references/drivers/README.md`.
7. **Wire the gate**, after asking the developer:
   - GitHub Actions, in `.github/workflows/chief.yml`:
     ```yaml
     on: pull_request
     jobs:
       gate:
         runs-on: ubuntu-latest
         steps:
           - uses: actions/checkout@v7
           - uses: dtolnay/rust-toolchain@stable   # whatever the canonical language needs
           - uses: actions/setup-node@v7
             with: { node-version: 24 }
           - uses: getmykhan/translator-in-chief@v0
     ```
   - pre-commit, in `.pre-commit-config.yaml`:
     ```yaml
     repos:
       - repo: https://github.com/getmykhan/translator-in-chief
         rev: v0.6.1
         hooks: [{ id: chief-status }]
     ```
8. **CI image for heavy stacks.** Spark, Airflow and torch units run in the image built from `docker/e2e.Dockerfile`; use it as the CI job's container.
9. **Report** the config you wrote and the output of `chief status`. Untranslated files show up as pending; the chief-translate skill clears them.

## Config reference

| Key | Meaning |
|---|---|
| `canonical` | language every unit ends up in |
| `sources` | directories `chief plan` groups into units. The gate checks source-language code in the whole repo: a file outside `sources` fails until a person approves an exemption, so leaving a folder out never waives it |
| `exempt` | glob → `{"why", "approved_by", "approved_on"}`; matching files may stay in their language. A bare reason string is a proposal and keeps the gate red |
| `languages.<name>` | `ext` list, `driver` command, optional `build`, `test`, `cwd`, `syntax`; `{file}`, `{unit}`, `{root}`, `{chief}`, `{cwd}` (the language's folder) are filled in; the driver runs from the original code's folder. `syntax` (`comment`, `block_comment`, `strings`, `long_strings`) lets `chief record` see that an edit touched only comments or blank lines; Python, JavaScript and TypeScript have one built in |
| `block_stop` | `false` stops the Claude Code Stop hook from holding a session open while the gate is red (default `true`) |
| `timeout` | seconds per build or driver run (default 600) |
