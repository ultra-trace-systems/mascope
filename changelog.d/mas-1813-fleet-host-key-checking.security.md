- **Fleet playbooks refuse a server whose SSH host key changed.**
  `tooling/fleet/ansible.cfg` turned host-key checking off, so a changed key
  was accepted silently on sessions that carry sudo passwords. A first
  connection now records the key and a changed one is refused.
  `tooling/fleet/README.md` says how to check and clear a stale entry.
