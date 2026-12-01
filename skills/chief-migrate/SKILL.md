---
name: chief-migrate
description: Use when a whole repo or a whole stack has to move into one destination language, many teams or languages are converging on one codebase, a developer says "migrate this repo", or `chief status` is red after `chief plan`.
---

# chief-migrate

Move every unit of a repo into the canonical language, one proven unit at a time. `chief plan` finds the units and their order; `chief next` hands them out; `chief gate` signs off.

`chief` is on PATH when the plugin is installed. If it is not, run `python3 <plugin-dir>/bin/chief`. A repo with no `.chief/config.json` starts with the chief-setup skill.

## Steps

1. **Plan.** `chief plan` writes `.chief/plan.json`; read it. (`chief plan --dry-run` prints counts and writes nothing.) For each unit check `kind` (module, command, service, workflow), `status`, `why`, `target`, `packages` (for one with `dest: null`, pick the canonical-language library that does the job or write that piece yourself, and name the choice in the unit's commit; see [packages.json](../../chieflib/packages.json)) and `warnings`.
2. **Fix the plan.** The plan marks training code, test files, browser and vendored code (`static/`, `vendor/`, `*.min.js`) and import-only package `__init__.py` files `exempt` by itself; none needs a config entry. A target path you want elsewhere gets edited in `plan.json` with `"keep": true`; a kept unit survives later `chief plan` runs. For a single file the plan cannot port, propose an exemption: `chief exempt FILE --why "reason a reviewer can judge"`. The gate stays red on it until a person runs `chief exempt FILE --approve`; never pass `--approve` yourself.
3. **Apply.** `chief plan --apply` writes a `unit.json` for every planned unit. Then run `chief map` and give the developer the path it prints: `.chief/map.html` shows every unit by dependency depth with its status, and opens from disk in a browser.
4. **Prepare the world.** Spark, Airflow and torch units run in the image from `docker/e2e.Dockerfile`. Postgres units need `psql` and `CHIEF_PG_ADMIN_URL`. A unit with a `nondeterministic: clock` warning takes the time as an argument. See [world.md](../chief-translate/references/world.md).
5. **Loop on `chief next`.** It prints the next unit: leaves first, dependencies done, blocked units and units waiting only on a person's approval skipped. For that unit:
   1. Fill the `TODO`s in `unit.json` (specs in the chief-translate skill; the unit kind in [kinds.md](../chief-translate/references/kinds.md)).
   2. Where the team has tests, `chief capture UNIT -- <their test command>`.
   3. `chief record UNIT`.
   4. Translate and write the driver, using the guide for the unit's stack in [frameworks/](../chief-translate/references/frameworks/web.md) and [drivers/](../chief-translate/references/drivers/README.md).
   5. `chief verify UNIT` until it matches.
   6. Commit the unit alone: `git add` its files and `.chief/units/UNIT`, one commit per unit, never two units together.
6. **Block what cannot pass.** `chief block UNIT --why "reason"` parks the unit and `chief next` moves on. State the behavior the canonical language cannot represent. `chief block UNIT --clear` puts it back in the queue.
7. **Gate.** `chief gate` gates every unit that has a unit dir, so a blocked unit keeps it red with its reason (`blocked: ...`). Only exemptions a person approved are waived. Run it once the queue is empty; `chief next` then lists the units waiting on a person.
8. **Report.** Run `chief map` again and start the report with the path it prints. Then give four lists: migrated, blocked (each with its reason and the gate's FAIL lines for it), exemptions waiting for approval (each with its reason), and approved exemptions. For each blocked unit a person decides: finish it later, or approve an exemption for its files (`chief exempt FILE --approve`), delete `.chief/units/UNIT` and run `chief plan`.

## Rules

- Planned files come from `chief plan --apply`; `chief add` is for files outside the plan.
- The plan keeps inference, Spark jobs (command) and DAGs (workflow) as units, so a hand exempt names single files, never a directory or glob.
- Only `chief record` writes `cases.jsonl`.
- Work until `chief next` has nothing left. Never stop mid-run to ask: block the unit (`chief block UNIT --why`) or propose the exemption, move on, and put every decision for the developer in the step 8 report.
- Exempting is the developer's decision. Propose with `chief exempt FILE --why` and keep going; the proposal waits in your report. A file you can port with effort is a unit, not an exemption. When only a few of a file's functions can't be recorded, port the rest and propose skips for those (`chief exempt UNIT::NAME --why`, see [kinds.md](../chief-translate/references/kinds.md)).
- Use `chief why UNIT` when a unit stays pending after its dependencies are done.

## Done means

- `chief gate` prints `pass`, or is red only on blocked units and unapproved exemptions, each in the report with its reason.
- The report lists migrated, blocked and exempt units with reasons.
- Each migrated unit has its own commit.
