# Runbook: AWS MVP deployment, start/stop, and cleanup

Issue #96 (part B of #88). Design: [ADR-0019](../adr/0019-aws-ecs-on-ec2-cloud-runtime.md), [ADR-0020](../adr/0020-aws-cloudfront-s3-edge-and-backups.md), [ADR-0024](../adr/0024-mvp-ecs-task-layout-and-cloudfront-origin.md). Invariants: [AWS MVP deployment spec](../specs/aws-mvp-deployment.md). The `aws_mvp*.py` commands are a dry run unless you add `--apply`, and `tf_safe.sh` changes AWS only with `apply --confirm`. These act at once: `scripts/aws_mvp_rollout.sh`, `gh workflow run`, `gh api -X DELETE`, `gh secret set` and the `aws ce` commands that update or start something.

## Rules

- Never use the root user. Every command needs `AWS_PROFILE=aws-mvp` (Identity Center admin). `tf_safe.sh` and the `aws_mvp.py` commands refuse root and default credentials. `aws_mvp_rollout.sh` does not check: set `AWS_PROFILE` yourself.
- Never run a bare `terraform apply`. Use `scripts/tf_safe.sh`: it saves a plan, checks it against INF-1..INF-7, prints a plan id, and applies only that plan with `--confirm <plan-id>`. Then it requires an empty re-plan.
- `--apply` on the ops scripts and `--confirm` on `tf_safe.sh` are for the owner, or for the agent after the owner approved that exact plan id.
- `<= USD 13/month` is a target, not a cap. Budget alerts lag hours behind spend (`F-053`); the nightly stop and the cleanup are the real limits.

## Session from GitHub Actions (#251)

Design: [ADR-0042](../adr/0042-aws-session-from-github-actions.md). Setup, once (**owner**):

1. In the repository settings, create the environment `aws-session`: required reviewer = the owner, "Prevent self-review" off, deployment branches = `main` only. Select *Save protection rules*, reload the page, and check that all three are still set.
2. Apply the bootstrap root (step 1 of the deployment below, with a new SSO login). The plan must add one role, `aorte-mvp-gha-session`, with its policy, and one output.
3. Add two environment secrets. `gh` reads each value from the pipe, so it does not show on the screen:

   ```bash
   export AWS_PROFILE=aws-mvp
   terraform -chdir=deploy/terraform/bootstrap output -raw session_role_arn | gh secret set AWS_SESSION_ROLE_ARN --env aws-session
   terraform -chdir=deploy/terraform/mvp output -raw cloudfront_url | gh secret set AWS_MVP_URL --env aws-session
   ```

4. Test the protection before the first session: run the `stop` flow. It must wait for *Review deployments*. If it starts at once, the reviewer was not saved: go back to step 1 (this happened on 2026-12-22, run 51041007076).

Each session: *Actions → AWS session → Run workflow*, choose the flow, then approve the run.

| Flow | What it does | Model cost |
| :-- | :-- | :-- |
| `smoke` | start, SM-1 to SM-6 without SM-4, stop | none |
| `propose` | also two synthetic carts, a scan, and one worker pass that proposes | yes, at most USD 0.50 a day |
| `execute` | also one worker pass that sends what the gate allows, to Mailpit; 10:00 to 19:00 Riyadh time only | same |
| `stop` | only stops the host | none |

`propose` and `execute` need an engine image that includes #251, so run *Deploy AWS MVP* first; `smoke` and `stop` do not. Before that deploy, apply the Terraform change that sets `WORKER_RUNS` (#220) and `LLM_PROFILE` (#269). The first `smoke` session (2026-12-22, run 51041007076) took 10.5 minutes: 9 to start, 1 for the checks, 25 seconds to stop. If a run is lost, start the `stop` flow; the nightly stop is the last backstop.

## SSO session (12 hours)

When a command fails with `SSO session expired`, the agent runs:

```bash
aws sso login --profile aws-mvp --use-device-code
```

