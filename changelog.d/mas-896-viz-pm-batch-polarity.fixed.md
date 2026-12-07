- **A viz view no longer flags the other polarity's run change on a formula
  read from a `+-` batch.** A polarity-switching batch that reads a negative
  formula is followed in the negative polarity only, so a change of engine
  run between the positive batches beside it is not flagged on that
  formula's series, periods, spectrum or normaliser. A formula whose
  mechanism names no charge is still followed in both. `key_polarity` in
  `mascope_viz.data.store` reads the charge a series key is read in.
