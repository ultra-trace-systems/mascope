- **The inspector card's Batch tile counts the samples on every row in a batch peak.**
  *Samples it is in* read a dash on most of a run's own rows, and on source ion and
  artifact rows, though their batch peak has the count. The sample detail now serves
  the batch peak's sample count and the samples folded into its ionization mode and
  instrument type, the same N as the batch ledger's **Samples**, and the tile reads
  *n of N* from them. In the API and the Python SDK the detail row's new fields are
  `batch_n_present` and `batch_n_samples`. (#3386, #3720)
