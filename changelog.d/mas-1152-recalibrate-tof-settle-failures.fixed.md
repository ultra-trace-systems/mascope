- **The TOF re-calibration's summary shows what its matching could not do.**
  `recalibrate_tof` counted a batch whose rematch raised or did not succeed
  as rematched, and never printed the acquisition samples whose match raised
  or the batches it could not give their modes' current collections. The
  summary now counts only the rematches that succeeded, and prints each of
  those failures under it when there is one; the ledger names them. Each
  batch it cannot give the current collections is also logged as a warning.
