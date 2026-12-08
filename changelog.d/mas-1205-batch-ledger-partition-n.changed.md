- **The batch ledger's Samples column reads n/N.** N is the number of samples folded
  into the batch peak's ionization mode and instrument type, so a batch of both
  polarities or both instrument types, or one with samples not yet folded, no longer
  needs the batch's sample list as a guess. The batch-peaks read serves each
  partition's count as `partition_samples`, on the live ledger and on an earlier run's.
