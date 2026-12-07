- **`mascope env` reaches a remote whose path holds a space.** The remote
  commands of `env create`, `env sync` and the env check now quote each path
  they send over ssh. A remote `MASCOPE_PATH`, or a filestore linked onto a
  volume, with a space in it no longer reads as a missing env, makes stray
  directories, or lists the wrong filestore.
