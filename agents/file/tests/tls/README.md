# Throwaway certificates for the File Agent's TLS tests

Made for `tests/test_tls.py` and trusted by nothing else. They expire in
November and December 2126.

| File | What it is |
|---|---|
| `ca.pem` | A test CA |
| `localhost.pem`, `localhost.key` | A server certificate for `localhost`, signed by `ca.pem`, and its key |
| `other-ca.pem` | A second CA, which signed nothing |
| `crl.pem` | A revocation list of `ca.pem`: PEM, and no certificate in it |

The keys of both CAs were not kept, so nothing more can be signed with them.
