# ADR-0037: OpenAI data sharing stays off; billing drift is one-sided and checks two days back

- Status: accepted (owner, 2026-11-29)
- Date: 2026-11-29
- Issue: #175
- Supersedes in part: [ADR-0034](0034-billing-reconciliation-in-its-own-environment.md), only the drift rule (|drift| above USD 0.10) and the target day (yesterday). The environment, schedule, report, and BR-1 stay.

## Context

The first scheduled billing runs (#175, `F-104`) showed three things:

- **OpenAI's cost for a UTC day appears late:** 16 to 19 h after the day ends.
- **GitHub starts schedules late:** the 06:23 UTC run started 9 h 21 min late. So checking "yesterday" at 06:23 almost always gives `unknown`.
- **OpenAI billed USD 0 for real calls.** The organization had data sharing enabled, and its complimentary daily tokens "will not appear as a cost". The dollar comparison could not find anything, and our synthetic API traffic was being shared with OpenAI.

The engine's estimate prices every input token at the full rate (`F-005`) and does not read cached tokens. It is an upper bound: caching or free tokens only lower the bill. The one case where the price goes up, prompts over 272K tokens, cannot happen with our 4,000-token input limit.

## Decision

1. **Data sharing is off** for the OpenAI organization (owner, 2026-11-29), so costs are real list prices: cents a day. It must never be on while any real customer data can reach OpenAI.
2. **The job checks the day before yesterday** (`LAG_DAYS = 2`), about 30 h after the day ends. The 7-day window stays.
3. **Drift is one-sided (BR-2).** A day is `drift` only when OpenAI bills more than the estimate by over USD 0.10. That is a call outside the engine's ledger. A lower bill is `pass` and shows in the report.
4. **A missed run alerts:** "Provider billing job missing" fires when there is no billing result in Grafana for 50 h. Every other rule keeps "no data is OK".

## Alternatives

- **Reconcile tokens instead of dollars** (OpenAI Usage API against the engine's token counters). It works even with free tokens, but it adds a second data source for little extra value once data sharing is off. Rejected by the owner.
- **Run at 22:23 UTC and keep "yesterday".** That gives only about 3 h of margin over the 19 h we measured. Rejected.
- **Keep data sharing for free tokens.** It saves cents, but costs stay invisible and it is the wrong setting for real data. Rejected.

## Consequences

- Billing alerts come one day later.
- Real spend is visible from 2026-11-30, the first full day with data sharing off.
- The first paid evaluation after this (#193, #199) is reconciled two days after it runs.
