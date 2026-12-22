---
name: pitfall-check
description: 'Use before risky work: a deploy, a change to a workflow, a role or Terraform, a paid evaluation, a live AWS session, or a merge of several PRs. Picks the past mistakes in docs/pitfalls.md that can happen again in this change, runs their guards, and names what no guard covers.'
---

# Pitfall check

The register is [docs/pitfalls.md](../../../docs/pitfalls.md). It takes a few minutes and costs nothing.

## Steps

1. **Read the change**, not its description: `git diff --stat origin/main...HEAD`, then the risky files.
2. **Pick rows.** Read every row. Keep one when the class of mistake can happen in this change, also in another file than the guard tests. Say why in a few words.
3. **Run the guards** of these rows together: `uv run --no-sync pytest -q <test> <test>`. For a `rule:` guard, read the rule and check the change against it yourself.
4. **Look for the gap.** A guard often tests one file. If the change adds a second file of the same kind (a new workflow, a new exporter), check that file by hand and extend the guard to it.
5. **Decide.** A failed guard or an open gap stops the risky step until it is fixed.
6. **Report** in one short table: row, why it applies, result. Put it in the PR or the session, without private details.

A new failure during the work goes to the `incident-review` skill.
