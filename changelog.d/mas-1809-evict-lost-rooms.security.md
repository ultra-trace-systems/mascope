- **An open tab stops receiving updates from a workspace its user can no longer
  read.** Access was checked when a tab started listening and not again, so a
  member removed from a workspace kept receiving its live updates, record data
  included, until the tab reconnected. The server now checks again, and stops
  the updates, when a member is removed or given another role, a workspace is
  deleted, a dataset moves to another workspace, or an account's global role
  changes.

- **The two-factor enrolment requirement covers live updates too.** An account
  the server requires to set up two-factor authentication was refused by the
  API until it did, but its open tabs could still receive live updates. They
  now receive none until the setup is done. Resetting an account's second factor
  takes its open tabs to the setup screen. Agents and SDK clients, which sign in
  with a token, are not affected.
