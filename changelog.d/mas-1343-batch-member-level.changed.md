- **After Assign batch, a sample with no run of its own states identification levels.**
  The batch already stated a level for each reading when it folded a sample or judged it
  in a pass, but did not keep it. It now keeps the level with the sample's peak. The
  sample ledger and the inspector show it with its why and what would lift it, marked
  with the batch's `#`. The why says the fold or a pass stated it. The batch ledger's
  split over its samples counts these levels, and the level popover says how many are
  the batch's. They count in no consensus vote and move no tier. The batch peak's own
  level still reads only the samples' runs. A sample folded before this update gets its
  levels when a pass next judges it or it is folded again. In the API, a derived row's
  `batch_level` says in `about` whether it is of this sample's peak (`member`) or the
  batch peak (`batch_peak`), and the level and member reads carry `level_source`.
