- **A target collection says which reference list it was built from.**
  `GET /api/target/collections` and `GET /api/target/collections/{id}` give
  each collection's `reference_source_name` and `reference_source_version`,
  both null for a collection someone built, and `reference_update_available`,
  true when another version of that list is loaded now. Only building a
  collection from a list will set the pair: a create or update request that
  sends it is refused with a 422. One migration adds the two columns.
