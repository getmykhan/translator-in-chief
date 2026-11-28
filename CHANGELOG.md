# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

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

[0.3.0]: https://github.com/getmykhan/translator-in-chief/releases/tag/v0.3.0
