- **The SDK no longer presents `p_correct` as a served value.** The `get()`,
  `detail()` and batch-peak `members()` docstrings and the SDK README say
  `p_correct` is empty while the confidence curve a run read it at is
  provisional, as every shipped curve is today. Example notebook 10 prints a
  row's tier and evidence, and notebook 11 no longer compares an empty
  Mascope column against a published engine's own figure.
