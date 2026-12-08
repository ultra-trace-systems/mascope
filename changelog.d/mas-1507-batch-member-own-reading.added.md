- **The batch peak reads serve each member's own reading and the vote's
  runners-up.** The members read of one batch peak serves, beside the
  formula, ion and role of each member's run row, the member's own:
  `member_formula`, `member_ion_formula` and `member_role`, which the
  batch's vote reads and which differ from the row's where a batch stage or
  a pin rewrote the member and left the row alone, and `pinned`, whether the
  member reads the identity the batch peak is pinned to. The series read
  serves each member's role in `roles`, beside `tiers`, also off an earlier
  run's snapshot. The batch ledger and series reads serve `alternatives`:
  the formulas the vote ranked after the consensus, by evidence, each with
  its evidence share and its members. No existing key changes.
