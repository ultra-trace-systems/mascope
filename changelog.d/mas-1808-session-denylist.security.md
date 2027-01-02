- **Signing out ends the session on the server.** A copy of the session cookie
  taken before the sign-out stops working at once. It used to work for the rest
  of its seven days. Other sessions of the account carry on. The server keeps
  its record of signed-out sessions in Redis and refuses web sessions, with a
  503, while it cannot read it; access tokens (the agents, the SDK) keep
  working.
- **A password change or a sign-out everywhere ends every earlier session.** One
  opened up to a minute before used to survive, so someone who knew the old
  password could keep a session through the change. Now only one opened within
  the last second may. Someone who signs in and sets a new password straight
  away is asked to sign in once more, with the new password.
