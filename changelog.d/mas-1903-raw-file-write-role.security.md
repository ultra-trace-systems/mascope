- **Changing or deleting a raw file takes a role in its instrument's
  workspace.** Deleting a file, processing it, detecting its peaks again and
  editing its record also accepted the role in any workspace holding a sample
  of the file, so a member of one workspace could change or remove a file
  that samples in other workspaces read. A file you reach only through a
  sample is now read-only: you can read it, download it and make samples from
  it. In the web app **Delete**, **Re-process** and **Detect peaks** are
  greyed out for such a file, and say which workspace's admin role they need.
