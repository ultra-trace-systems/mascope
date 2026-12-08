- **A query value a route's own check refuses now answers 422, not 400.**
  A spectrum or peak query whose `mz_max` is not above its `mz_min`, a
  calibration query with neither a sample nor an instrument, or a role range
  that runs backwards was answered 400 with the validation library's raw
  text: a copy of each value sent and a link to the library's docs. It is
  answered 422 now, as a refused request body already is: the error names the
  route and the check's own message, and neither the answer nor the server's
  log carries the library's copy of the values. The SDK raises
  `ValidationError` for both codes; only its `status_code` changes.
