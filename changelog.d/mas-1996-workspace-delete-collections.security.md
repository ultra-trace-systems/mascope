- **Deleting a workspace deletes its target collections too.** They used to
  stay as global collections. The delete dialog now says how many collections
  go; their compounds stay in the shared library. The delete is refused, and
  names the collection and the mode, while an ionization mode in use names one
  of them. The cleanup of empty instrument workspaces keeps a workspace that
  still holds a collection. After the upgrade, run
  `mascope prod db script run report_global_collections` once: it lists the
  global collections, for a global admin to delete or assign those a deleted
  workspace left behind.
