# Agent rules

Project: an agentic AI layer on top of Odoo (abandoned carts, retention). Read [docs/00-vision.md](docs/00-vision.md) for the goal.

## Start every task here

1. Read [docs/STATUS.md](docs/STATUS.md): the next action and open questions.
2. Read [docs/process.md](docs/process.md): the full process rules. This file only lists the hard ones.
3. Find the GitHub issue for the task. No issue, no work: ask the owner or create one first.

## Hard rules (never break)

- Never push to `main`. Work on branch `<type>/<issue>-short-slug` (for example `fix/218-order-numbers`; types in `scripts/check_traceability.py`). Open a PR with `Closes #<issue>`. Every commit has `Refs #<issue>`. PRs are squash-merged.
- If it is not written in a file in this repo, it does not exist. Do not rely on chat or memory.
- Do not use a price, model name, limit or version from memory. Use a verified row in [docs/facts-register.md](docs/facts-register.md), or verify it first.
- Decisions go in an ADR in [docs/adr/](docs/adr/). Never edit an accepted ADR. Write a new one that supersedes it.
- Update `docs/STATUS.md` in every PR.
- Never commit secrets. All data is synthetic. The agent runtime never writes directly to the Odoo database: it reads with a read-only database role, and runtime state changes go through the supported Odoo API/worker path. A local setup fixture may create synthetic data through Odoo's supported API only in an isolated development instance: the local one or the isolated AWS MVP instance (synthetic data only, `docs/runbooks/aws-mvp.md`). Never seed through SQL or target a real/shared Odoo instance.
- The LLM never decides money. Discount limits are enforced in code and tested.
- Long-running or side-effecting commands follow the project-wide preflight, progress, failure, and report rules in `docs/process.md`; do not launch the full operation before its documented preflight.
- Plan mode does not edit repo files. Edits, commits, and PRs happen only after the plan is approved.
- After a failure, use the `incident-review` skill before calling it fixed. The register `docs/pitfalls.md` is public: no secrets, identifiers, addresses, names, or open security weaknesses.
- Do not invent facts or results. Say "unknown" and add it to the open questions.
- Docs are in English, simple words, technical terms kept as they are. Arabic only for customer-facing UI and messages, test data and optional summaries.

## Commands

- `make setup`: syncs locked development tools and installs the pre-commit hook.
- `make ci`: runs all checks, same as GitHub Actions.
- Python toolchain: 3.14 only (`>=3.14,<3.15`); dev dependencies are in `pyproject.toml` and `uv.lock`.

## Skills

Skills live in `.claude/skills/`. Invoke the one that matches the task with the `Skill` tool:

- `pr-workflow`: issue, branch, commit, PR, merge, cleanup.
- `adr`: write or supersede an architecture decision.
- `spec-writing`: write a feature spec with invariants.
- `verify-facts`: check a volatile fact and record it.
- `rag-eval`: retrieval corpus, labels, benchmark, and report rules.
- `local-test-db`: throwaway PostgreSQL for `pytest` and `make ci`.
- `architecture-diagrams`: C4 levels, notation, and the check of every arrow against code or Terraform.
- `incident-review`: root cause after a failure, a guard for the whole class, and a public-safe row in the pitfalls register.
- `security-audit`: free security checks, then the read-only `security-reviewer` agent; findings stay private.
- `docs-audit`: free document checks, then the read-only `docs-reviewer` agent, which compares claims with the code.
- `pitfall-check`: before a deploy, an AWS or workflow change, a paid run or a live session, run the guards of the past mistakes that apply.
- `observability`: PII-safe spans, metrics, and logs; allowlist, naming, caps, and export checks.

More skills (Odoo adapter, infra and deploy, release) are added when the first issue needs them. Claude Code reads this file through `CLAUDE.md`; path-scoped rules are in `.claude/rules/`.
