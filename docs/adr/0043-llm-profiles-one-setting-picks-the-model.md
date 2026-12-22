# ADR-0043: LLM profiles: one setting picks the model

- Status: accepted (owner, 2026-12-22); the default profile superseded in part by [ADR-0044](0044-claude-haiku-is-the-default-model.md)
- Date: 2026-12-22
- Issue: #259
- Extends: [ADR-0003](0003-llm-interface-and-model-selection.md) (one LLM interface) and [ADR-0031](0031-live-evaluation-workflow-and-fingerprint-deploy-gate.md) (fingerprint deploy gate). The model stays Luna `low` ([ADR-0016](0016-s2-llm-evaluation-and-model-selection.md)).

## Context

ADR-0003 says that switching models is a config change plus a new evaluation. The code did not do that: the model name, the reasoning effort, the price, the timeout and the prompt were constants, and the callers built `OpenAIClient` by name.

The providers also differ. They recommend different prompt layouts and take different request fields, so a model name alone is not enough to switch.

## Decision

1. **A profile is one row** in `src/engine/llm_profiles.json`: provider, model, effort, prompt, timeout and price with its source. The row names a prompt that lives in `proposal_provider.py`. The file holds the name of each provider's key variable, never a key.
2. **`LLM_PROFILE` picks the profile.** Empty means the default, `luna-low`.
3. **Only a profile in the `released` list can run.** An unknown or unreleased name stops startup. The evaluation can use any profile, because its evaluation comes before its release.
4. **One adapter per provider,** built by `make_client` from the profile. No other engine module names a vendor's client or key; a test checks this.
5. **The fingerprint covers the profile's own row.** Each profile needs its own report. Adding or releasing another profile does not make this report old.
6. **The deploy gate needs a passing report for every released profile,** because a setting can pick any of them.

## Alternatives

- **Separate settings for model, effort and prompt.** Rejected: they allow combinations that no evaluation covered.
- **Rows in the database or a settings screen.** Rejected for now: a change would skip the review and the deploy gate.
- **A gateway library for all providers.** Rejected: two small adapters are enough, and the boundary rule BND-3 keeps them free of dependencies.

## Consequences

- To release a model: add its row, run `llm-eval.yml` with its profile, merge the passing report, then add its name to `released`.
- Claude Haiku has two rows and is **not released**. The first comparison (`#252`) used its own runner, so it is not a release report.
- A change to the JSON file alone does not start `llm-eval.yml`. If it changes a released row, the deploy gate blocks until that profile has a new report.
- Changing `LLM_PROFILE` on AWS still needs the setting and the provider's key in Terraform. That is not added until a second profile is released.
