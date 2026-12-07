- **An edit no longer moves a sample to another batch.** An update of a
  sample through the API (`PATCH /api/sample/items/{id}`, the SDK's
  `samples.update`) that names another batch is refused with 422, and the
  message names the move route, `POST /api/sample/items/move`. Such an edit
  changed only the sample's batch: the batch it left kept counting it. A
  rebuild of a batch's ledger (**Re-assign from scratch**) now takes out the
  members of samples an earlier edit put into another batch, and counts those
  batch peaks again.
