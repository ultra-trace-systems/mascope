- **A figure route draws a chart over a batch or a window.**
  `POST /api/figures` takes a chart kind (`species_series`, `diurnal` or
  `period_boxes`), a scope and the kind's parameters, and answers the
  visual digests' Figure spec with its binned data and a provenance block:
  the batch, its ledger run and engine version, the bin width and the
  normalisation. A `batch` scope draws the whole batch; a `window` scope the
  samples whose start falls inside it. API tokens may call it, as the two
  series routes it reads from. A `range` or `now` scope answers 501 until
  the phase that serves it ships.
