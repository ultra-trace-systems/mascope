- **A verdict serves no `p_correct` read off a provisional curve.** The
  verdict records (`verify`, `list_verifications`, the batch and dataset
  verification reads), the **Verifications** sheet of the batch spreadsheet
  and a deposit package's copy of it now leave `p_correct` empty unless the
  curve of the run the verdict was recorded on is not provisional, as every
  other read of the value does since 1.17.0. Empty too when that run is gone
  or the verdict was recorded on a row of the batch ledger. The stored
  snapshot and the calibration's label pool are unchanged.
