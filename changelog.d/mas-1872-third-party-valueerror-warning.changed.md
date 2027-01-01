- **A `ValueError` raised inside a third-party library is reported to error
  monitoring.** It is still answered 400 with the same body, but is now logged
  as a warning that names the exception type and the library, where it was
  logged at INFO like a bad request. New warning groups may appear in error
  monitoring (#4245).
