- **The uid 1000 ownership warning names a fix that works on a path uid 1000
  already owns.** `mascope init`, `mascope prod up` and `mascope prod doctor`
  warn when the published images cannot read a secret or write to the
  filestore, the logs or the pre-migration dumps, and always named a
  `chown 1000`. For a path uid 1000 owns already, closed by its own
  permission bits, that changed nothing and the warning came back on every
  run. Such a path is now named as closed by its own bits, and the fix gives
  them back: `chmod u+r` on a secret, `chmod u+rwx` on a directory. A path
  another uid owns keeps its `chown`, and one warning names both kinds
  (`docs/maintaining.md`, "Health at a glance").
