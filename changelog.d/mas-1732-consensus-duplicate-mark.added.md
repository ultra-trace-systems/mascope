- **Two batch peaks with one reading are marked.** Where the fold makes one ion
  twice, two batch peaks of one instrument type and ionization mode read the same
  ion: the same formula through the same mechanism. Each such batch peak now names
  the one with the most members, its principal, with the gap between the two in
  ppm and whether they are one line the fold split (`same_line`, at most half the
  peak width apart), two resolved lines (`resolved`) or of no known width
  (`unknown_width`). The batch ledger serves it as `shared_reading`, and
  *Export ledger (CSV)* and the SDK's member rows carry it as
  `shared_reading_principal`, `shared_reading_gap_ppm` and
  `shared_reading_kind`. A flag only: no tier, level or count changes (MAS-1732).
