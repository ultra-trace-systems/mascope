- **Deleting a sample takes it out of its batch's peaks.** A batch peak's
  sample count and consensus kept counting a deleted sample, and a batch peak
  whose samples were all deleted stayed in the ledger and the chart with
  nothing behind it. Both are now put right at once, also when a sample is
  moved to another batch and when its file is processed again. Deleting
  samples from a large batch takes longer for it. Batch peaks left stale by an
  earlier deletion are not repaired by this.
