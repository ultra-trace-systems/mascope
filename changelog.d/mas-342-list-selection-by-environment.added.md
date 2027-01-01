- **A batch's environments select the reference lists its runs read.** A list
  that declares regimes is read only when the environments of the batch's
  samples name one of them; an always-active list, a list that declares none,
  and every database are read as before. One sample with no environment makes
  the batch read every list, so an untagged batch is read exactly as before.
  On *Auto*, a sample whose environments name one chemistry context takes it,
  after the one its batch or dataset names. Each run records the environments,
  the regimes and the name and version of every list it read. The assign
  dialog shows the batch's environments, the lists left out, and warns when
  samples were retagged since their last run; nothing re-runs by itself.
