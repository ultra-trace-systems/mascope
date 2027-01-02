- **The identification level follows peaky's scale and rules.** Each committed
  reading's level is derived by the reference engine's evidence-level contract
  (scale 0.13) from the facts its run records: 5b where a check rejects it, 5a
  where a competitor ion is left in its calibrated window or a ceiling holds
  it, 4c for the ion formula only, 4b for the neutral by exclusion, 4a with a
  positive fact, 3c for one named compound, 2c for one structure. One ceiling is
  low confidence: evidence under 0.80 in every sample, the score at which the
  reference engine's own grade turns from *Low* to *Good*. Another is a radical
  that only the formula search names, in an ion with an odd electron. Two buckets,
  `reagent` and `NA`, sit beside the levels. Each row and batch peak names why
  a 4c reads the ion only (`ion_only_why`) and the kinds of its facts
  (`fact_kind`, `fact_family`), in the ledgers, the batch export and the SDK.
  A batch levels each batch peak as one reading pooled over its samples. The
  claims' levels follow the scale's level map. The engine is 0.6.0. After the
  upgrade, run `relevel_runs` once to derive stored runs' levels again
  (`docs/maintaining.md`, "Re-levelling stored runs").
