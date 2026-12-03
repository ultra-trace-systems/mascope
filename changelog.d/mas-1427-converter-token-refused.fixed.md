- **The file converter says when the backend refuses its service token.** A
  backend that is up but refuses the converter's connection, because the two
  were started with different `jwt_secret_key` values, was logged as a
  backend not ready yet. The converter now warns at the first refusal, also
  on a reconnect after a drop, and says to restart it so both read the same
  secret.
