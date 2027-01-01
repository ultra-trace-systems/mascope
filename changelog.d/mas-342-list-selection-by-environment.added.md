- **A batch's environments select the reference lists its runs read.** A list
  that declares regimes is read only when the environments of the batch's
  samples name one of them; an always-active list, a list that declares none,
  and every database are read as before. One sample with no environment makes
  the batch read every list, so an untagged batch is read exactly as before.
  On *Auto*, a sample whose environments name one chemistry context takes it,
  after the one its batch or dataset names. Each run records the environments,
  the regimes and the name and version of every list it read. The assign
  dialog shows the batch's environments and the lists left out, and warns
  when the environments changed since samples were last assigned. Nothing
  re-runs by itself: **Re-assign** then reads the lists again, except for a
  sample with a run of its own.
