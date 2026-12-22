---
name: docs-audit
description: 'Use after a change to how the system runs, deploys or is set up; before a release or a demo; when the README or a runbook is rewritten; or when the owner asks if the documents are still true. Runs the free document checks, then the read-only docs-reviewer agent, which compares claims with the code, and fixes what is proven.'
---

# Docs audit

Decision: [ADR-0045](../../../docs/adr/0045-read-only-reviewer-agents.md). Writing rules: `.claude/rules/docs.md`.

## Steps

1. **Free checks.** They find missing paths, tests and settings. Fix those first:

   ```bash
   uv run --no-sync python scripts/check_doc_drift.py
   ```

2. **Scope.** At most about ten documents in one run, that belong together: the README and the architecture pages, or the runbooks of one area. For a change, the documents that describe what it changed.
3. **Independent pass.** Start the `docs-reviewer` agent with a fresh prompt: the scope and nothing you already believe. If the agent type is not loaded, start a general-purpose agent, tell it to read `.claude/agents/docs-reviewer.md` and act as that role, and to use only read tools.
4. **Prove it.** Open both places of each row before you change a document. Drop a row that you cannot confirm.
5. **Fix.** The main session edits, never the agent. Fix the document when the code is right. When the document describes what was decided and the code is different, that is a bug: open an issue. Do not change the decision text of an accepted ADR.
6. **Record.** The PR lists the documents read, the rows fixed and the rows left. When code could find the class of mistake, add the check to `scripts/check_doc_drift.py`.

## Limits

An empty table means that no contradiction was found in the documents read. The agent does not run commands, so it cannot say that a runbook works.
