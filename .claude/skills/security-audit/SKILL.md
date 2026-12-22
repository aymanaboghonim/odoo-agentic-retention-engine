---
name: security-audit
description: 'Use before a PR that touches GitHub workflows, AWS roles, Terraform, secrets, sign-in, an engine route, coupon or message sending, or a new provider; before a release; or when the owner asks if something is secure. Runs the free checks, then the read-only security-reviewer agent, proves its findings, and reports them privately because the repository is public.'
---

# Security audit

Decision: [ADR-0045](../../../docs/adr/0045-read-only-reviewer-agents.md). Private reporting: [SECURITY.md](../../../SECURITY.md).

## The first rule: findings stay private

Do not write an open weakness, or a hint about one, in an issue, a commit, a branch name, a PR or a document here. Report it to the owner in the private session. If it needs a record, use a private security advisory or the project's private files.

## Steps

1. **Free checks.** Fix what they find before the agent runs:

   ```bash
   uv run --no-sync python scripts/check_workflow_security.py
   uv run --no-sync python scripts/check_terraform_policy.py --source deploy/terraform/bootstrap --source deploy/terraform/mvp --source deploy/terraform/grafana
   bash scripts/scan_secrets.sh
   ```

2. **Scope.** Review one change, or one area: build and deploy, or the running engine. For a change, write the diff to a file outside the repository, because the agent has no shell: `git diff origin/main...HEAD > "$(mktemp -d)/change.diff"`.
3. **Independent pass.** Start the `security-reviewer` agent with a fresh prompt: the scope, the diff file, the ADRs with accepted risks, and the reason for the round. Give it no earlier findings and no guesses. If the agent type is not loaded, start a general-purpose agent, tell it to read `.claude/agents/security-reviewer.md` and act as that role, and to use only read tools.
4. **Prove it.** Check each High and Medium finding yourself, in the code or by running the check it says is weak. Mark what you did not prove. Drop what an ADR already accepts.
5. **Settings.** What the repository cannot show (environment reviewers, branch rules, live AWS state) is a question for the owner, with the page to open and what they should see there.
6. **Report.** Outcome first, then what blocks the change, then the rest, each with its fix.
7. **Fix.** One PR for each finding or small group, with a test. Its text describes the new rule, not the way in. If code can see the class of mistake, add a check. After the fix is live, a row in `docs/pitfalls.md` may describe the class (`incident-review` skill).

## Limits

A clean report means nothing was found in the files read. Name those files. It is not proof that the system is secure.
