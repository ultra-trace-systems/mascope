- **A batch Recalibrate keeps its batch busy until every file is re-fitted.**
  The batch went back to waiting on a rematch as soon as its first file
  was applied, so a second Recalibrate or a rematch could start on it
  while the first run still re-fitted the others. The batch now reads
  busy until the run ends; other batches that share a file are flagged as
  before.
