- **Find acquisition samples by a filter, across instruments and days.**
  `POST /api/samples/search` returns a page of the acquisition samples a
  filter selects, and `POST /api/samples/facets` counts them per instrument,
  chemistry, polarity, month, rounded m/z range, instrument type and method.
  The filter is one versioned JSON object (`{"v": 1, ...}`) with the clauses
  `datetime_utc` (a half-open range on the sample's start, `to: null` for no
  end), `instrument`, `chemistry`, `polarity`, `mz_range` (`covers` or
  `overlaps`), `instrument_type` and `method`. Every clause must hold, and a
  list inside a clause is any-of. A person finds the samples of the
  instruments whose workspace they belong to; an analysis copy is never
  found. Both routes take an API token, for the SDK.
