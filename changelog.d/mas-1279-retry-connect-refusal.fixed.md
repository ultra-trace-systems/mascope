- **Auto-processing tries a file again when the database refuses a
  connection.** A refusal at connect ("too many clients already", "the
  database system is starting up") was not counted as a passing fault, so
  the file was recorded failed at once. It is now tried again, three times
  over three and a half minutes, as a busy connection pool already was. A
  route that met such a refusal answered 500 and now answers 503, "Server is
  busy, please try again"; the File Agent asks again on any 5xx either way.
