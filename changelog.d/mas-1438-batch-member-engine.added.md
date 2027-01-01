- **A batch peak says which engine read its samples.** A sample folded from a run
  another engine published now counts as that engine's on its batch peaks, and so does
  a member a batch import re-points. A member one of Mascope's own batch steps rewrites,
  such as the batch search, counts as Mascope's. Opened from the *Batch peaks* ledger,
  the peak inspector's batch line adds *3 of 10 samples read by* the engine where any
  sample was. The batch ledger serves the count per engine on each row as
  `member_engines`, which the SDK's batch ledger frame takes as it comes. The upgrade
  fills in the members that still read an imported run's row. Other members folded before
  this release are counted once their sample folds again, and a batch result imported
  before it counts as its engine's once it is imported again (#1882).
