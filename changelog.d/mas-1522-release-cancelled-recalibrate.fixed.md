- **A cancelled batch Recalibrate no longer leaves its batch locked.** A batch
  **Recalibrate** that was cancelled, or that stopped on an unexpected error,
  kept its batch at `processing` until the next restart, so every later
  **Recalibrate** of it answered that the batch was locked. The batch now goes
  back to `recalibrate` if it waited on one, else to `rematch`; a status set
  on it while the run went on stays.
