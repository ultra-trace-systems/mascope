- **A calibrant's new formula flags its batches for recalibration.** Changing
  the formula of a compound in an ionization mode's calibration collection, or
  deleting the compound, flagged only a rematch, and nothing on a batch the
  collection was not attached to, so the files stayed fitted on the old
  calibrant. The batches with files of that mode are now marked for
  recalibration, as after an edit of the collection itself.
- **Editing an ion's match parameters for several instruments refreshes every
  affected batch.** Open views of the batches of all but one of the
  instruments kept showing the old matches until they were reloaded.
