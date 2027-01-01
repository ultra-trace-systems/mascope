- **The upload disk floor counts uploads in progress.** A resumable upload is
  now refused at creation when its size, together with what the uploads
  already in progress have yet to send, would leave less than
  `[backend] tus_min_free_disk_gb` free. Before, each upload was compared with
  the free space alone, so several created together could be promised the same
  space and fill the disk. An upload stops counting when it completes, is
  cancelled, or is swept after 24 hours without progress. Creating an upload
  with a request body is refused with a 400: those bytes were stored without
  being checked against the declared size. The SDK, the File Agent and the web
  app never send one.
