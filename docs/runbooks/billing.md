# Runbook: daily provider billing reconciliation

Spec: [observability](../specs/observability-telemetry.md) (BR-1, implementation notes #130). Decision: [ADR-0034](../adr/0034-billing-reconciliation-in-its-own-environment.md).

The workflow `.github/workflows/billing-reconcile.yml` runs daily at 06:23 UTC (and by dispatch from `main`). It prints only `billing day=<day> status=<pass|drift|unknown> push=<ok|failed>`; amounts go to Grafana and to the private report.

## One-time setup

1. GitHub environment `billing`: deployment branches `main` only, no required reviewer.
2. Secrets of `billing` (never printed; set from files outside the repo):
   - `OPENAI_ADMIN_KEY`: an organization Admin key (only an organization Owner creates it, `F-036`; it cannot be limited to read-only). Not kept in `aws-mvp`.
   - `GRAFANA_STACK_URL`, `GRAFANA_OTLP_TOKEN` (the existing write token, base64 of `<instance-id>:<token>`).
   - `GRAFANA_READ_TOKEN`: a token of the Viewer service account `aorte-billing-read`, made by the owner in Grafana (Administration, Service accounts). The Terraform service account is an Editor and cannot make service accounts.
   - `AWS_BACKUPS_BUCKET`, and `AWS_BILLING_ROLE_ARN` (bootstrap output `billing_role_arn`).

   Example, values never shown: `gh secret set --env billing GRAFANA_STACK_URL < ~/.config/aorte/grafana-stack-url`.
3. Terraform: the bootstrap root holds the role `aorte-mvp-gha-billing` (`s3:PutObject` on `reports/*` only); the `mvp` root holds the `expire-reports` lifecycle rule (90 days); the Grafana root holds the panel and the two rules. All through `scripts/tf_safe.sh`.

## Read a result

- Grafana dashboard, row "Provider billing": provider, engine estimate, drift, and known (1) or unknown (0) for the latest finished day.
- Report: `aws s3 cp s3://<backups bucket>/reports/billing/<day>.json -` (owner's SSO session). Per day of the 7-day window: provider USD per project, engine USD, evaluation USD, drift, status.

## Alerts

- **Provider billing above the estimate by USD 0.10**: OpenAI billed more than the engine estimated plus the merged evaluation reports (#175: one-sided). Usual causes: a call outside the engine's ledger (a local run with telemetry off, an evaluation run whose report PR was not merged, a leaked key), or a price change that the ledger rates miss. Check the report's per-project amounts. A bill below the estimate is expected and never alerts: the estimate prices all input at the full rate, and caching only lowers the bill.
- **Provider billing day unknown**: no provider bucket for the day, or a lookup failed. It is never read as 0 (BR-1). The job checks the day before yesterday, because OpenAI's cost for a day appeared 16 to 19 h after the day ended (`F-104`). If it repeats, run the workflow by dispatch.
- **Provider billing job missing**: no billing result reached Grafana in 50 h. GitHub may have dropped or delayed the schedule: on 2026-11-29 the 06:23 UTC run started at 15:44 UTC (`F-104`). Dispatch `billing-reconcile.yml` from `main`.

A failed run (config or push error) is reported by GitHub by email. In a public repository a scheduled workflow is disabled after 60 days without repository activity (`F-103`); re-enable it under Actions.
