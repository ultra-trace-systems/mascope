- **The inspector card no longer keeps a measurement asked for before a reload.**
  An alternative score, a row's evidence or an identity's measurement that was
  still loading when the ledger reloaded answered as before, but was cached
  over the reload and shown until the next one. It is now dropped, and a newer
  request for the same row keeps its place and its loading state.
