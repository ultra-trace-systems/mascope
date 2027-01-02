- **An open tab stops receiving updates from a workspace its user can no longer
  read.** Access was checked when a tab started listening and not again, so a
  member removed from a workspace kept receiving its live updates, record data
  included, until the tab reconnected. The server now checks again, and stops
  the updates, when a member is removed or given another role, a workspace is
  deleted, a dataset moves to another workspace, or an account's global role
  changes.
