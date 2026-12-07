- **`mascope env sync --chown` keeps a remote path with a space whole.** The
  ownership fix run over ssh on the target split an env directory or a
  symlinked filestore whose path held a space, and could hand `chown -R` a
  piece of the path instead. Each path now reaches `chown` as one operand, and
  the owner check before it reads the env directory the same way.
