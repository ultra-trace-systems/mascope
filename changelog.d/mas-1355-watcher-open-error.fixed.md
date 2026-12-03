- **The File Agent names a watched folder Windows cannot open.** Since the
  agent moved to watchdog 7, a watched folder the agent's account may not
  read, or one on a network share that is offline or slow to answer, stopped
  the agent at its start with a bare `queue.Empty` that named nothing. It now
  stops with "The watched folder could not be opened", the folder's path,
  and what to check: the account's permission to read it, and the share.
  This message, and the one for a watched folder that is not there, now
  reach the agent log, and the agent's window stays open on them.
