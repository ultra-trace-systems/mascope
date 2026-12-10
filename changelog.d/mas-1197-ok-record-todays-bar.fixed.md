- **TOF re-calibration judges an `ok` record by today's quality bar.**
  `recalibrate_tof` never lets a fit below the bar replace a record stored
  `ok`, but it took that status as the release that wrote it set it. After
  the bar tightened to 7 ppm and three ions for a mode-0 fit, a record
  stored `ok` on two ions, or at 8 ppm, still kept a refit that failed for
  the same reason, and the file kept the older fit. The old record is now
  judged by today's bar too, and only an issue it does not raise holds the
  fit back; a record whose fit statistics cannot be judged keeps the old
  rule. The dry run now weighs each file's whole stored record, as a run
  does, so the two no longer disagree on an extrapolated fit, and it counts
  the stored `ok` records today's bar fails, by the issue. A `kept` ledger
  event names the issues that held the fit back and the old record's own.
