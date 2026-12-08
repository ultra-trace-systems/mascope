- **No P(correct) is served while its curve is provisional.** The API, the
  Python SDK and the batch ledger CSV keep their `p_correct` fields, but they
  are empty on every row whose run read the value at a provisional
  confidence curve, as every curve that ships is today;
  `p_correct_provisional` still says why. This covers a sample's
  assignments, the assignment detail, a batch's member rows and the
  *Export ledger (CSV)* column. Tiers, levels and evidence do not move, and
  a run read at a curve that is not provisional serves its values as before.
