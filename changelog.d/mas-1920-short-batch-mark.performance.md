- **The batch peaks take less room in the database.** A batch step that assigns
  a peak its sample had left unassigned no longer stores that the peak was
  unassigned before, which was about two fifths of the row it keeps of the peak
  in each sample. Rows already stored read as before.
