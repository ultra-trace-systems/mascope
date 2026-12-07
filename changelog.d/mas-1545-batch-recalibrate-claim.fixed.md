- **Two batch Recalibrate requests on one batch no longer both run.** A
  batch **Recalibrate** read the batch's status, then set it to
  `processing` whatever it then held, so two requests that arrived close
  together could both pass the read and apply the batch's files at once;
  the first to end showed the batch as free while the other still ran. The
  claim is now one conditional write, and the request that loses it
  answers that the batch is locked, as one made while a run holds it does.
  A loser cancelled during its claim no longer frees the winner's batch.
