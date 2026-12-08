- **A calibration apply releases only the batches it took.** Two applies on
  files of one batch, started close together, could both count the batch
  as theirs, and the one that failed first showed it as free, or back at
  **Recalibrate**, while the other was still rewriting its files. An apply
  now holds only the batches its own **processing** write changed, and one
  cancelled just after that write still releases them.
