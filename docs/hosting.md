# Hosting & deployment

How to run Mascope, from a one-machine trial to a shared production deployment.

## Managed hosting by Ultra Trace

The simplest option is to let Ultra Trace host Mascope for you - no servers, updates,
backups, or TLS to manage. Contact [hello@ultratrace.eu](mailto:hello@ultratrace.eu) for a
quote.

## Self-hosting

Mascope ships as Docker images on GHCR, orchestrated with Docker Compose.

### Local trial (one machine)

Run the one-command demo stack on `localhost` - no TLS, no build, just pull and
run; it comes up preloaded with the demo dataset. See
[Getting started](user/getting-started/index.md). The web UI is served at
`http://localhost:8080`; loopback is a browser secure context, so everything
(including clipboard) works over plain HTTP.

The demo's port is published on `127.0.0.1`, so no other machine reaches it.
`MASCOPE_HTTP_PORT` moves the port, and `MASCOPE_HTTP_BIND` sets the address it
listens on:

```sh
MASCOPE_HTTP_BIND=0.0.0.0 docker compose -f docker-compose.demo.yaml up   # every interface
```

Know what that exposes before you set it. The demo's login is published, and so
are the secrets its sessions are signed with, so anyone who reaches the port can
sign in or make themselves its owner. A port Docker publishes also bypasses
`ufw`. Use it only on a network you trust, and use the production setup below
for anything with your own data.

### Production (shared / LAN, over HTTPS)

For a deployment reached over the network by multiple users, serve over
**HTTPS** - browsers only treat `localhost` as a secure context over plain HTTP,
so over a LAN address features like clipboard access require HTTPS.

Mascope is deployed from a clone of the repo: the `mascope` CLI drives Docker
Compose, and the **checked-out git tag selects which release runs** (it sets
`MASCOPE_VERSION`, which picks the image tag to pull and the version the UI
reports). The same holds when the boot service starts the stack - it runs from
the checkout - so a reboot brings back the release the checkout is on. Verify
with `mascope prod doctor`, which flags any mismatch between the running images
and the checkout.

#### Set up (run the latest release)

