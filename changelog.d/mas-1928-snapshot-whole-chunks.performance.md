- **A batch run's snapshot is written in a few statements.** Each batch run
  first stores the batch's ledger as the run before left it. That write went
  out as hundreds of small inserts, and now goes out in chunks of 500 batch
  peaks. On a demo batch of 3,101 batch peaks it takes 7 statements instead
  of 1,405. What is stored does not change.
