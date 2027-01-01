- **The batch ledger names the target its consensus is.** Each batch peak
  now carries `consensus_target_id`, the target compound its members agree
  on, on the live ledger, the series and an earlier run's snapshot alike.
  Before, a batch peak showed its target only when the compound declared a
  name or an InChIKey, so a batch of unnamed targets read as having none.
