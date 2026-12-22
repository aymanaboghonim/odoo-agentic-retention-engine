# Spec: AWS MVP deployment (Terraform, edge, identity, cost safety)

- Issue: #95 (part A of #88); tooling in #96, live run in #97
- ADRs: [ADR-0019](../adr/0019-aws-ecs-on-ec2-cloud-runtime.md),
  [ADR-0020](../adr/0020-aws-cloudfront-s3-edge-and-backups.md),
  [ADR-0024](../adr/0024-mvp-ecs-task-layout-and-cloudfront-origin.md)
- Related specs: [operator RBAC](operator-rbac-and-expiring-approvals.md),
  [privacy](privacy-consent-retention.md), [run governance](project-wide-run-governance.md)
- Facts: `F-050`, `F-052`, `F-053`, `F-062`..`F-068` in the [facts register](../facts-register.md)
- Status: agreed (owner, 2026-11-17)

## Purpose

Deploy the engine to 1st-party AWS for the MVP portfolio demo so that a bad
change cannot open the host to the internet, leak a secret, or leave billable
resources running. The owner and the AI coding agent are the users: every
change to AWS goes through a reviewed plan.

## Scope and non-goals

In scope: `deploy/terraform/bootstrap/` (state bucket, GitHub OIDC roles) and
`deploy/terraform/mvp/` (network, ECS on one EC2 host, ECR, SSM parameters,
CloudFront + private S3, Cognito, Budgets, nightly stop), the static and plan
policy checks, the `tf_safe.sh` workflow, and the `APPROVAL_API_ROOT_PATH`
engine setting. #96 adds shutdown, cleanup, and status scripts; #97 the deploy
workflow and live smoke.

Non-goals: high availability, a custom domain, the operator UI (Tier 3),
OpenTelemetry export (Tier 2), real customer data (`Q12`), `terraform apply` from CI.

## Invariants

