- **Pair an agent shows who is asking before you approve.** The dialog now
  takes the code first and shows the pending request: what the machine
  reports about itself (machine, instrument, agent version), marked as its
  own claim, and what the server saw (the address the request came from and
  when it was made). **Approve** is offered only then. A new route,
  `GET /api/auth/pairing/{user_code}`, reads a pending pairing behind the
  same editor role and recent second factor as approval; approval itself is
  unchanged.
