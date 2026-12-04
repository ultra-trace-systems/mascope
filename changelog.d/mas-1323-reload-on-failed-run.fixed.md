- **Assign sample no longer waits on a run that is over.** A run that failed,
  was cancelled or was an abandoned import now tells every open view of its
  batch, as a completed run already did. Before, a run started by someone
  else, during upload or ended by a worker shutdown kept reading as running
  there, and held **Assign sample**, until the page was reloaded.
