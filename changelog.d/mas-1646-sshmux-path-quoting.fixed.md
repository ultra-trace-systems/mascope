- **`mascope env sync` keeps one ssh session when the temp directory has a
  space in its path.** The control socket's path is now quoted for ssh, so
  the shared connection opens and the password is asked once, not on every
  call. On Windows, the dedicated Cygwin sync key is found again when the
  Cygwin home has a space in its path.
