- **A species chart marks a run change only on the formulas it moves.**
  `species_series` in `mascope_viz` put the "engine run" rule on every
  formula panel, though a formula is read in one polarity only: a change
  between the negative batches was drawn on a positive formula's panel
  too. Each panel now gets only the changes of its formulas' polarities,
  or of the formula it is divided by, and the note names the species a
  change moves. A polarity-switching batch still marks both.
