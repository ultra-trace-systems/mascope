- **`mascope env sync` copies to and from a path with a space.** The
  filestore's rsync split such a path on the local side, and on rsync before
  3.2.4 the remote shell split it again. The database dump went by scp,
  which split it on an OpenSSH client older than 9.0. Both now go by rsync
  with `--protect-args`, so a sync to or from a remote host needs rsync on
  both machines, also with `--skip-filestore`.