| ID | Must always be true | Check |
| :-- | :-- | :-- |
| INF-1 | Terraform uses only allowlisted 1st-party AWS resource types. No Marketplace product or AMI, no `route53domains`, NAT gateway, Elastic IP, load balancer, or RDS. The AMI comes from the AWS-owned ECS-optimized SSM parameter. | `scripts/check_terraform_policy.py` (source and plan); `tests/test_terraform_policy.py::test_rejects_denied_resource_types`, `::test_rejects_non_aws_ami` |
| INF-2 | The only inbound path is the CloudFront VPC origin to the API port (ADR-0024). Ingress uses only a prefix list or a security group, never CIDR blocks, never port 22. The instance takes no public IPv4. | policy check; `tests/test_terraform_policy.py::test_rejects_open_ingress`, `::test_rejects_port_22`, `::test_rejects_public_ipv4_on_instance` |
| INF-3 | Every EBS volume and S3 bucket is encrypted. Every bucket blocks all public access, and the UI bucket is readable only by the CloudFront distribution (OAC). | policy check; `tests/test_terraform_policy.py::test_requires_encryption`, `::test_requires_public_access_block` |
| INF-4 | The instance requires IMDSv2 with hop limit 1, so bridge-mode containers cannot use the instance role. | policy check; `tests/test_terraform_policy.py::test_requires_imdsv2_hop_limit_1`; live check in #97 |
| INF-5 | No secret value is in Terraform state, the repo, or plan output. SecureString parameters use write-only `value_wo` (from ephemeral values) or a placeholder that is set outside Terraform. One exception (owner, 2026-11-17): `random_password.origin_verify`, the `X-Origin-Verify` value, because CloudFront keeps custom header values in the distribution config, so refresh puts it in state. State is in the private, encrypted, versioned bucket; with the VPC origin the header is defense in depth. | policy check (no literal `value` on SecureString); `scripts/scan_secrets.sh` in `make ci`; `tests/test_terraform_policy.py::test_rejects_securestring_literal`, `::test_allows_only_origin_verify_in_state` |
| INF-6 | A nightly stop schedule for the instance always exists, with a timezone (default 23:00 `Africa/Cairo`, owner 2026-11-17). | policy check; `tests/test_terraform_policy.py::test_requires_nightly_stop` |
| INF-7 | No AWS change is applied without a saved plan that passed the plan policy check and whose id the reviewer confirmed (`--confirm`). A replace or delete of a stateful resource needs an explicit `--allow-replace <address>`. Every AWS provider pins `allowed_account_ids`. A destroy plan (cleanup) may contain only deletes. | `scripts/tf_safe.sh`; `tests/test_tf_safe.py::test_apply_refuses_without_checked_plan`, `::test_apply_requires_matching_confirm`; `tests/test_terraform_policy.py::test_rejects_unapproved_replace`, `::test_requires_pinned_account`, `::test_destroy_plan_allows_only_deletes` |
| INF-8 | Cleanup is dry-run by default. `--apply` needs `--confirm <account-id>`, plus the reviewed destroy plan id unless `--sweep-only`. Cleanup reaches 100% of the project: every resource type on the INF-1 allowlist has a delete path, and a full sweep ends with `status --expect-clean` exit 0. Resources not tagged or named for the project are reported, never deleted. Status reports every billable type in ADR-0019 decision 4 and the account-wide risks (Elastic IP, NAT, load balancer, unattached volume, snapshot). All AWS tooling refuses the root identity. | `tests/test_aws_mvp_tooling.py::test_cleanup_covers_every_allowed_type`, `::test_full_sweep_reaches_clean_and_spares_unrelated`, `::test_full_cleanup_with_terraform_then_sweep`, `::test_cleanup_dry_run_makes_no_changes`, `::test_cleanup_apply_requires_matching_confirm_and_plan_id`, `::test_status_expect_clean_counts_account_billables`, `::test_refuses_root_and_default_credentials`, `::test_bootstrap_cleanup_refused_while_mvp_exists` |
| INF-9 | With `APPROVAL_API_ROOT_PATH` unset, approval API routes are unchanged. With it set, routes serve only under the prefix. | `tests/test_approval.py::test_root_path_prefix` |
| INF-10 | Nothing in a Terraform root can run a program during a plan or an apply (#284): only reviewed block types, providers, data sources and ephemeral resources; no module, provisioner or `.tf.json` file. | policy check; `tests/test_terraform_policy.py::test_nothing_may_run_a_program_during_a_plan`, `::test_json_configuration_is_refused` |
| INF-11 | IAM rights are written out and narrow (#284): managed policies from a reviewed list, no wildcard action, every resource only for named read or registry actions, `iam:PassRole` with exact roles and a service condition, and GitHub roles with the exact audience and one environment in the subject. | policy check in source and plan mode; `tests/test_terraform_policy.py::test_each_right_that_is_too_wide_is_refused`, `::test_the_resolved_plan_follows_the_same_rules` |
| INF-12 | Containers get no host rights (#284): no privileged mode, no added capability or device, and only the host paths of ADR-0033. The plan check lists each change to rights, network and containers by address, for the reviewer. | policy check; `tests/test_terraform_policy.py::test_the_resolved_plan_follows_the_same_rules`, `::test_the_reviewer_sees_rights_and_containers_first` |

## Live smoke (#97)

`scripts/aws_mvp_smoke.py` checks the deployed stack and writes `summary.md` and `results.json` from the same run. Its logic is tested hermetically in `tests/test_aws_mvp_smoke.py`.

| ID | Must be true on the live stack | Check |
| :-- | :-- | :-- |
| SM-1 | HTTPS through CloudFront serves the UI; plain HTTP redirects to HTTPS. | `sm1_edge` |
| SM-2 | The host has no public IPv4, and its only ingress rule is the API port from the CloudFront prefix list. | `sm2_no_public_path` |
| SM-3 | On the host, a request without `X-Origin-Verify` gets 403; through CloudFront without a token it gets 401. | `sm3_origin_guard` (SSM command, `--apply`) |
| SM-4 | A `viewer` token may read approvals but not decide; an `approver` token passes the role check. | `sm4_rbac` (Cognito tokens from `scripts/cognito_login.py`) |
| SM-5 | `odoo_ro` is read-only and `website_sale_loyalty` is installed. | `sm5_odoo` (`erp_minimal_fixtures --preflight-only` in the operator container, ADR-0027, `--apply`) |
| SM-6 | From the operator container, the Grafana OTLP host has an AAAA record and one span, metric point, and log line are accepted (#127, OBS-11). | `sm6_telemetry` (`scripts/telemetry_check.py --environment aws-mvp`, `--apply`) |

The end-to-end retention flow runs step by step ([runbook](../runbooks/aws-mvp.md)), because `erp_cli execute` needs an exact human confirmation of the run id and destination hash.

## AWS session from GitHub Actions (#251)

[ADR-0042](../adr/0042-aws-session-from-github-actions.md). `.github/workflows/aws-session.yml` calls `scripts/aws_session.py`. Hermetic tests only: `tests/test_aws_session.py`.

| ID | Must always be true | Check |
| :-- | :-- | :-- |
| SES-1 | Only a person starts it, from `main`, in the `aws-session` environment. | `test_only_a_person_starts_it_from_main_in_the_protected_environment` |
| SES-2 | The host is stopped as the last step, also after a failure or a cancel, with fresh credentials. | `test_the_host_is_always_stopped_last` |
| SES-3 | Its role acts only on instances of this project and reads no secret. | `test_session_role_is_limited_to_this_project` |
| SES-4 | The public log and summary show no account ID, instance ID or site address, and no file is uploaded. | `test_nothing_private_can_print`, `test_summary_holds_only_names_and_results` |
| SES-5 | `execute` starts only inside the contact hours, checked before the host starts. | `test_execute_only_inside_the_contact_hours` |
| SES-6 | Nothing is sent when the smoke or the propose pass fails. The session's customers lose their consent at the end. | `test_a_bad_propose_pass_never_reaches_the_send`, `test_execute_flow_order_and_consent_is_revoked` |

Each `propose` or `execute` session creates two synthetic customers with one cart each (USD 750 and 1,500 with the demo product). With the session's ladder the first offer (10%) needs no person and the second (15%) waits for one.

`terraform plan` is the dry run. `scripts/tf_safe.sh <root> plan|apply|destroy-plan` enforces:

1. Static gates: `fmt -check`, `init`, `validate`, source policy check.
2. Identity preflight: not root; account and region match the root's variables.
3. `terraform plan -out=<root>.tfplan` (or `-destroy`). Nothing changes in AWS.
4. `terraform show -json` and the plan policy check: INF-1..INF-6 on resolved values, no unapproved replace or delete, and a create/update/replace/destroy count.
5. The owner reviews the summary and the full plan. Destroy and replace lines are called out.
6. `terraform apply <root>.tfplan` applies exactly that plan. Terraform rejects a stale plan. The plan file is then removed.
7. `terraform plan -detailed-exitcode` returns 0 (no drift), then status runs.

## Behavior

- Given a reviewed plan, when `tf_safe.sh apply` runs, then only that plan file is applied and a zero-drift re-plan follows.
- Given no plan file, or one that failed the check, when `tf_safe.sh apply` runs, then it exits nonzero before calling Terraform (INF-7).
- Failure: given an expired SSO session, when any step calls AWS, then it stops with "run `aws sso login --profile aws-mvp --use-device-code`". The agent starts the login and the owner only approves it in the browser.
- Abuse: given a change that adds port 22 ingress, a `0.0.0.0/0` rule, or an `aws_eip`, when CI runs, then the source policy check fails the PR (INF-1, INF-2).
- Abuse: given a plan that would replace the Cognito pool or empty a bucket, when the plan check runs, then it fails unless the owner passes `--allow-replace` for that address (INF-7).

## Risks

- Budgets alerts lag hours behind spend (`F-053`). The nightly stop (INF-6) and the cleanup tooling are the real limits; `<= USD 13/month` is a target, not a cap.
- One host, no HA. Synthetic data on the root volume is lost if the instance is replaced; deterministic fixtures rebuild it.
- A policy check can only catch what it models. New resource types fail closed (not on the allowlist) until reviewed.

## Implementation notes (#179)

- Found live in #133: the first authenticated request after a start waited about 30 s in the Cognito JWKS fetch, so CloudFront answered 504 although the request completed. Cause (`F-105`): the bridge containers' IPv6 source is a ULA behind NAT66, and glibc's default label table makes IPv4 the "matching" family, so IPv4 is tried first; IPv4 has no internet route on the host, so each IPv4 address waits for the connect timeout before IPv6.
- Fix: the engine image installs `deploy/gai.conf` as `/etc/gai.conf`: glibc's default label table with one change, `fc00::/7` label 1 (the label of global IPv6), so IPv6 is tried first. No code change, no fingerprint change; every outbound call from the engine containers benefits (Cognito, Grafana OTLP, OpenAI, Telegram). Reproduced locally on a ULA Docker network (`tests/test_address_order.py` checks the file and the Dockerfile). The live check (address order and timing in the API container, first authenticated request under 2 s) is #182.

## Open questions

- Resolved 2026-11-17: CloudFront stays on pay-as-you-go, whose Always Free allowance covers MVP traffic (`F-065`). The flat-rate Free plan excludes VPC origins (`F-071`, [ADR-0025](../adr/0025-cloudfront-pay-as-you-go-always-free.md)). Actual spend is measured in #97.
