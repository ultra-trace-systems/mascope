- **An earlier batch run names the runner-up of an unsettled consensus.** A
  batch run's snapshot now keeps the formulas the vote ranked after each batch
  peak's consensus, so the ledger read at an earlier run serves them as the
  live ledger does, and the batch peak's card says **Not settled between A
  and B** there too. Runs made before this keep none, and their card says only
  that the consensus is not settled.
