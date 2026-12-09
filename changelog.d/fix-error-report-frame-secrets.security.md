- **Error reports no longer send a secret or a client address that a
  variable holds inside it.** An exception reported to GlitchTip carries the
  variables of Mascope's own stack frames, and they were filtered by each
  variable's name alone. A dict, a JSON string or an object under a plain
  name went out whole: an unexpected error in the Turnstile check sent the
  site's Turnstile secret key, the visitor's token and their address, and
  one while starting or handing out an agent pairing sent the client's
  address, the agent's device code or the issued access token. The frames
  of the sign-in, second-factor, token, pairing and Turnstile code are now
  sent without variables. In every other Mascope frame a value under a key
  that reads as a credential, a client address or a request is filtered at
  any depth, in a dict, a list, a JSON string or an object's repr, and so
  are the password in a URL and every IP address. What was typed as the
  username at sign-in, occasionally a password, is filtered too, and the
  file converter's TRACE log of its file contexts no longer prints users'
  access tokens.
