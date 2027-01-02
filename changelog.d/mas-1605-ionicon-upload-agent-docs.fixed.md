- **The File Agent no longer takes a file that is still written to for an idle
  one.** `timeout`, the seconds a file must have been left alone before it is
  uploaded, counted from when the file was last read, and a write did not
  count. A file that its acquisition software held open in a way that lets other
  programs rename it could be uploaded half-written. Both now count.
