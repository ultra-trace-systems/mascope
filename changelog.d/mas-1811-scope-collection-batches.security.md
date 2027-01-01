- **A global target collection no longer shows which batches of other
  workspaces use it.** Its batch list, and the count beside it, now cover only
  the batches in workspaces you belong to; a global admin still sees them all.
  Before, any signed-in account could read the names and ids of every batch
  using the collection. Saving the list changes only the batches you see: the
  others stay attached, and naming one is refused.
- **A sample's calibration is read only by those who can read the sample.**
  Reading the m/z calibration stored for a sample, or the parameters its
  calibration would start from, now needs at least guest in the sample's
  workspace.
