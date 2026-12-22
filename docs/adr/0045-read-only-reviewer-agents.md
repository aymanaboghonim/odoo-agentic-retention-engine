# ADR-0045: Read-only reviewer agents, started by a skill

- Status: accepted (owner request, 2026-12-22)
- Date: 2026-12-22
- Issue: #282 (security), #224 (documents)
- Facts: [F-117](../facts-register.md)

## Context

[ADR-0021](0021-claude-code-agent-harness.md) added no custom agents, because the built-in `code-review` skill covered a read-only reviewer. [process.md](../process.md) allows one when it needs different permissions or a different job.

Two jobs now need it. More of the deployment moves into GitHub Actions, so a change can reach AWS roles and keys, and the owner asked for a security agent that reviews the work. The design review (#213) found documents that the code contradicts. In both, the session that wrote the change is a weak judge of it: it repeats its own assumptions.

## Decision

1. **Checks first, agent second.** A rule that code can decide is a check in `make ci`. An agent reads only what a check cannot judge. When an agent finds a class of mistake that a check can see, the fix adds the check.
2. **Reviewer agents live in `.claude/agents/` and can only read.** Their tools are `Read`, `Glob` and `Grep`: no shell, no network, no edit. `scripts/check_agent_config.py` fails on any other tool, on a missing tool list (it would inherit every tool, `F-117`), and on hooks, MCP servers or a permission mode.
3. **A skill starts each agent**, with a fresh prompt: the scope and the reason, never earlier findings. The skill says when to run it and what to do with the report. The main session proves each serious finding again before anyone acts on it.
4. **Security findings are private.** The repository is public. An open weakness goes to the owner in the private session, or to a private advisory ([SECURITY.md](../../SECURITY.md)), never to an issue, a commit or a PR. A fix describes the new rule, not the way in.
5. **On request, not in CI.** An agent run is part of a working session.

This replaces the "custom subagents" line in the alternatives of ADR-0021. The rest of that ADR stands.

## Alternatives

- **The built-in `code-review` and `security-review` skills only.** They look at one change. They do not know this repository's accepted risks, and they do not review what already exists.
- **An agent in GitHub Actions on each PR.** It needs a provider key next to text that a stranger can write, costs money on each push, and its comments are public. Not now.
- **A shell for the reviewer, limited by its prompt.** A prompt is not a permission. The skill gives the reviewer a diff file instead.

## Consequences

- A clean report means "nothing found in the files read", not "safe". GitHub settings and the live AWS account are open questions in every report.
- The agent and the skill need care: a wrong instruction repeats in every review. Changes to them go through a PR like code.
