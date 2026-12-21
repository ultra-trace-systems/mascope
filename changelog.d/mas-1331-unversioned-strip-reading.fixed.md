- **A sample's run that reads an unversioned isotope-line strip no longer looks
  like the strip's own rewrite.** A run that reads a strip record no batch stage
  version stamped now cites version 0, so the batch peak members read serves
  its row under `batch_read`, not with `batch_stage: "isotope_lines"`. A row
  written before this fix keeps its old mark until its sample is assigned
  again.
