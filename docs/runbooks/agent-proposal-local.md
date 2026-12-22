# Runbook: synthetic agent proposal

The proposal service is a Python integration boundary, not a worker trigger.
Issue #68 connects the trigger; #66 and #67 handle approval and execution. Only
synthetic data is allowed.

Set `PROPOSAL_SYNTHETIC_ONLY=YES`, `PROPOSAL_BUDGET_USD`,
`PROPOSAL_INPUT_TOKEN_LIMIT`, and `PROPOSAL_OUTPUT_TOKEN_LIMIT` explicitly.
`ProposalSettings.from_env` fails if these are absent or invalid. Configure a
local engine DB and the existing Odoo read-only and retrieval adapters as in
their runbooks. Initialize the engine DB migrations. The trusted trigger must
create a run with `trigger_ref` equal to `customer_id:cart_id`.

Construct `ProposalService` with the engine, `OdooReader`, `PostgresRetriever`,
`make_client(settings.profile, os.environ)`, configured `Gate`, and settings.
`LLM_PROFILE` picks the profile (empty: Claude Haiku `low`; `luna-low` is the backup), and `make_client` reads that
provider's key from the environment; do not print or commit it. The OpenAI adapter
uses the default standard tier and disables stored responses. No adapter
retries, gives the model tools, or sends more than the prepared payload.

Call `generate` once for the bound run, customer, cart, language (`en` or `ar`)
and synthetic request. A valid draft is stored in `agent_proposals` with its
version, fingerprint, policy provenance, non-contact cart snapshot and gate
result. Auto-eligible drafts remain in `evaluating_policy`; drafts needing
human approval enter `awaiting_approval`. Refusals, no-action responses and gate rejections do not
proceed to dispatch. A positive-discount draft includes a code rendered by
trusted code before review; it is not proof of an existing coupon. The service
never sends a message or creates a coupon.

`proposal_calls` stores reservations, reported token usage, conservative USD
estimates and rate provenance. Unknown usage or a transport failure retains the
reservation; do not retry an uncertain call automatically. There is no operator
reconciliation API in this issue. Inspect the failed run and provider records
before deciding how to recover. Generation estimates are not bills; the
count-only endpoint's cost is unknown (F-038). Check F-005 before a live run
and reverify pricing when stale or changed. Live evaluation and its approved
ceiling remain #69; CI uses no live provider calls.

`ProposalSettings.review_budget` can additionally bind calls to a shared,
immutable aggregate budget. It keeps each call's full reservation even after
lower reported usage, and keeps unknown usage reserved. It is optional in the
general service; #67's live-review workflow must require the same review ID
and USD 0.50 ceiling on every call rather than relying on per-run limits.

To run the hermetic DB tests, use an isolated engine test database:

```sh
export TEST_DATABASE_URL='postgresql://engine:<password>@127.0.0.1:5433/engine'
export REQUIRE_DB_TESTS=1
uv run --no-sync pytest -q tests/test_agent_proposal.py tests/test_proposal_budget.py
```
