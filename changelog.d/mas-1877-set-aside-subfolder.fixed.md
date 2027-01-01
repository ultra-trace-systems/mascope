- **The File Agent keeps refused files of the same name apart.** With
  subfolders on, a file it gives up on is now copied to the same subfolder of
  `failed_uploads` as it has in the watched folder, and its acquisition record
  with it. Every copy used to go straight into `failed_uploads`, so a second
  `run.raw` from another subfolder overwrote the first (#4250).
