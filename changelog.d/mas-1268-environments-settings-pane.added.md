- **Environments in Settings, and each list's regimes in Reference lists.**
  **Settings** > **Data** > **Environments** shows the environment registry
  to everyone signed in: each environment's key, label, chemistry context and
  regimes, the shipped ones marked, and the retired ones behind **Show
  retired**. The global editor role or higher adds, edits, retires and
  restores one there, and deletes one Mascope does not ship. The **Reference
  lists** dialog shows the regimes each list declares and marks a list that
  is always active. `GET /api/reference/sources`, and the SDK's
  `reference.sources()`, return `applies_to_contexts` and `always_active` for
  each source, null where its load recorded none (#3617).
