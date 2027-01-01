- **Workspace role changes and system workspace deletion are checked.** A
  workspace admin can no longer change the role of a member who ranks above
  them, so an admin cannot demote an owner and then remove them. Only a
  global owner can delete an instrument's system workspace; its workspace
  owners and admins, and global admins, are refused with 403.
