# Spec: Local and GitHub CI parity

- Issue: #8
- ADRs: ADR-0009
- Status: agreed

## Purpose

One command checks the repo locally and in GitHub Actions. The same pinned tools and checks must run in both places.

## Scope and non-goals

Scope: Markdown style, YAML/JSON/TOML syntax, GitHub Actions lint, offline local links, secret scanning, traceability, verified-fact freshness, and Python lint/type/test gates when matching files exist.

Non-goals: test live APIs, use paid services, validate external links over the network, or add application/runtime dependencies before the application exists.

## Invariants

| ID | Must always be true | Check |
| :-- | :-- | :-- |
| CI-1 | Local and GitHub CI run the same `make ci` command. | Workflow source and local run |
| CI-2 | Dependency versions are locked and workflow actions are pinned to immutable refs. | `uv sync --locked`; `scripts/check_workflow_security.py` |
| CI-3 | A feature branch is named `<type>/<N>-short-slug`; every branch commit says `Refs #N`; PR body says `Closes #N`. | `scripts/check_traceability.py`, `test_branch_name_has_a_type_and_an_issue` |
| CI-4 | No verified fact is older than 90 days; unknown facts remain visibly unverified. | `scripts/check_facts_freshness.py` |
| CI-5 | Python checks run when Python files exist and skip clearly when they do not. | Ruff, mypy and pytest runner scripts |
| CI-6 | Secret scans cover repository history and redact findings. | `scripts/scan_secrets.sh` |
| CI-7 | Link checks do not require network access. | `scripts/check_links.sh` with lychee offline mode |
| CI-8 | Engine module boundaries hold on the transitive import graph (#111, [ADR-0012](../adr/0012-worker-owned-agent-execution.md), [ADR-0028](../adr/0028-explicit-run-state-machine-instead-of-langgraph.md)). BND-1: `approval_api`, `approval_cli`, and `auth` never reach `odoo`, `channels`, `execution`, or `proposal_provider`. BND-2: the gate (`policy`) imports no engine module. BND-3: the LLM adapter (`proposal_provider`) imports no engine module. BND-4: only `execution`, `worker`, and `erp_cli` import `channels`. | `scripts/check_import_boundaries.py` in `make ci`; `tests/test_import_boundaries.py::test_approval_path_cannot_reach_side_effects_even_indirectly`, `::test_gate_imports_no_engine_module`, `::test_llm_adapter_imports_no_engine_module`, `::test_only_execution_paths_import_channels` |
| CI-9 | The README states no deployment status that can expire (#213); the current state is in STATUS. | `scripts/check_readme_claims.py`, `test_expiring_deployment_claims_are_refused` |
| CI-10 | Every Mermaid diagram in the README and `docs/architecture/` pins its layout, has a key, and stays within the node and arrow limits (#213). | `scripts/check_diagrams.py`, `test_bad_diagrams_are_refused` |
| CI-11 | `make ci` runs once per change on GitHub: on the pull request, not again after the merge, and a newer push cancels the older run. The `protect-main` ruleset requires an up-to-date branch, so the merged content is what was tested. | `test_ci_runs_on_the_pull_request_only` |
| CI-12 | Every test that a spec names exists, in the file it names (#256). The check compares names; whether the test proves the invariant is a review question. | `scripts/check_doc_drift.py`, `test_a_missing_or_moved_test_is_reported` |
| CI-13 | Every setting that `src/engine/` reads is named in `.env.example` or a document, and nothing in `.env.example` is unused (#256). | `scripts/check_doc_drift.py`, `test_an_undocumented_or_unused_setting_is_reported` |
| CI-14 | Every row of the [pitfalls register](../pitfalls.md) has an issue as evidence and a guard that exists, and the public file has no text shaped like an identifier, address or key (#257). | `scripts/check_pitfalls.py`, `test_an_incomplete_row_is_refused`, `test_an_identifier_is_refused_and_not_printed` |
| CI-15 | Every workflow follows the same security rules (#282): no trigger that runs a stranger's content with rights, no write by default, actions and images pinned, a time limit on each job, secrets and OIDC only in an environment and only from `main`, and no form or event text inside a script. Environment settings are not visible to it. | `scripts/check_workflow_security.py`, `test_each_rule_fails_on_a_bad_workflow` |
| CI-16 | A custom agent can only read (#282, [ADR-0045](../adr/0045-read-only-reviewer-agents.md)). | `scripts/check_agent_config.py`, `test_an_agent_that_can_do_more_than_read_is_refused` |

## Behavior

- `make setup` installs locked development tools and the pre-commit hook.
- `make ci` syncs the lock, runs pre-commit on all tracked files, then checks branch/commit/PR traceability.
- GitHub Actions invokes `make ci` on pull requests, and by hand when needed; not after a merge (CI-11).
- A pull request with a missing `Closes #N`, or a branch commit missing `Refs #N`, fails.

## Risks

- Docker is a prerequisite for link, workflow and secret checks; setup and CI fail with a clear message if it is missing.
- Offline link checking validates local links, not remote availability.
- Python 3.15 is not a supported target until selected dependencies have compatible wheels and the project tests it.

## Open questions

- Add online external-link checks later only if they can be made reproducible without flaky CI.
