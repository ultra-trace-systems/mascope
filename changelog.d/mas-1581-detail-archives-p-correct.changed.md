- **The assignment detail withholds every provisional P(correct) inside it.**
  The detail of one assignment, an edit's answer and the detail of a row read
  off the batch ledger no longer carry a `p_correct` read off a provisional
  curve anywhere: not in the winner a hand edit displaced or the row it
  replaced, not in the row a batch claim rewrote, not in the member readings
  a batch record displaced, and not as the corroboration `boost`. The stored
  rows keep their values, so an undo puts them back unchanged.
