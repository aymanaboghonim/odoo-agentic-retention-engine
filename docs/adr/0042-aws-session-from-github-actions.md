# ADR-0042: The AWS session runs from a manual GitHub Actions workflow

- Status: accepted (owner request, 2026-12-22)
- Date: 2026-12-22
- Issue: #251

## Context

A session on the stopped AWS MVP needed the owner's machine: SSO login, start, smoke, checks, stop. The owner wants one workflow, started when needed. The repository is public, so its logs are public too, and anyone can read how the workflow works.

The deploy role (ADR-0019, `F-068`) can push images and roll out. It cannot start the host or run a command on it.

## Decision

1. **`.github/workflows/aws-session.yml`, `workflow_dispatch` only, from `main` only.** Flows: `smoke`, `propose`, `execute`, `stop`.
2. **Its own environment, `aws-session`,** with the owner as required reviewer and `main` as the only branch. It holds two secrets: the role ARN and the site address.
3. **Its own role, `aorte-mvp-gha-session`** (bootstrap root). It may start and stop instances tagged `Project=aorte-mvp`, run `AWS-RunShellScript` on them, and read their state (`F-114`). It reads no secret, changes no IAM and touches no image.
4. **One job, and the stop is its last step with `if: always()`.** A separate stop job in a protected environment would wait for a second approval while the host runs. A cancelled run still executes that step (`F-115`). The nightly stop (INF-6) covers a lost runner.
5. **The worker checks run in the `operator` container** as single worker passes (ADR-0027), so they need no Terraform change. The always-on worker stays `off`.
6. **Terraform stays outside this workflow.** The deployment spec keeps `terraform apply` from CI as a non-goal.

## Alternatives

- **Give the deploy role these rights.** One approval would then cover both a rollout and root commands on the host. Rejected.
- **A custom SSM document that only accepts our commands.** Smaller rights than `AWS-RunShellScript`, but the commands are Python modules with settings, and the document would need a Terraform apply for each new one. Not chosen now.
- **A Terraform role in CI.** It must create IAM roles and read the state, so it is close to an administrator of the account. Terraform changes are rare. Not chosen.

## Consequences

- Whoever can merge to `main` and approve the environment can run commands as root on the demo host, whose containers hold the demo's keys. Both are the owner only.
- An approver's sign-in needs TOTP, so SM-4 (operator roles) and the approval of an offer above the limit stay manual.
- The first apply of the role needs the owner's SSO login once.
