- **The collections of a batch are listed only to those who may read the
  batch.** `GET /api/target/collections` with a `sample_batch_id`, which the
  SDK's `collections.list(batch_id)` calls, now needs at least guest in the
  batch's workspace and answers 403 without it. Before, anyone signed in who
  had a batch's id could see which global collections it used.
