- **A sample file's name must start with its own instrument.** Creating or
  editing a sample-file record now refuses, with a 422, a name that is not a
  single name beginning with `<instrument>_`. Such a name could point the
  record at another instrument's folder, so an editor of one instrument could
  read, process or delete another's data. A record that already breaks the
  rule can still be edited in its other fields. The filestore path helper
  refuses such a name for every caller, and bulk delete by file name refuses a
  name that carries a path.
