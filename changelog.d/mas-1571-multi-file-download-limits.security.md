- **Raw-file downloads are rate-limited and held to the temp disk's free-space
  floor.**
  `POST /api/file/download` and `POST /api/file/download/batch` now count
  each request against `[backend] raw_download_limit` per account per ten
  minutes (60 by default, 0 for no limit), in a count the two share, apart
  from the raw route's own; past it they answer 429 with `Retry-After`. A zip
  of several raw files is not written when the files, summed, would leave
  less than `[backend] tus_min_free_disk_gb` free in the temp store, which
  also holds the uploads in flight: the download ends in an error saying how
  much is free, needed and kept. The floor is checked per zip and reserves
  nothing, so several large zips started at once can still pass it together.
  The file lookup binds any number of ids as one parameter, so a very large
  request no longer fails in the database driver, and the notification names
  at most ten files found and ten missing, with their counts, in place of
  every file's whole record (#3934).