The owner opens the printed link, checks that the code matches the terminal, and approves. On WSL2 the command needs `--use-device-code`: without it the browser is sent to `127.0.0.1` inside WSL and times out (#261). Then check the role (it must not be root):

```bash
aws sts get-caller-identity --profile aws-mvp --query Arn --output text
```

## First deploy

1. Bootstrap (once). Copy `deploy/terraform/bootstrap/terraform.tfvars.example` to `terraform.tfvars` and set `account_id`. Then:

   ```bash
   export AWS_PROFILE=aws-mvp
   scripts/tf_safe.sh deploy/terraform/bootstrap plan
   # owner reviews deploy/terraform/bootstrap/.tfsafe/plan.txt
   scripts/tf_safe.sh deploy/terraform/bootstrap apply --confirm <plan-id>
   terraform -chdir=deploy/terraform/bootstrap output
   ```

   Keep `deploy/terraform/bootstrap/terraform.tfstate` safe (local state, gitignored). Losing it does not delete resources, but Terraform can no longer manage them.

2. MVP root. Copy `backend.hcl.example` to `backend.hcl` with the `state_bucket` output. Copy `terraform.tfvars.example` to `terraform.tfvars`, with `account_id` and `budget_email`. Leave `core_desired_count = 0` until images are in ECR (#97).

   ```bash
   scripts/tf_safe.sh deploy/terraform/mvp plan
   scripts/tf_safe.sh deploy/terraform/mvp apply --confirm <plan-id>
   ```

   AWS sends a budget subscription email. The owner confirms it.

3. External secrets. Terraform creates them as `unset`. Write each one without putting the value on the command line:

   ```bash
   scripts/aws_mvp_secrets.sh openai-api-key --from-file <path-to-key-file>   # dry run
   scripts/aws_mvp_secrets.sh openai-api-key --from-file <path-to-key-file> --apply
   ```

   The same works for `anthropic-api-key`, `telegram-bot-token` and `odoo-api-key`. A Claude profile needs `anthropic-api-key` and `LLM_PROFILE` in `engine_settings`; set the profile only after the image that releases it is deployed (ADR-0043). Without `--from-file` the script prompts with hidden input. The value goes to a private temp file (mode 600) that is deleted after the call.

## Live deploy and smoke (#97)

Owner decisions (2026-11-17): the model comes through the S3 backups bucket; channels are Mailpit and the dedicated Telegram test chat; at most one model proposal with a USD 0.50 cap; the stack stays about 48 hours for cost measurement, then full cleanup (replaced by ADR-0026: the stack stays, stopped, and the teardown is #120). Steps marked **owner** are hand-offs. Every Terraform change goes through `tf_safe.sh` plan, review, and `--confirm`.

1. Bootstrap root (First deploy, step 1). Then create the GitHub environment `aws-mvp` with the owner as required reviewer, and set its **secrets** (not variables: variables print in public logs, #142) `AWS_DEPLOY_ROLE_ARN` to the `deploy_role_arn` output and `AWS_BACKUPS_BUCKET` to the `backups_bucket` output. Pipe the values into `gh secret set <NAME> --env aws-mvp`; never paste them into a shell history line or a doc.
2. MVP root with `core_desired_count = 0` (First deploy, step 2). **Owner:** confirm the AWS budget subscription email.
3. Stage the embedding model. Hugging Face's file CDN is IPv4-only, so the host cannot download it (`F-072`). Run from a machine with IPv4; the upload is 2.26 GB:

   ```bash
   python -m scripts.aws_mvp model-upload --bucket "$(terraform -chdir=deploy/terraform/mvp output -raw backups_bucket)" --apply
   ```

4. Images. Run the workflow and approve it (**owner**):

   ```bash
   gh workflow run deploy-aws.yml
   ```

   Evaluation gate (#157): the `eval-gate` job runs first and needs a merged live evaluation report for the current fingerprint of each released profile (today Haiku `low` and Luna `low`) ([live-evaluation runbook](live-evaluation.md)). It blocks when there is none or when G1..G3 failed. When only G4/G5 warn, pass a reason, which is written to the job summary: `gh workflow run deploy-aws.yml -f quality_override_reason="<why>"`. The deploy job runs only from `main`.

   Public log check (#142): the workflow masks the account ID first and turns off the Docker build record. After a run, download the log and count the account ID and the bucket name (keep them in shell variables, do not print them); both counts must be 0, and the run must have no artifacts:

   ```bash
   gh run view <run-id> --log | grep -c -e "$ACCOUNT_ID" -e "$BUCKET"   # expect 0
   gh api repos/{owner}/{repo}/actions/runs/<run-id>/artifacts --jq .total_count   # expect 0
   ```

   Deleting a run does not delete its artifacts: they stay listed with no run (`workflow_run.id` null). Delete them with `gh api -X DELETE repos/{owner}/{repo}/actions/artifacts/<id>` (#146).

   Deploying while the stack is stopped: `scripts/aws_mvp_shutdown.sh` stops only the EC2 instance; the core service keeps desired count 1. The rollout registers the new task definition and points the service at it. It then lists container instances with a connected agent; with none it prints `stack stopped` and exits without waiting, and the next start runs the new revision (#148). Before #148 the job waited and failed after 1,200 s (#146, run 45689429657).

   It mirrors the pinned third-party images (`deploy/aws-mvp-images.json`), pushes `aorte-mvp/engine:<git sha>`, and registers new task definitions. Each image entry has two pins: `digest` (what Compose uses, often a multi-platform index) and `aws_digest` (its `linux/amd64` manifest). Only `aws_digest` is copied to ECR and used by the task definitions; the mirror first checks that it is the `linux/amd64` child of `digest` (#106). To update an image, change both pins.

   The rollout copies the current task definition's environment and only swaps the engine image. When a new engine version requires a setting (for example `TELEMETRY_ENABLED` from #126), apply the Terraform change with `tf_safe.sh` first; `scripts/aws_mvp_rollout.sh` refuses to register a revision whose worker, approval-api, or operator container lacks it.

   Images left from older multi-platform copies are removed with a dry run first. The command refuses while the core task definition still uses a digest it would delete:

   ```bash
   python scripts/aws_mvp.py ecr-prune            # lists what would be deleted per repository
   python scripts/aws_mvp.py ecr-prune --apply    # after review; keeps every amd64 pin
   ```

5. Secrets, all before the first start (**owner** provides the values): `openai-api-key`, `telegram-bot-token`, `telegram-chat-id`, `grafana-otlp-token`, `langfuse-public-key` and `langfuse-secret-key` through `scripts/aws_mvp_secrets.sh`, and the relay key with `python -m scripts.aws_mvp relay-key --apply`. With telemetry on, the engine does not start with a placeholder.
6. Apply `core_desired_count = 1` through `tf_safe.sh`, then `scripts/aws_mvp_start.sh --apply --url <api_base_url>`.
7. Odoo (**owner**): forward port 18069 with Session Manager, change the demo admin password, and create a named API key. Store it with `scripts/aws_mvp_secrets.sh odoo-api-key`.
8. Operators (**owner**): create two users in the Cognito pool, one in `viewer` and one in `approver`. Sign in once per user to set up TOTP MFA, and keep each token in a mode-600 file:

   ```bash
   python scripts/cognito_login.py --domain "$(terraform -chdir=deploy/terraform/mvp output -raw cognito_login_domain)" \
     --client-id "$(terraform -chdir=deploy/terraform/mvp output -raw cognito_client_id)" --out ~/.config/aorte/approver.token
   ```

   Add `--no-browser` and open the printed authorize URL yourself. Cognito keeps a login session cookie, so a second sign-in in the same browser silently reuses the first user. To switch users (for example approver, then viewer), sign in one user at a time:

   1. Start the helper for the next user (`--out ~/.config/aorte/viewer.token`). It listens on `localhost:8765`.
   2. In the browser, open the logout URL that the helper prints (`/logout?client_id=...&logout_uri=http://localhost:8765/logout`). This clears the Cognito session.
   3. Open the printed authorize URL in the same tab and sign in as the next user with password and TOTP.
   4. Check that the `groups=[...]` the helper prints matches the user. If it does not, delete the token file and repeat.

   **On WSL2, use a browser inside WSL** (#182, 2026-12-01). The login page hangs after the TOTP code when the Windows browser cannot reach the helper: the helper listens on `127.0.0.1`, Windows tries `::1` first for `localhost`, and a request to `::1:8765` timed out while `127.0.0.1:8765` answered. Why it worked in earlier sessions is unknown. A browser inside WSL reaches `localhost`. It needs WSLg (`/mnt/wslg/.X11-unix/X0` exists) and a Linux browser (here Playwright's Chromium). A new profile per user means no logout step:

   ```bash
   CHROME=$(ls ~/.cache/ms-playwright/chromium-*/*/chrome | tail -1)
   DOMAIN=$(terraform -chdir=deploy/terraform/mvp output -raw cognito_login_domain)
   CLIENT=$(terraform -chdir=deploy/terraform/mvp output -raw cognito_client_id)
   login() {   # login viewer | login approver
     local prof; prof=$(mktemp -d)
     DISPLAY=:0 BROWSER="$CHROME --no-first-run --user-data-dir=$prof %s &" \
       uv run --no-sync python scripts/cognito_login.py --timeout 420 \
       --domain "$DOMAIN" --client-id "$CLIENT" --out ~/.config/aorte/"$1".token
     pkill -f "user-data-dir=$prof"; sleep 1; rm -rf "$prof"
   }
   ```

   Run `login` in an interactive terminal and do not pipe its output: the open browser keeps the pipe open and the command waits for it. Port 8765 must be free (stop an older helper with Ctrl+C). Check `groups=[...]` as above.

   Access tokens last 15 minutes. Get both tokens just before the smoke (step 10) needs them.

9. Operator commands (ADR-0027: `docker exec` in the core task's `operator` container over SSM): policies, then fixtures (the preflight first):

   ```bash
   python -m scripts.aws_mvp exec --apply -- python -m scripts.ingest_policies
   python -m scripts.aws_mvp exec --apply -- python -m scripts.erp_minimal_fixtures --preflight-only
   python -m scripts.aws_mvp exec --apply -- python -m scripts.erp_minimal_fixtures --confirmed-synthetic
   ```

10. Smoke (SM-1..SM-6) with a report:

    ```bash
    python scripts/aws_mvp_smoke.py --apply --base-url <cloudfront_url> \
      --viewer-token ~/.config/aorte/viewer.token --approver-token ~/.config/aorte/approver.token \
      --out evals/aws-mvp/results/<run-id>
    ```

11. End-to-end retention flow. Same commands as [privacy-local.md](privacy-local.md), run in the operator container (`aws_mvp.py exec`, ADR-0027): worker `--once` with `SCAN_MODE=erp`, then `erp_cli preflight`, `propose` (one model proposal at most, USD 0.50 cap), `show`, and `execute`. `execute` needs the exact run id and destination hash from `show`; the **owner** confirms each delivery (Mailpit, then Telegram).

    Pass the run settings with `--env` on every `exec`. The values used on 2026-11-18 (owner-approved demo values for `Q12`; the gate values reuse POC-2):

    | Setting | Value |
    | :-- | :-- |
    | `EXECUTION_ERP_MODE` | `YES` |
    | `EXECUTION_ALLOWLIST_DOMAINS` | `example.test` |
    | `ERP_SCAN_CHANNEL` | `email` (Mailpit is the email transport, not a channel) |
    | `CAMPAIGN_COOLDOWN_DAYS` | `7` |
    | `CART_MAX_RUNS` (#232, PR-8: a cart gets a new run only when earlier runs sent nothing) | `3` |
    | `CONTACT_ALLOWED_HOURS` (#227: `execute` refuses outside these hours on the customer's clock and leaves the run as it is) | `10-20` |
    | `WORKER_RUNS` (#220: required in the task definition; Terraform sets `off`, so apply it before the next deploy; #253 turns it on) | `off` |
    | `LLM_PROFILE` (#269, ADR-0043: a released profile of the deployed image; `engine_settings` overrides it) | `luna-low` |
    | `PRIVACY_RETENTION_DAYS` | `30` |
    | `GATE_TIMEZONE`, `GATE_CURRENCY`, `GATE_DAILY_BUDGET` | `Asia/Riyadh`, `USD`, `450` |
    | `GATE_CATEGORY_MIN_MARGINS` | `{"Furniture / Office":"0.2"}` |
    | `GATE_AUTO_MAX_PERCENT`, `GATE_HARD_CAP_PERCENT` (ADR-0040: business settings; above the first needs a human, above the second is rejected) | `10`, `15` |
    | `GATE_OFFER_LADDER` (#177, ADR-0035: the discount offer by cart total; 15% always needs a human) | `{"100":"5","250":"10","500":"15"}` |
    | `propose` only: `PROPOSAL_ERP_MODE`, `PROPOSAL_BUDGET_USD`, `PROPOSAL_REVIEW_BUDGET_USD` | `YES`, `0.50`, `0.50` |
    | `propose` only: `PROPOSAL_INPUT_TOKEN_LIMIT`, `PROPOSAL_OUTPUT_TOKEN_LIMIT`, `PROPOSAL_REVIEW_ID` | `4000`, `8192`, a review id |

    `exec` refuses `--env` names that end in `_KEY`, `_TOKEN`, `_PASSWORD`, `_SECRET`, or `_PEPPER`; secrets come only from SSM through the task definition.

    A cart whose message went out gets no other run (PR-8), so a later session needs new carts. The session workflow creates its own. `scripts/erp_session_carts.py` creates two synthetic customers with one cart each through a port forward to Odoo (18069). It writes nothing without `--confirmed-synthetic`, and refuses an Odoo without our fixtures. Then grant consent per customer with `privacy_cli consent grant`, and revoke it at the end:

    ```bash
    aws ssm start-session --target <instance-id> --document-name AWS-StartPortForwardingSession --parameters portNumber=18069,localPortNumber=18069
    PYTHONPATH=src:. uv run --no-sync python -m scripts.erp_session_carts --api-key-file ~/.config/aorte/odoo-api-key
    ```

12. Cost allocation tag (**owner** approves; billing setting). The `Project` key appears in Billing about a day after tagged resources exist, and activation applies only to cost from then on:

    ```bash
    aws ce list-cost-allocation-tags --region us-east-1 --tag-keys Project
    aws ce update-cost-allocation-tags-status --region us-east-1 --cost-allocation-tags-status TagKey=Project,Status=Active
    ```

    Activating before the key appears fails with `Tag keys not found: Project` (seen 2026-11-17), so retry the next day. Then backfill from the apply start, so the whole measurement is tagged (one backfill request per 24 hours):

    ```bash
    aws ce start-cost-allocation-tag-backfill --region us-east-1 --backfill-from <apply-start, e.g. 2026-11-17T00:00:00Z>
    ```

    Until it is active, use account-wide cost. That is valid only while `status` finds nothing else billable in the account.

13. Measure: RAM and disk on the host (`docker stats`, `free -m`, `df -h` over SSM Run Command), and image sizes (`docker images`, `aws ecr describe-images`). The 2026-11-18 values are in `F-075`. The cost was measured in #107 (`F-076`). Do not run Cleanup after a session: stop the stack. The full teardown is #120.

Status and cleanup do not use AWS Resource Groups or the tag search API: that API kept stale records after deletion (`F-070`), and some resources (the CloudFront service security group, Cognito groups and clients) are not tagged. The tools query each service API by tag and name instead, and sweep the whole account for untagged billables.

## Telemetry to Grafana Cloud (#127)

The engine exports traces, metrics, and logs to Grafana Cloud (us-east-2) over IPv6 (ADR-0029). Never add a payment method to the Grafana account.

1. **Owner:** in the Grafana stack, *Connections → OpenTelemetry → View connection details*, generate a token with only the write scopes. Save the value after `Basic%20` (the base64 of `<instance-id>:<token>`, not the raw `glc_` token) to a file outside the repo with mode 600.
2. Check it from your machine (sends one synthetic span, metric point, and log line):

   ```bash
   GRAFANA_OTLP_ENDPOINT=https://otlp-gateway-prod-us-east-2.grafana.net/otlp \
     uv run --no-sync python scripts/telemetry_check.py --token-file <token-file>
   ```

3. Apply the Terraform telemetry settings with `tf_safe.sh` **before** any image rollout (the rollout refuses a task definition without `TELEMETRY_ENABLED`). This also creates the `grafana-otlp-token` SSM placeholder; the engine refuses the placeholder at startup.
4. Write the token: `scripts/aws_mvp_secrets.sh grafana-otlp-token --from-file <token-file> --apply`. Containers read SSM at start, so write it before starting the stack.
5. Start the stack, run the deploy workflow, then the smoke with `--apply`: SM-6 runs `scripts.telemetry_check` in the operator container.
6. Look at the data in the stack (`https://<stack>.grafana.net`, the owner's stack URL; it is not recorded in this public repo): **Drilldown → Metrics** (search `aorte`; Prometheus storage adds unit suffixes such as `_seconds` and `_total`), **Drilldown → Logs** (service `aorte-worker`), **Drilldown → Traces** (`resource.service.name`). In Explore, TraceQL `{ span.aorte.run_id = "<id>" }` finds one check or run.

First live rollout: 2026-11-20 (#140), report in [2026-11-20-telemetry](../../evals/aws-mvp/results/2026-11-20-telemetry/README.md). The account starts in a 14-day trial (F-085); never add a payment method.

## Relay to Langfuse Cloud (#129)

The host is IPv6-only and Langfuse US has no AAAA record (`F-078`), so the host posts OTLP spans to the CloudFront path `/lf-otel/*` (ADR-0029, RL-1). A viewer-request CloudFront Function lets through only `POST /lf-otel/api/public/otel/...` with the header `x-aorte-relay-key`, removes that header, and strips `/lf-otel`; everything else gets 403. `Authorization` (the Langfuse Basic auth) passes on POST (`F-089`). The engine side is #150.

1. Apply Terraform with `tf_safe.sh` (creates the empty KeyValueStore `aorte-mvp-relay`, the function, the SSM placeholder `telemetry-relay-key`, and the behavior). Until step 2 the relay answers 403 to everything.
2. Write the secret (generated locally; never in a plan, state, or output). Run it again to rotate; the engine reads SSM at container start:

   ```bash
   uv run --no-sync python -m scripts.aws_mvp relay-key           # dry run
   uv run --no-sync python -m scripts.aws_mvp relay-key --apply
   ```

3. Check the function live with `aws cloudfront test-function --name aorte-mvp-lf-relay --stage LIVE --if-match <ETag of describe-function> --event-object fileb://<event.json>`: 403 without the header, with a wrong one, for GET, and for other paths; a valid POST comes back with the URI `/api/public/otel/...` and without `x-aorte-relay-key`. Keep the event file private (mode 600) and delete it.
4. End to end from your machine: POST one OTLP/JSON span to `https://<distribution domain>/lf-otel/api/public/otel/v1/traces` with `x-langfuse-ingestion-version: 4`, the Basic auth header, and the relay header, each read from a mode-600 header file (`curl -H @file`), never from the command line. Expect 403 without the relay header, 401 from Langfuse without auth, 200 with both. Then find the span with `GET https://us.cloud.langfuse.com/api/public/v2/observations?fields=core,basic&fromStartTime=...&toStartTime=...` (the old trace read API is gone, `F-090`).

First live check: 2026-11-26 (#129), all cases as expected; trace `8cfe79bc34391e10cdab62e9b130caed` (`aorte.relay_check`, environment `local`).

Engine side (#150). Terraform puts `LANGFUSE_OTLP_ENDPOINT` (the relay URL) and `TELEMETRY_DAILY_LANGFUSE_UNIT_CAP` (`langfuse_daily_unit_cap`, default 300 per process per day: 3 x 300 x 30 = 27k of the 50k Hobby units, `F-010`) into the `worker`, `approval-api`, and `operator` containers, with `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and `TELEMETRY_RELAY_KEY` from SSM. On `aws-mvp` the engine refuses Langfuse settings without the relay key. Order: apply Terraform, write the keys (below), then deploy and start. The keys file is one line `<public>:<secret>`; split it into two mode-600 files and delete them after:

```bash
scripts/aws_mvp_secrets.sh langfuse-public-key --from-file <public-key-file> --apply
scripts/aws_mvp_secrets.sh langfuse-secret-key --from-file <secret-key-file> --apply
```

SM-6 then also sends the Langfuse check event through the relay; find it with the v2 observations API (`F-090`).

## Daily use

```bash
scripts/aws_mvp_start.sh --apply --url "$(terraform -chdir=deploy/terraform/mvp output -raw api_base_url)"
scripts/aws_mvp_shutdown.sh --apply      # also runs every night at 23:00 Africa/Cairo (INF-6)
python scripts/aws_mvp_status.py         # read-only; --json, --expect-clean
```

- Between work sessions the stack stays deployed with the instance stopped: about USD 2.60/month, mostly the 30 GiB root volume (F-076, ADR-0026). Start it when needed and stop it after; the nightly stop catches a forgotten start. The full teardown runs at the end of the MVP (#120).
- `start` waits for the instance, the ECS agent, the core service, and a `401` from `/api/approvals` through CloudFront.
- `shutdown` is idempotent. `--disable-edge` also disables CloudFront; the next Terraform apply turns it back on.
- `status` asks each service API directly. The tag search API keeps terminated and inactive records for a while (`F-070`), so `status` does not use it. It also sweeps the whole account for Elastic IPs, NAT gateways, load balancers, unattached volumes, and snapshots.

## Roll back the engine image

Deploys run only from `main` (the `aws-mvp` environment allows only protected branches and needs the owner's approval; the AWS role trusts only that environment), and each image is tagged with its full `main` commit SHA. To go back to an earlier image:

1. List the engine images still in ECR. The lifecycle policy keeps the 5 newest and ECR expires the rest in the background (6 were listed on 2026-11-26), so count on only the last 5 deploys:

   ```bash
   aws ecr describe-images --profile aws-mvp --repository-name aorte-mvp/engine \
     --query 'reverse(sort_by(imageDetails,&imagePushedAt))[].[imageTags[0],imagePushedAt]' --output text
   ```

2. Roll out that tag from your machine. The script copies the latest task definition (so the settings Terraform applied stay) and changes only the engine image; with the stack stopped it does not wait (#148):

   ```bash
   AWS_PROFILE=aws-mvp scripts/aws_mvp_rollout.sh <full commit sha>
   ```

3. Open a revert PR so `main` matches what runs again; the next deploy from `main` then replaces the rollback.

Do not point the service at an old task definition revision (`update-service --task-definition aorte-mvp-core:<N>`): that also brings back old settings that no longer match Terraform. If the bad change is a setting rather than the image, fix it through `tf_safe.sh`.

## Shell and private UIs

Port 22 is closed and the host has no public IP. Use Session Manager (needs the local `session-manager-plugin`):

```bash
aws ssm start-session --target <instance-id>
aws ssm start-session --target <instance-id> --document-name AWS-StartPortForwardingSession \
  --parameters portNumber=18025,localPortNumber=18025   # Mailpit UI; 18069 for Odoo
```

## Cleanup (teardown)

Dry run first. It lists every change and saves a destroy plan for review (no AWS changes):

```bash
scripts/aws_mvp_cleanup.sh
# owner reviews deploy/terraform/mvp/.tfsafe/plan.txt: only deletes are allowed (policy --destroy-plan)
scripts/aws_mvp_cleanup.sh --apply --confirm <account-id> --plan-id <plan-id>
python scripts/aws_mvp_status.py --expect-clean
```

- Apply empties the backups bucket, applies the reviewed destroy plan, then runs a residual sweep that deletes anything still tagged or named for the project. It deletes in dependency order:
  1. ECS service, instance, cluster, and task definitions (including inactive revisions).
  2. CloudFront: disable, wait, delete the distribution, then the VPC origin and OAC.
  3. VPC networking: gateways, subnets, route tables, security groups, and the VPC.
  4. Volumes, snapshots, ECR repositories with their images, log groups, and buckets with every object version.
  5. Cognito domain and pool, the schedule, the budget, and SSM parameters.
  6. IAM instance profiles and roles; on `--bootstrap`, also the GitHub OIDC provider (only if it is tagged for this project).

  Every Terraform resource type has a delete path, and a test enforces this (`test_cleanup_covers_every_allowed_type`). Cleanup ends by checking that nothing of the project is left.
- Lost or broken Terraform state: `scripts/aws_mvp_cleanup.sh --sweep-only`, then `--sweep-only --apply --confirm <account-id>`. It skips Terraform and sweeps by tag and name.
- Anything the account-wide sweep finds that is not tagged for the project (an Elastic IP, NAT gateway, load balancer, unattached volume, or snapshot) is listed as `REVIEW` and never deleted. `status --expect-clean` still fails while it exists, because it still costs money.
- Expect about 12 minutes. The ECS service waits in `DRAINING` and the VPC origin delete is slow (`F-070`).
- The bootstrap root goes last and only when nothing of the mvp root is left: `scripts/aws_mvp_cleanup.sh --bootstrap`, then `--bootstrap --apply --confirm <account-id> --plan-id <plan-id>`. Then run `status --expect-clean --include-bootstrap`.

## Things to know

- **CloudFront stays on pay-as-you-go.** Its Always Free allowance (1 TB, 10M requests per month, `F-065`) covers MVP traffic. Do not subscribe the distribution to a flat-rate plan: the Free plan has no VPC origins, and a subscribed distribution cannot be deleted until the plan is canceled (`F-071`, [ADR-0025](../adr/0025-cloudfront-pay-as-you-go-always-free.md)).

- **Plan JSON is sensitive.** `terraform show -json` includes sensitive variable values, such as the budget email. `tf_safe.sh` keeps plans in the gitignored, mode-700 `.tfsafe/` folder and deletes them after apply. Never attach them to issues or PRs.
- **The origin-verify value is in state** (the INF-5 exception). The state bucket is private, encrypted, versioned, and TLS-only.
- **Replacing the instance** (not stop/start) moves the VPC origin, which cannot change while a distribution uses it (`F-070`). Terraform ignores AMI and boot-script changes so this never happens by accident. A planned replace has three steps, each through `tf_safe.sh`:
  1. Point the `/api/*` origin away (a placeholder) and apply.
  2. Replace the instance, which updates the VPC origin, and apply.
  3. Point the origin back and apply.

  Expect about 10 minutes of API downtime. The policy check flags an instance replace unless `--allow-replace aws_instance.host` is passed.
- **Rotating generated passwords** (`secrets_version`) writes new SSM values, but PostgreSQL keeps the password it started with. Change the database role password first, or rebuild the synthetic data. Fixtures are deterministic (ADR-0019 decision 5).
- **Outbound needs IPv6.** The host has no IPv4 internet path. A new dependency without an AAAA record fails fast; check it before adding it (ADR-0024).

## Limits

The first live apply, deploy, smoke (all of SM-1..SM-5), end-to-end flow, and nightly stop ran on 2026-11-18 (#97, [smoke report](../../evals/aws-mvp/results/2026-11-18-smoke/summary.md)). The cost was measured in #107 (`F-076`). Cleanup has only had a live dry run; the full teardown is #120.
