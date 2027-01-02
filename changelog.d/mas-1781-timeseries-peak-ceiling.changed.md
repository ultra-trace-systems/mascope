- **The AI toolkit computes any number of missing peak timeseries.**
  `compute_timeseries` in `mascope_ai`, and its MCP tool, refused a call for
  more than 500 peaks, because each peak was a request that read the data file
  back. The server now computes up to 500 peaks per request, so the ceiling is
  gone. It stays at 500 against an older server that still takes one request
  per peak, and the refusal says so. A `max_peaks` given to a call or to
  `Toolkit` holds on every server. In the SDK,
  `samples.compute_peak_timeseries` takes `max_one_by_one`, a limit for that
  slow path alone, and raises `OneByOneLimitError` above it.
