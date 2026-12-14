- **An imported run states its level on the reference's scale.** The
  `engine_level` of a per-sample or batch import takes the reference engine's
  scale 0.13 verbatim: `2c` and `4c` beside Mascope's codes, and the scale's
  two buckets, `reagent` and `NA` (not assessed). They were refused with a
  422. The app shows only the codes Mascope's own scale has; the SDK checks
  the same codes before it uploads.
