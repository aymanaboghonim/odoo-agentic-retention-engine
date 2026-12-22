---
name: incident-review
description: 'Use after a failure, before calling it fixed: a failed deploy, a failed run on main, a wasted paid run, a wrong result in a live check, or a bug the owner caught. Finds the root cause and the class of mistake, adds a guard for the whole class, and records it in docs/pitfalls.md for a public reader.'
---

# Incident review

A fix stops one failure. A guard stops its whole class. The register is [docs/pitfalls.md](../../../docs/pitfalls.md).

## First: is it an open security weakness?

If it can still be used against this repository or the deployment, or a secret or personal data was exposed, stop here:

- Do not write it in an issue, a commit, a PR or the register. All of them are public. Use the private route in [SECURITY.md](../../../SECURITY.md) and tell the owner.
- A leaked secret is rotated first. Deleting the text does not help: public history is already copied.
- Add the register row only after the fix is live and the owner agrees. Describe the class, not the way in.

## Steps

1. **Facts.** Run IDs, commits, times, cost. Read them from logs or the API, not from memory. Note what is unknown.
2. **Direct cause.** The line, setting or step that failed.
3. **Why no gate caught it.** Go through the checks that exist (`make ci`, the evaluation, the deploy gate, smoke, alerts) and say why each did not see it.
4. **Class.** Say the general mistake in one sentence. If the register has that class, its guard has a gap: fix the guard and add the issue to the row. Do not add a second row.
5. **Guard.** Prefer a test. Prove it: break the code once, see the test fail, restore. If only a written rule is possible, put the rule in a skill or `docs/process.md` and name that file. If no guard can be built now, open an issue; the row waits for it.
6. **Row.** Add it in the same PR as the fix, and run `uv run --no-sync python scripts/check_pitfalls.py`.

## Writing for a public reader

- Say what kind of thing went wrong and what stops it now. Link the issue; copy no log lines.
- No secrets, account or resource IDs, IP or email addresses, host names, customer data, or names of people, clients or other projects. Say "the account ID", not its value.
- The check refuses the shapes it knows. It cannot see a name or a hint about an open weakness, so read the row again yourself.
