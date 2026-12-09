- **The API counts each raw file's samples and lists them with their place.**
  Every row of `GET /api/sample/files` and `GET /api/sample/files/recent`
  carries `sample_item_count`: how many samples were made from the file in
  workspaces the caller can open. That is the workspaces they are a member
  of, or every workspace for a superuser. A global admin still sees every
  file, but is counted only their own workspaces' samples.
  `GET /api/sample/files/{sample_file_id}/items` returns those samples, one
  row each with its batch, dataset and workspace, the caller's own work
  before the acquisition workspaces. This is the backend of the coming
  Samples column in Raw files.
