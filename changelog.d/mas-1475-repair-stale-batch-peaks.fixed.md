- **A rebuild of the batch ledger repairs what an older sample deletion
  left.** Before the fix for deleting a sample, a delete left the batch
  peaks that sample sat on counting it, and one it alone had stayed in the
  ledger with no members. A rebuild only recomputed the batch peaks its own
  folds touched, so it never put them right. A rebuild of the ledger,
  **Re-assign from scratch** or a pass that folds its samples first, now
  also counts again each batch peak whose count no longer matches its
  members, and removes one left with none.
