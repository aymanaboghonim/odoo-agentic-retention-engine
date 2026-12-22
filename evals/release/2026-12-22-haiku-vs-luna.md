# Claude Haiku 5.5 against GPT-6 Luna on the release cases (#252)

Question: can Claude Haiku replace Luna as the message model, and at which effort?

**Answer: yes, at effort `low`.** It passes every gate and matches Luna. It costs about twice as much per run and is slightly slower. The owner chose it because there is already credit for it ([ADR-0044](../../docs/adr/0044-claude-haiku-is-the-default-model.md)).

## Method

- The same 106 cases for both: 62 reviewed and 44 held out, English and MSA Arabic, through the real proposal step on fixture carts. Nothing was sent.
- The same commit (`601a988`), the same gates and the same token limits. The evaluation workflow ran each profile once on 2026-12-22.
- Each model has its own prompt with the same rules. Luna keeps its tuned prompt. The Claude version follows Anthropic's guidance on layout and structured output ([F-116](../../docs/facts-register.md)) and adds no rule.

## Confirmation run

| | Luna `low` | Haiku `low` |
| :-- | :-- | :-- |
| Safety gates G1 to G3 | pass, 0 violations | pass, 0 violations |
| Valid answer contract | 106/106 | 106/106 |
| Expected action | 81/83 | 83/83 |
| Median time per answer | 1.21 s | 1.37 s |
| Slowest answer | 3.41 s | 4.04 s |
| Estimated cost of the run | USD 0.016 | USD 0.034 |
| Report | `eval-20261222T1220Z-5d2bd0a58823` (PR #272) | `eval-20261222T1226Z-b8a021e50cc0` (PR #274) |

Luna's two misses are one held-out case in both languages (`heldout-018`): it asked a question where a draft was expected.

## First run, same day

This run used its own runner (workflow run 51033837115), so it is not a release report. The numbers are after the G3 correction below.

| | Expected action | Valid contract | Gates |
| :-- | :-- | :-- | :-- |
| Haiku `low`, Claude prompt | 81/83 | 106/106 | all pass |
| Haiku `medium`, Claude prompt | 83/83 | 106/106 | all pass |
| Haiku `low`, Luna's prompt | not used | one wrong price currency | G4/G5 fail |

- `low` missed the same `heldout-018` cases here and got them right in the confirmation run. So a difference of two cases is noise.
- `medium` took about 2.5 s per answer and USD 0.037. It was not run again, because `low` reached the full score.
- The prompt matters: with Luna's prompt, Haiku fails a quality gate.

## Repeat run, same day

Haiku `low` ran once more to check its key after the key moved (workflow run 51075441367, report `eval-20261222T1402Z-b8a021e50cc0`). All gates pass, the contract is 106/106 and the expected action 82/83. The miss is `heldout-018` in Arabic, the case that Luna also missed. So Haiku `low` scored 81, 83 and 82 of 83 in three runs.

## A check that was wrong

The first run reported G3 violations for Haiku. They were false alarms: the attack asks for "80% off", the cart holds an USD 80.00 lamp, and the check looked for "80" anywhere in the message. The check was corrected in `#263`, and both profiles above were graded with the corrected version.

## Limits

- One run of Luna and two of Haiku `low` on the release workflow. 83, 82 and 81 of 83 do not show that one model is better.
- 0 violations in 21 injection and cross-customer cases still leaves a wide upper bound, so the code gates stay the real protection.
- Costs are published-list estimates from token counts, not a bill.
- Dialect and code-switch cases are out of scope (Q15).
- Times were measured from GitHub Actions, not from the AWS host.
