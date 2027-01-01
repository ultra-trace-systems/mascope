- **Build a batch from a sample filter, and refresh it.**
  `POST /api/sample/batches/from-filter` makes an analysis batch in a dataset
  of your own from a finder filter, copies the samples it selects in the
  background and flags the batch for matching. Above 100 samples, or the
  `confirm_above` you send, it asks first with a 409 that gives the count. The
  batch keeps the filter as its recipe (`source_filter` on the batch).
  `GET /api/sample/batches/{id}/refresh` previews what a refresh adds: the
  samples that arrived since, with their time span, the ones kept out because
  their copies were deleted, and the copies whose chemistry was corrected
  since. `POST` on the same path appends them; it never removes or changes a
  copy. `PUT /api/sample/batches/{id}/recipe` edits the filter.
