- **Only an editor can upload raw files, and is checked before the file is
  sent.** Uploading to an instrument takes the editor role in its workspace,
  and adding a new instrument by uploading its first file now takes the
  editor role on the account itself. A resumable upload is refused when it is
  created if the account lacks the role, the file name places no instrument,
  or the file is of another kind than the instrument's. In **Raw files**, an
  account that cannot upload is told why, and the upload dialog names the
  role an instrument asks for.
