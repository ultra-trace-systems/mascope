- **The assignment ledgers keep their rows while a batch pass reloads them.**
  A batch pass sends several reload events, often faster than the sample's
  or the batch's ledger can be read. Each read was dropped as soon as a newer
  one started, so the ledger showed only its spinner until the events stopped,
  and an edit or an undo made meanwhile was not drawn. A read now lands as
  soon as it ends, when it is of the sample and run shown and nothing newer
  has landed, and the rows on screen stay drawn while they are read again.
  The inspector card moves onto the new rows with them.
