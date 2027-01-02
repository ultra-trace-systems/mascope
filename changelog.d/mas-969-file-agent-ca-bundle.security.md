- **The File Agent can verify a server whose certificate comes from your own
  CA.** The new setting `ca_bundle` in its `config.toml`, which the guided
  setup asks for, names a PEM file with your root CA's certificate. When it is
  set, the agent trusts the certificates in that file and no others, for
  pairing, token renewal and every upload. Until now the agent did not see a CA
  installed in Windows, and the only way out the documentation gave was
  `verify_tls = false`, which sends the agent's access token and the raw files
  to whoever answers at the server's address. **If you turned verification off
  for such a server, set `ca_bundle` and turn it back on.** The agent refuses
  to start when the file is missing or holds no certificate, and its log now
  warns at every start with `verify_tls = false`. A program that runs the
  agent as a library passes the file to `identity(ca_bundle=...)`.
