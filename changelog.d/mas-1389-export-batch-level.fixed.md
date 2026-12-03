- **The batch ledger export carries the level the batch stated.** A sample with no
  run of its own now exports the level the batch stated of it, with its evidence
  and lift, where the columns were empty before. A new `level_source` column, right
  after `level_lift`, says whose level a row carries: `run` or `batch`. Every other
  column keeps its name and place.
