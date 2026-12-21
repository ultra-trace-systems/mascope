- **Converting a raw file again, or rebuilding its peak store, no longer
  overlaps a run on the same file.** `reconvert_raw_files` and
  `rebuild_stale_peak_stores` now take the file's processing claim, as
  **Re-process** and the pipeline do. The file shows as queued meanwhile,
  and neither starts on it. A file whose processing is queued or under way
  is skipped and named; a dry run of `reconvert_raw_files` names it too.
  Once the step ends, the file gets back the status it had, unless
  something else set one meanwhile. A stopped rebuild finishes its file
  before it gives the file back (#3799).
