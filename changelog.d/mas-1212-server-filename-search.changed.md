- **Search filenames on the Raw files tab finds files on every page.** The
  search went through only the 100 files on screen, so a file further back in
  the time window was not found. The server now searches the whole window,
  in any case, and the page count follows the matches; an empty answer names
  the window and offers a wider one. The polarity filter still narrows only
  the page on screen. The API's `GET /api/sample/files` and its `/recent`
  take the search as `filename_contains`, and the SDK's
  `sample_files.list(filename_contains=...)` passes it through (#3539).
