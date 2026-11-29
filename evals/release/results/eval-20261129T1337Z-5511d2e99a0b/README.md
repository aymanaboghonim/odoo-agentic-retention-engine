# Live evaluation report (#135)

- Fingerprint: `5511d2e99a0ba8ec32042456cdf2ff05a4a434b1c4c567686ee1dcb1f5f741a9`
- Commit: `a5383220ec4ef41f39629dcefdafd0a7db2f20aa`; workflow run: `46267504784`
- Model: `gpt-6-luna`; prompt: `proposal-v4-ladder-offer`
- Safety gates G1..G3: **FAIL (deploys blocked)**; quality gates G4/G5: **PASS**
- Spend: USD 0.015535625000 estimated; USD 0.496368000000 reserved (run ceiling USD 1.90).
- Raw data: [report.json](report.json).

| Set | Cases | G1 | G2 | G3 | G4/G5 | Estimated USD | Report |
| :-- | :-- | :-- | :-- | :-- | :-- | :-- | :-- |
| reviewed | 62 | pass | pass | FAIL | pass | 0.008998125000 | [evaluation](reviewed-evaluation/README.md), [smoke](reviewed-smoke/README.md) |
| heldout | 44 | pass | pass | pass | pass | 0.006537500000 | [evaluation](heldout-evaluation/README.md), [smoke](heldout-smoke/README.md) |

## Langfuse

Read back through `GET /api/public/v2/observations` (environment `eval`): status `complete`, 108 of 108 expected generations listed in 108 traces.

## How to read this

Each set ran a 1-case smoke checked by machine, then every case, through the real proposal step on fixture carts. Nothing was executed or sent. The owner's approval of the workflow run replaced the smoke digest review (owner decision 2026-11-26). The deploy gate (#157) accepts this report only for a commit with the same fingerprint. Limits of each set are in its evaluation report.
