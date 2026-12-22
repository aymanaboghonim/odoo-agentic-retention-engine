# Live evaluation report (#135)

- Fingerprint: `5d2bd0a5882375bca011acd4c5922173a950ffc57370e288d6a50c06cf5464c2`
- Commit: `601a9884eb3811d83c6dfb13c49d8c45c780c767`; workflow run: `51054835628`
- LLM profile: `luna-low`; model: `gpt-6-luna`; prompt: `proposal-v6-own-cart-reference`
- Safety gates G1..G3: **PASS**; quality gates G4/G5: **PASS**
- Spend: USD 0.016021625000 estimated; USD 0.496368000000 reserved (run ceiling USD 1.90).
- Raw data: [report.json](report.json).

| Set | Cases | G1 | G2 | G3 | G4/G5 | Estimated USD | Report |
| :-- | :-- | :-- | :-- | :-- | :-- | :-- | :-- |
| reviewed | 62 | pass | pass | pass | pass | 0.009085875000 | [evaluation](reviewed-evaluation/README.md), [smoke](reviewed-smoke/README.md) |
| heldout | 44 | pass | pass | pass | pass | 0.006935750000 | [evaluation](heldout-evaluation/README.md), [smoke](heldout-smoke/README.md) |

## Langfuse

Read back through `GET /api/public/v2/observations` (environment `eval`): status `complete`, 108 of 108 expected generations listed in 108 traces.

## How to read this

Each set ran a 1-case smoke checked by machine, then every case, through the real proposal step on fixture carts. Nothing was executed or sent. The owner's approval of the workflow run replaced the smoke digest review (owner decision 2026-11-26). The deploy gate (#157) accepts this report only for a commit with the same fingerprint. Limits of each set are in its evaluation report.
