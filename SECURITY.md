# Security

## What chief runs

`chief record`, `chief verify` and `chief gate` execute code: the source modules, the canonical
build, and the driver commands in `.chief/config.json`. Treat that file like a Makefile. Review
changes to it in pull requests, and run the gate on untrusted forks only in an isolated CI job.

The Claude Code hooks never execute project code. They read `.chief/` and hash files.

Nothing leaves your machine. chief has no network calls and no telemetry.

## Reporting a vulnerability

Open a private report through GitHub's "Report a vulnerability" button on this repository.
Please include the chief version (`chief --version`) and a minimal reproduction.
