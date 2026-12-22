# ADR-0044: Claude Haiku is the default model, Luna is the backup

- Status: accepted (owner, 2026-12-22)
- Date: 2026-12-22
- Issue: #275
- Supersedes in part: the model choice of [ADR-0016](0016-s2-llm-evaluation-and-model-selection.md) and of [ADR-0043](0043-llm-profiles-one-setting-picks-the-model.md) (Luna `low` as the default). The rest of both stays.

## Context

[ADR-0043](0043-llm-profiles-one-setting-picks-the-model.md) made the model a setting, and only Luna was released. The owner already has credit for Claude and asked for Haiku if the results are the same, at the lowest effort that keeps them.

Both profiles ran the 106 release cases on the same commit, each with its own prompt and the same rules ([comparison](../../evals/release/2026-12-22-haiku-vs-luna.md), prices in [F-005 and F-116](../facts-register.md)):

- Both passed every gate, G1 to G5.
- Haiku `low` took the expected action in 83 of 83 cases, Luna in 81 of 83.
- One run cost about USD 0.034 with Haiku and USD 0.016 with Luna. The median answer took 1.4 s and 1.2 s.

## Decision

1. **`claude-haiku-low` is released and is the default.** An empty `LLM_PROFILE` runs it.
2. **`luna-low` stays released as the backup.** `LLM_PROFILE=luna-low` switches back without a code change. There is no automatic switch: when the model fails, the circuit breaker and the fixed rule still decide ([ADR-0022](0022-runtime-state-fixed-rule-fallback-and-breaker.md)).
3. **`claude-haiku-medium` is not released.** `low` already has the full score on these cases, so `medium` can only add time and cost here.

## Alternatives

- **Keep Luna.** It is cheaper and a little faster. Not chosen: the difference is under two cents for 106 answers, and the owner has Claude credit.
- **Haiku `medium`.** The first run gave the same score as `low` has now, about a second slower per answer.
- **Release only Haiku.** Rejected: the AWS host has not been measured against the Anthropic API yet, so a tested backup is needed.

## Consequences

- The choice rests on equal results plus the credit, not on better quality. Two cases in one run is within noise: in the first run Haiku `low` missed the same two cases as Luna.
- **A deploy needs a passing report for both profiles.** A merge that changes a covered file starts the evaluation of the default only. Start Luna's by hand with `-f profile=luna-low`, after the first one has started. That is two approvals and about five cents.
- **A stack without `ANTHROPIC_API_KEY` must set `LLM_PROFILE=luna-low`.** AWS has neither setting today, so it must not deploy this version before `#269` adds them. It stays on Luna until a live check shows that the host reaches the Anthropic API.
- The two old manual evaluation runners know only the Luna prompt, so they refuse to continue now. They are covered files, so the fix waits for the next covered change (`#276`). The workflow is not affected.
- Haiku can stop with a `refusal`. The adapter treats it as an incomplete answer, so nothing is sent.
