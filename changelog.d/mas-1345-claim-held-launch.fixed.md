- **A launch right after a run completes is no longer refused with nothing to
  follow.** A run reads `completed` and then folds into the batch peaks while
  it still holds the sample, so a launch at that moment got a 409 naming no
  run. That 409 keeps its code `assignment_in_flight` and now says
  `claim_held: true` with a message that the same request goes through once
  the other has finished. The SDK's `peak_assignments.assign` sends the launch
  again while it says so, and `AssignmentInFlightError` carries `claim_held`.
  **Assign sample** shows the new message (#3691).
