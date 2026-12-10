- **TOF re-calibration rematches the batches it recalibrated.** An analysis
  batch waiting on a recalibration stayed at `recalibrate` after a
  `recalibrate_tof` pass refitted every one of its files, with the matches of
  those files removed and nothing computing them again. The pass now takes
  such a batch to `rematch` and rematches it, by the rule a batch
  **Recalibrate** applies to the other batches it refits. Its summary and
  dry run count the batches it satisfied and name those it leaves at
  `recalibrate`, and a rollback gives a batch its recalibration back.