1. **Install prerequisites** on the host: Docker + Docker Compose, `git`, and
   [uv](https://docs.astral.sh/uv/).
2. **Get Mascope and pin the release.** Pick the latest version from
   [Releases](https://github.com/ultra-trace-systems/mascope/releases):

   ```sh
   git clone https://github.com/ultra-trace-systems/mascope.git
   cd mascope
   git fetch --tags
   git checkout v1.0.0           # the release you want to run
   ./tooling/ubuntu.sh install   # installs the `mascope` CLI (Ubuntu)
   ```

3. **Create the secrets** in `.runtime/secrets/`:

   ```sh
   mkdir -p .runtime/secrets
   head -c 32 /dev/urandom | xxd -p -c 32 > .runtime/secrets/postgres_password.txt
   head -c 32 /dev/urandom | xxd -p -c 32 > .runtime/secrets/jwt_secret_key.txt
   head -c 32 /dev/urandom | xxd -p -c 32 > .runtime/secrets/server_owner_secret_key.txt
   head -c 32 /dev/urandom | xxd -p -c 32 > .runtime/secrets/mfa_encryption_key.txt
   chmod 600 .runtime/secrets/*.txt
   ```

   Compose mounts each secret file into the containers as it is on the host,
   mode included, so keep them readable by their owner alone: at the usual
   umask they come out 0644, and every user on the server and every uid in the
   backend container could read the database password. The backend reads them
   as the uid its image runs as, so create them as the user with that uid:
   1000 for the published image (the first user on Ubuntu), or the
   `MASCOPE_UID` the image was built with. `mascope init` and `mascope prod up`
   write the secrets they generate 0600 already, and warn when the published
   image's uid could not read them; `mascope prod doctor` flags them
   `UNREADABLE`.

   The same uid writes to three directories `mascope init` makes as whoever
   runs it: the env's `filestore` (followed to where it really is, a data
   volume or a path of its own) and `logs`, and
   `.runtime/database/backups/prod`, where `db_init` writes its pre-migration
   dump. `mascope init`, `mascope prod up` and the doctor check those as well
   and flag one the image cannot write to `UNWRITABLE`. Their warning names one
   command for exactly the paths found, each quoted for the shell, with `-R`
   for the filestore alone because the uploads already in it carry the old
   owner too:

   ```sh
   sudo chown 1000 /srv/mascope/.runtime/secrets/postgres_password.txt /srv/mascope/.runtime/env/default/logs && sudo chown -R 1000 '/srv/data store/filestore'
   ```

   A path uid 1000 owns already, closed by its own permission bits (a
   directory at mode `555`, a secret at `0200`), gets those bits back
   instead: `sudo chmod u+r` on a secret, `sudo chmod u+rwx` on a directory,
   the filestore's directory alone included. A `chown` would leave it as it
   is. One warning can name both kinds, joined with `&&`.

   Never `chown -R` the whole `.runtime`: the Postgres data directory in it
   belongs to the postgres image's own user. Running mascope as the user with
   uid 1000 avoids all of it.

   `mascope prod up` generates a missing *newly introduced* secret on its own
   (today that is `mfa_encryption_key.txt`) - the CLI does that, so an existing
   deployment picks the secret up on its next start only once the CLI has been
   reinstalled from the new release (see "Update to a new release" below). The
   three long-standing secrets are never generated
   automatically: on an existing deployment a missing one is a problem to
   investigate, and a fresh random value would break against the existing
   database or end every session.

   `jwt_secret_key` is shared by the backend and the file-converter service (the
   converter derives its service-authentication token from it), so if you ever
   rotate it, restart both containers - a converter running with the old secret
   is refused until restarted.

   `mfa_encryption_key.txt` encrypts stored two-factor seeds. Back it up with
   the others and **do not rotate it casually**: replacing it makes every
   enrolled account's seed undecryptable, and each of those users has to sign in
   with a recovery code and enroll again. Unlike `jwt_secret_key.txt`, which can
   be rotated freely at the cost of ending open sessions.

4. **Set up TLS** - pick the option that fits your audience:
   - **Self-signed** (`mascope cert gen` writes `mascope.app.pem`/`.key` into
     `.runtime/secrets/`): works immediately; each user clicks through a one-time
     browser warning. The generated certificate carries a fixed placeholder
     name (`mascope.app`), so the warning appears whatever address the server
     is reached at. The File Agent verifies the certificate too, so each
     agent's setup has to be told not to (`verify_tls = false` in its
     configuration). That is for a test server only: the agent then sends its
     access token and every raw file to whoever answers at the server's
     address, so anyone on the network path can take the token and read or
     replace the files. For a warning-free deployment use one of the options
     below - whichever certificate you install, its file names in
     `.runtime/secrets/` stay `mascope.app.pem`/`.key`.
   - **Internal CA** (e.g. [mkcert](https://github.com/FiloSottile/mkcert) or an
     org CA): warning-free on the LAN; install the CA on client machines once,
     then issue a certificate for the server's hostname. Installing the CA
     reaches the browsers on a machine but not the File Agent, which does not
     read the Windows certificate store. On each instrument PC, also save the
     root CA's certificate as a PEM file and name that file in the agent's setup
     (`ca_bundle` in [its configuration](user/instruments/index.md#changing-the-configuration)).
     Where an issuing (intermediate) CA signs the server's certificate, the
     file still has to hold the root: with the issuing CA alone, verification
     fails. The issuing CA's certificate belongs on the server, after the
     server's own in the certificate file.
     Leave `verify_tls` on. An agent older than the `ca_bundle` setting, or
     one inside an instrument control program that does not offer it, needs
     the environment variable `REQUESTS_CA_BUNDLE` set to the file's path
     instead.
   - **Real certificate** via a domain + Let's Encrypt **DNS-01** (a reverse
     proxy such as Caddy or Traefik automates issuance/renewal): trusted, no
     warnings, no client setup. DNS-01 does not require exposing the server to
     the internet.

   **If you put another proxy in front of Mascope** - the Caddy/Traefik option
   above, or any load balancer - it changes how the built-in abuse limits
   behave. Mascope's nginx applies per-client request and connection limits to
   `/api/`, uploads included, and a stricter budget to `/api/auth/`. It
   identifies a client by the address the connection comes from, which behind
   your proxy is *the proxy*, so those limits become one shared budget for
   everyone instead of a per-client one. Nothing breaks at normal load, but a
   busy deployment can throttle itself.

   Mascope cannot resolve this for you by trusting `X-Forwarded-For`: it does
   not know which proxy to believe, and trusting that header from anyone would
   let a client reaching the server directly pick its own budget. Either:

   - **preserve the source address** - PROXY protocol, or an L4/passthrough
     mode, so nginx sees the real client (Mascope already does this for
     Cloudflare, whose address ranges it trusts by name); or
   - **size the limits for your user base** - raise `limit_req`/`limit_conn` in
     `server/frontend/nginx.conf` if a shared budget is acceptable.

   This applies to any front proxy, whether Mascope terminates TLS itself or
   runs with `MASCOPE_TLS=off` behind yours.

   Docker itself becomes such a proxy when it runs with `iptables: false` (so
   that the host firewall, not Docker's NAT rules, governs the published port):
   its userland proxy then relays every connection, and nginx sees each one
   arrive from the Docker bridge gateway. Behind Cloudflare that is handled for
   you - the HTTPS config trusts `CF-Connecting-IP` from the gateway as well as
   from Cloudflare's ranges, so each visitor keeps a budget of their own. It
   also means that a client reaching the published port *without* passing
   through Cloudflare can name its own address in that header, so let the
   firewall admit only Cloudflare to the port if the per-client limits matter
   to you.

   **With no Cloudflare in front, turn that trust off.** The trust is on by
   default, and it applies to every HTTPS deployment, not only those behind
   Cloudflare. Without Cloudflare there is no address for it to restore, and
   every client the gateway relays could send the header to pick a fresh
   budget for itself. On a host running Docker with `iptables: false` that is
   every client; under Docker's default rules, it is the host's own
   connections and IPv6 clients of the stack's IPv4-only network. To turn it
   off:

   ```sh
   # Persist it: the boot service and the auto-update service read this file.
   echo MASCOPE_TRUST_DOCKER_GATEWAY=off | sudo tee -a /etc/environment
   # Apply it: `up` recreates the frontend with the new value; `restart` does not.
   export MASCOPE_TRUST_DOCKER_GATEWAY=off
   mascope prod up --detach
   # Check it took.
   docker logs mascope_prod_frontend 2>&1 | grep MASCOPE_TRUST_DOCKER_GATEWAY
   ```

   The last command should print `MASCOPE_TRUST_DOCKER_GATEWAY=off -> trusting
   CF-Connecting-IP from Cloudflare's ranges only`. A value set only in your
   shell does not last: the next boot or unattended update recreates the
   frontend with the trust back on, and nothing reports it. Re-running
   `tooling/ubuntu.sh` as `reinstall` (what it does with no argument) or
   `uninstall` deletes every `MASCOPE` line from `/etc/environment` and writes
   back only `MASCOPE_PATH`, so add this line again afterwards.

   A front proxy must also keep the browser-visible origin intact: pass the
   browser's `Host` header through unchanged (nginx: `proxy_set_header Host
   $host;`, Apache: `ProxyPreserveHost On`) - or forward it in
   `X-Forwarded-Host` - and, when it terminates TLS, send
   `X-Forwarded-Proto: https`. Mascope refuses state-changing browser
   requests whose `Origin` does not match the origin it reconstructs from
   these headers (its CSRF defence), and the Socket.IO handshake applies the
   same check - behind a proxy that rewrites `Host` and forwards neither
   header, every write and every realtime connection is refused. Caddy and
   Traefik do both out of the box.

   A front proxy must also let one large request header through on the
   upload path. A File Agent sends a file's acquisition record in the headers
   of the request that creates its upload (`/api/sample/files/upload/tus`):
   up to 22 KB in one header line, where nginx and Apache allow 8 KB by
   default (nginx: `large_client_header_buffers 4 32k;`, Apache:
   `LimitRequestFieldSize 32768`). A proxy that refuses the request costs no
   file: the agent sends it again without the record, and says so in its
   log.

5. **Pull the release images and start:**

   ```sh
   mascope prod docker pull   # pulls the v1.0.0 images from GHCR
   mascope prod up
   ```

   `db_init` creates the database and applies migrations before the app starts.
   Open `https://<host>` and register the first owner account (with `server_owner_secret_key`).
   The first owner chooses their own password and is not asked to change it. Every
   account they create afterwards is issued a temporary password that its holder
   must replace at first sign-in.

   The deployment serves the user documentation from the same host at
   `https://<host>/docs/` - it is bundled into the frontend image, so no extra
   setup is needed. The API's OpenAPI document comes with it, at
   `https://<host>/docs/openapi.json`, for API clients and client generators;
   the backend itself does not serve its schema in production.

#### Update to a new release

```sh
cd mascope
git fetch --tags
git checkout v1.1.0          # the new release tag

# Reinstall the CLI before touching the stack: the checkout above brought in
# the release's docker-compose.yaml, and a secret a release adds there is
# provisioned only by the matching CLI.
CFLAGS="-std=c17" uv tool install --force --reinstall --python 3.12 .   --with-executables-from mascope-cli

mascope prod docker pull     # pulls the v1.1.0 images
mascope prod up              # recreates the containers
```

On start, `db_init` takes a pre-migration backup and applies any pending
migrations. To roll back, check out the previous tag and repeat
`mascope prod docker pull && mascope prod up` (restore the pre-migration backup
if a migration had run).

`mascope prod update` does the pull-and-recreate in one step. Only this command
checks that the images are [the release's
own](maintaining.md#an-image-that-is-not-the-releases): `mascope prod docker
pull` and `mascope prod up` compare nothing. `mascope prod update --check` tells
you up front whether a release carries a database migration (downtime) or not.
Servers can also update themselves on a schedule - see the
[maintainer runbook](maintaining.md).

#### Persistence & backups

State lives under `.runtime/` (PostgreSQL data + the filestore) - back it up.
`mascope prod db backup` takes a manual dump; the nightly two-layer backup and
restoring are under [Backups](maintaining.md#backups) in the maintainer runbook.

### Isolated and restricted sites

Some sites will not give the server a default route to the internet. Ask
first whether "no internet" means "no unrestricted internet": an IT department
that refuses a default route will often accept an outbound firewall rule to a
fixed list of names, and with that list the whole update path above works
unchanged, and so does everything else in the
[maintainer runbook](maintaining.md). Nothing in Mascope restricts egress
itself - the fleet firewall role allows all outgoing traffic - so an
allow-listed site is an ordinary server whose own firewall does the
restricting.

**The egress allow-list.** Everything a self-hosted server reaches out to once
it is installed:

| Name | What for |
|---|---|
| `api.github.com`, `github.com`, `release-assets.githubusercontent.com` | Release discovery and the release manifest (`mascope prod update --check`, the [unattended updater](maintaining.md#unattended-updates-the-timer), and `mascope prod update` to a release by hand, which reads the manifest for the [digests of its images](maintaining.md#an-image-that-is-not-the-releases)), and the tag fetch that aligns the checkout with the release. Without these names `mascope prod update` by hand warns and goes on with its images unchecked. The third name is where `github.com` redirects the download of a release's assets, the manifest among them. Without it a wheel install's unattended update exits with an error every night and never updates, while a checkout install still updates. Release downloads went to `objects.githubusercontent.com` until 2025, so the name can change: check the `domains` in [GitHub's own list](https://api.github.com/meta) when writing the rule |
| `ghcr.io`, `pkg-containers.githubusercontent.com` | The release images (`mascope prod docker pull`) |
| `registry-1.docker.io`, `auth.docker.io`, `production.cloudfront.docker.com` | The Postgres and Redis images (`postgres:16-alpine`, `redis:7-alpine`), from Docker Hub. `mascope prod update` pulls every image the compose file names, so without these names the update stops at the pull, before anything running is touched. The third name is where Docker Hub sent layer downloads in November 2026. It has changed before, so check [Docker's allow-list](https://docs.docker.com/desktop/setup/allow-list/) when writing the rule |
| `pypi.org`, `files.pythonhosted.org` | The CLI reinstall at each release |
| The Ubuntu archive and security mirrors, or the customer's own mirror | OS patching |
| An NTP source | Time |
| Optional: `challenges.cloudflare.com` | Only with [Turnstile](maintaining.md#turning-turnstile-on) on. The backend checks each sign-in's token there, with Cloudflare's siteverify, and refuses every password sign-in with a 503 when it cannot reach it. Users' browsers load the check from the same host, so the site's firewall must let them reach it too |
| Optional: the monitoring endpoints | A healthchecks.io-style URL for the [backup](maintaining.md#backups) and [disk-monitor](maintaining.md#the-monitor-early-warning) pings, and the [error-tracking](maintaining.md#error-reporting-to-glitchtip-opt-in) box where a tunnel to it exists |

A first install (`tooling/ubuntu.sh install`) needs more than that - the apt
mirrors, Docker's apt repository, the NodeSource script,
`packages.microsoft.com`, the snap store for uv, restic from apt - so install
with the route open, or from a mirror of those.

**Without any route**, the update path stops: release discovery fails (so
leave `mascope-update.timer` off, or its unit fails every night), the image
pull fails before anything running is touched, and the CLI reinstall fails.
Releases then have to be carried in by hand, and the server's own
diagnostics carried out; Mascope ships no tooling for that yet (the design is
[isolated_deployment_plan.md](dev/isolated_deployment_plan.md), which also
lists every outbound contact with its code path). The File Agent is
unaffected - it reaches the server over the LAN and the instrument PC's
internet state never enters into it - and so are the user docs, which the
frontend image bundles with their fonts and scripts for exactly this case.

**Host hygiene on such a server.** None of this is Mascope code, but every
item has bitten some isolated Linux box:

| Concern | Do this |
|---|---|
| Time | Point the host's time sync (`systemd-timesyncd` on Ubuntu) at the customer's NTP server, or at the instrument PC, whose Windows Time service can be configured to serve NTP. A minute of skew locks every two-factor user out: TOTP verifies with a 30 s step and one step of tolerance either way, and token expiry is time-based too. |
| TLS | Use the internal-CA option above, and name the root CA's file in `ca_bundle` on each instrument PC: the File Agent does not read the Windows certificate store. The self-signed option is for a test server only, because its agents need `verify_tls = false`. The DNS-01 option needs egress at every renewal and is out. |
| OS patching | Unattended upgrades cannot run. Either apply security updates by hand when someone is on the host (the fleet's `reboot.yml` verifies the stack after a reboot), or agree that the customer's own patching regime covers the host. Write down which, per site. |
| Backups | Keep [`backup-cron.sh`](maintaining.md#backups)'s local layer; point restic at a local path or a customer NAS over SFTP instead of an internet target. If off-site copies are required, a machine that is online - the instrument PC, say - can push the local restic repository out. |
| Monitoring | Leave `HEALTHCHECK_URL` and `MASCOPE_SENTRY_DSN` unset, so nothing fails nightly for want of a route; error events would be dropped anyway, as the SDK keeps no on-disk queue. `mascope prod doctor` on the host is the status report. |
| Disk | The [disk-check timer](maintaining.md#the-monitor-early-warning) is local and keeps working; enable it as usual. |

For the full operations reference - provisioning, updates, backups, and
troubleshooting, PostgreSQL tuning and copying an environment between hosts -
see the [maintainer runbook](maintaining.md). For the runtime internals see the
[developer guide](dev/developer_guide.md).
