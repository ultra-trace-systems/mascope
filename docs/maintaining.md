# Maintaining a Mascope deployment

The operator runbook for a self-hosted production server: how it is provisioned,
how it starts, how it updates, how it is backed up, and where to look when
something is off. For internals see
[developer_guide.md](dev/developer_guide.md); for the customer-facing hosting
overview see [hosting.md](hosting.md).

Everything below assumes an Ubuntu host provisioned with
[`tooling/ubuntu.sh`](../tooling/ubuntu.sh).

## At a glance

| Task | Command |
|---|---|
| Find the deployment path | `mascope path` |
| Start / stop the stack | `mascope prod up --detach` / `mascope prod down` |
| Container status / logs | `mascope prod ps` / `mascope prod logs --follow` |
| **Status at a glance** | `mascope prod doctor` (add `--json` to script it) |
| Close secret files others can read | the command `mascope prod doctor` prints under **Secrets** ([Secret file modes](#secret-file-modes)) |
| Which settings this server overrides, and in which file | `mascope prod config` (`--all` for every setting) |
| **Check for an update (applies nothing)** | `mascope prod update --check` |
| Update now | `mascope prod update` |
| Approve / defer a pending migration update, or retry / quiet a held release | `mascope prod update --confirm` / `--snooze 7` |
| Enable unattended updates | edit `/etc/mascope/update.env`, then `sudo systemctl enable --now mascope-update.timer` |
| Update history | `cat "$(mascope path)/.runtime/update/status.log"` |
| Back up now | `mascope prod db backup create` |
| Copy an environment from another host | `mascope env sync user@host:<env> prod <env> prod` |
| **Require a new password from every user** | Manage users in the app, or `mascope prod db script run require_password_change` |
| **Clear a lost second factor (2FA)** | Manage users in the app, or `mascope prod mfa reset <email>` |
| What a raw file measured (its scan streams) | `mascope file scans <file.raw>` |
| Package a dataset for a repository such as Zenodo | `mascope export package <dataset id>` |
| What the method bindings would route, and where a file name disagrees | `mascope prod db script run report_method_binding_disagreements` |
| Write the MS2 stores of files converted before them, and list their groups (count first) | `mascope prod db script run backfill_ms2_store`, then again with `MS2_STORE_MODE=run` |
| Rebuild the peak stores that disagree with the scans their files read, or keep no peak ids, keeping every sample (dry run first) | `DRY_RUN=1 mascope prod db script run rebuild_stale_peak_stores`, then without `DRY_RUN` |
| Fill the scan counts of the Orbitrap peak stores detected before them, which sets their batches to rematch (dry run first) | `FILL_SCAN_COUNTS=1 DRY_RUN=1 mascope prod db script run rebuild_stale_peak_stores`, then without `DRY_RUN` |
| Convert raw Orbitrap files again after a release that fixes how they are read, keeping every sample (dry run first; `BLANK_CENTROID=1` in place of the ids for the blanks whose MS1 scans store centroids) | `SAMPLE_FILE_IDS=<id>,<id> DRY_RUN=1 mascope prod db script run reconvert_raw_files`, then without `DRY_RUN` |
| Flag the Orbitrap peaks under a local floor weak in stores written before the floor (dry run first) | `DRY_RUN=1 mascope prod db script run reflag_orbitrap_weak_peaks`, then without `DRY_RUN` |
| Flag the TOF peaks that are only a fit to the baseline weak in stores written before that rule (dry run first; before re-calibrating TOF files) | `DRY_RUN=1 mascope prod db script run reflag_tof_weak_peaks`, then without `DRY_RUN` |
| Rebuild the stored TOF isotope lines of target ions made before the current grouping, which sets the TOF batches they reach to rematch (dry run first; `REBUILD_TOF_SCOPE=calibration` or `REBUILD_TOF_COLLECTIONS=<id>,<id>` to narrow it) | `DRY_RUN=1 mascope prod db script run rebuild_tof_target_isotopes`, then without `DRY_RUN` |
| Give stored matches the intensity of isotope lines that missed their ratio (once, after the upgrade; dry run first) | `DRY_RUN=1 mascope prod db script run reaggregate_ratio_gated_intensity`, then without `DRY_RUN` |
| Audit a TOF instrument's m/z calibration | `TOF_AUDIT_INSTRUMENT=<name> mascope prod db script run audit_tof_calibration` |
| Report the sample interval the stored TOF files record: per instrument, named by a letter, the files at each value, with none and with null (writes nothing) | `mascope prod db script run report_tof_sample_intervals` |
| Which mass curve each TOF instrument's files are calibrated on (`TOF_CURVE_INSTRUMENT` and `TOF_CURVE_P3` to fix or clear one: [the exponent](#fixing-the-exponent-of-a-tof-instruments-mass-curve)) | `mascope prod db script run set_tof_mass_curve --skip-backup` |
| Fill the model of instruments registered before it was read (once, after the upgrade) | `DRY_RUN=1 mascope prod db script run backfill_instrument_model`, then without `DRY_RUN` |
| Recompute every sample's TIC as the mean per scan (after the upgrade that brings it, and again after the one that reads a stitched sample's TIC off its spectrum) | `DRY_RUN=1 mascope prod db script run fix_sample_item_tic`, then without `DRY_RUN` |
| Give the copies made before origin keys one, where their window was not edited (count first) | `DRY_RUN=1 mascope prod db script run backfill_origin_keys`, then without `DRY_RUN` |
| Widen the samples made before v1.8.0 whose window ends before their file's MS2 scans, so their MS2 data shows (dry run first) | `DRY_RUN=1 mascope prod db script run fix_acquisition_window`, then without `DRY_RUN` |
| Compute the axis fingerprint of the Orbitrap files that have none (dry run first; again until nothing is left) | `DRY_RUN=1 mascope prod db script run backfill_axis_fingerprint`, then without `DRY_RUN` |
| **Disk monitor status / run now** | `systemctl list-timers mascope-disk-check.timer` / `sudo systemctl start mascope-disk-check.service` |
| Disk monitor history | `journalctl -u mascope-disk-check.service` (fill rate and projection on each line) |
| Assignment-run retention status / run now | `systemctl list-timers mascope-assignment-prune.timer` / `sudo systemctl start mascope-assignment-prune.service` |
| Assignment-run retention history | `journalctl -u mascope-assignment-prune.service` |

The `mascope` commands write their log lines to stderr and their output to
stdout. So `> plan.txt` saves only a `--dry-run` plan, and `| jq` gets only
the `--json` report. Add `2>&1` to keep the log lines too. The same holds
for the commands that hand off to another program, such as `mascope prod
docker exec`: the program's output goes to stdout and its log to stderr.

## Health at a glance

`mascope prod doctor` gathers the signals you would otherwise check across
several commands into one read-only, network-free report - safe to run anytime
or to poll:

```
$ mascope prod doctor
[OK]
Stack    backend healthy · frontend healthy · postgres healthy · redis healthy · file_converter running
Version  vX.Y.Z
Disk     state, docker 142 GiB / 61% free · +0.4 GiB/day (7d), +0.3 GiB/day (30d) · full in ~355 days
         filestore 610 GiB / 31% free · +2.1 GiB/day (7d), +1.8 GiB/day (30d) · full in ~290 days
Updates  no pending migration recorded
Backups  5 local dump(s) · newest 8h ago
Images   11 images · 6.2GB (2.1GB reclaimable)
Units    scripts in place
Secrets  readable by uid 1000, its directories writable · owner-only
```

It exits `0` when the stack is healthy, the running images match the release
this deployment would deploy, every filesystem is above the free-space
floor (`MASCOPE_UPDATE_MIN_FREE_GB`), no installed unit has lost the
script it runs, and no secret file is open to group or others; `1`
otherwise - so it doubles as a
monitoring probe. It exits `3`, under a `[WARNING]` header, when all of that
holds but a filesystem is filling fast enough to reach the floor within
`MASCOPE_DOCTOR_MIN_DAYS_TO_FLOOR` days (default 7, `0` disables): the Kuma
push keeps its monitor up and reports the warning on a second, optional one
(`FILLING_TOKEN`), while the fleet playbooks let a rollout carry on
past it. `--json` emits the same data for scripting.

**Stack** reads each container's own healthcheck. The backend is `healthy`
only while it reaches both Postgres and Redis: its healthcheck asks the
backend's readiness route, `GET /ready` on port 8090 inside the container,
every 10 s, and that route answers 200 only while a query to the database
and a `PING` to Redis both answer within 2 s. A backend that still runs but
has lost either one fails the probe. After five failures in a row, about
50 s, it is `unhealthy` and the doctor exits `1`. It turns `healthy` again by
itself once both answer. Nothing is restarted either way: Docker does not
act on a container's health, so the file converter and the frontend keep
running throughout. The backend's log names what it could not reach. Each
backend worker logs it once each time that changes: `Backend not ready -
database: ...` or `redis: ...`, then `Backend ready again`
(`mascope prod logs backend`). The route answers `ready` or `not ready` and
nothing else. nginx does not pass it on, so `https://<server>/ready` gets
nginx's own 404 page, never the backend's answer.

The frontend is `healthy` while its nginx accepts connections, checked every
10 s on port 80 inside the container. A frontend that refuses its settings or
its certificate never opens that port: it restarts in a loop, and
`mascope prod logs frontend` says why.

**Disk** has one row per filesystem, naming every monitored path on it - the
state (`.runtime`), the filestore (which may be a volume of its own) and
docker's image store - with its fill rate over the last 7 and 30 days and, at
the faster of the two, when it would be full; a filesystem projected below
the floor within the horizon is flagged `FILLING`. The doctor keeps no history
of its own: it reads the samples the [disk monitor](#the-monitor-early-warning)
records every 15 minutes, so the rates appear once that timer has a day of
history, and the label in brackets is how much history a rate rests on when
that is less than its window.

**Units** reads the script that the disk check and the update unit run, from
their `ExecStart` in `/etc/systemd/system`. A unit whose script is gone is
`MISSING`: it fails at its next start, so the doctor exits `1`. A unit that
still runs a script inside a Python environment is `STALE`. `units install`
never writes such a unit: it is a guard against a hand-written or pre-release
one that runs the copy bundled in the CLI's venv, which a reinstall of the CLI
or another Python minor moves. It still runs, so it is flagged without
changing the exit code. Re-running `mascope prod units install`
mends either: it copies the scripts to `/usr/local/lib/mascope` (see
[the systemd units](#the-systemd-units-without-the-script)). A host without
the units reads `not installed`.

Units also compares every installed unit, and every script copied to
`/usr/local/lib/mascope`, with what `units install` of the release now
deployed would write. An update moves the deployment to a newer release but
leaves those files as the release that installed them wrote them, so a newer
update script or disk check never reaches the units on its own. A file that
differs, or one the release adds and the host lacks, is named and flagged
`OUTDATED`. The units still run, so the exit code does not change. Re-run
`mascope prod units install` to bring them up to date. The comparison fills
the templates with the deploy account and the `mascope` executable the
installed `mascope.service` names, so a unit installed with `--bin` is
compared as it was installed.

**Secrets** checks that the published images, which run as uid 1000, can
read the secret files in `.runtime/secrets` that `db_init` and the backend
mount. `mascope init` writes them readable by their owner alone, so a home
made by another user holds secrets the containers cannot open, and the stack
stops in `db_init` with `Permission denied`. A secret they cannot read is
named with its owner and flagged `UNREADABLE`. The row also checks that uid
1000 can write to the directories the images write to, which `mascope init`
makes as whoever runs it: the env's filestore, followed to where it really
is, its `logs`, and `.runtime/database/backups/prod`, where `db_init` writes
the pre-migration dump. One it cannot write to is named with its owner and
flagged `UNWRITABLE`. Only the filestore directory itself is read, not the
files in it, so the check stays instant on a large store. Then one `fix:`
line gives exactly the paths another uid owns to uid 1000, each quoted for
the shell, with `-R` for the filestore alone, whose files already carry the
old owner:

```
Secrets  postgres_password.txt owned by uid 1001, unreadable to uid 1000 the published images run as  UNREADABLE
         /srv/data store/filestore, /srv/mascope/.runtime/env/default/logs owned by uid 1001, not writable by uid 1000 the published images run as  UNWRITABLE
         fix: sudo chown 1000 /srv/mascope/.runtime/secrets/postgres_password.txt /srv/mascope/.runtime/env/default/logs && sudo chown -R 1000 '/srv/data store/filestore' (an image built with another MASCOPE_UID reads and writes as that uid)
```

A path uid 1000 owns already is closed by its own permission bits, and a
`chown` would change nothing. Its row says so, and the same `fix:` line
gives the bits back: `chmod u+r` on a secret, `chmod u+rwx` on a directory.
On the filestore that is its directory alone, the one the check reads.
Paths of both kinds share the one line, their commands joined with `&&`:

```
Secrets  jwt_secret_key.txt owned by uid 1000 the published images run as, whose own permission bits withhold the read  UNREADABLE
         /srv/mascope/.runtime/env/default/logs owned by uid 1000 the published images run as, whose own permission bits withhold the write  UNWRITABLE
         fix: sudo chmod u+r /srv/mascope/.runtime/secrets/jwt_secret_key.txt && sudo chmod u+rwx /srv/mascope/.runtime/env/default/logs (an image built with another MASCOPE_UID reads and writes as that uid)
```

A path another uid owns whose own owner bits are closed too, a directory at
`555` or a secret at `0200`, needs both: a `chown` leaves the bits as they
are. Its row says so, and the `fix:` line names it in the `chown` and in the
`chmod`, the `chown` first, so one run of the line is enough:

```
Secrets  postgres_password.txt owned by uid 1001, unreadable to uid 1000 the published images run as, and whose own permission bits withhold the read too  UNREADABLE
         /srv/mascope/.runtime/env/default/logs owned by uid 1001, not writable by uid 1000 the published images run as, and whose own permission bits withhold the write too  UNWRITABLE
         fix: sudo chown 1000 /srv/mascope/.runtime/secrets/postgres_password.txt /srv/mascope/.runtime/env/default/logs && sudo chmod u+r /srv/mascope/.runtime/secrets/postgres_password.txt && sudo chmod u+rwx /srv/mascope/.runtime/env/default/logs (an image built with another MASCOPE_UID reads and writes as that uid)
```

Docker creates a missing mount source owned by root, where uid 1000 cannot
write. So `mascope env create` makes the new env's `filestore` and `logs`, and
`mascope prod up` makes the env's own ones when they are missing, before the
stack starts. A filestore configured as a path of its own is never made: on a
data volume not mounted yet, it would put the store on the wrong disk. When it
is missing, its row says so, flagged `MISSING`, and the `fix:` line makes it
before giving it to uid 1000. Mount the volume first if it belongs on one:

```
Secrets  /srv/data store/filestore does not exist (mount its volume first if it has one): Docker would create it owned by root, not writable by uid 1000 the published images run as  MISSING
         fix: sudo mkdir -p '/srv/data store/filestore' && sudo chown 1000 '/srv/data store/filestore' (an image built with another MASCOPE_UID reads and writes as that uid)
```

The fix never chowns the whole `.runtime`: the Postgres data directory in it
belongs to the postgres image's own user. An image built with its own
`MASCOPE_UID` reads and writes as that uid instead, so none of these flags
changes the exit code. `mascope init` and every `mascope prod up` print the same
warning. The check runs on Linux only.

**Version** compares the tag the containers are actually running against the
one this deployment would deploy right now (the `MASCOPE_VERSION` pin, else the
release tag checked out, else on a wheel install the release its CLI was cut
with, else `latest`). A mismatch is reported as drift:

```
Version  backend latest · frontend latest  DRIFT (this deployment deploys vX.Y.Z)
```

Drift means the next `mascope prod up` - a restart, or a reboot - moves the
stack to a different release than the one it is serving. Resolve it by bringing
the two into line: `git checkout <tag>` for the release the server should run,
then reinstall the CLI from that checkout, then `mascope prod update` - in that
order, see [Rolling out a release across several
servers](#rolling-out-a-release-across-several-servers) for why the CLI has to
move before the stack does. On a wheel install the CLI is the release: after
`uv tool install mascope-cli==<calver>`, drift lasts until the next
`mascope prod up` deploys the new CLI's release (the
[CLI's README](https://github.com/ultra-trace-systems/mascope/blob/develop/tooling/cli/README.md#the-deployed-release)
has the steps).

### Secret file modes

**Secrets** also checks the opposite failure: a secret in `.runtime/secrets/`
that more than its owner can read. Compose mounts each one into the
containers with the mode it has on the host. A secret that group or
others can read can be read by every user on the server, and by every uid in
the containers it is mounted into: a job run in the backend container under
another uid could read the app's database password. A production job runner
refuses a server in that state for this reason. `mascope init` and
`mascope prod up` have created the secrets they generate 0600 since 1.15.0,
but they never change an existing file. A server set up before that, or whose
secrets were made by hand at Ubuntu's usual umask (files 0664 in a 0775
directory), stays open until you close it.

The doctor flags any file there with a group or other permission bit, except
the two that hold nothing secret (`mascope.app.pem`, `origin_pull_ca.pem`),
and a directory group or others can write to, since they could replace a
secret. It prints the command that closes them:

```
Secrets  OPEN to group/others · jwt_secret_key.txt 0664, postgres_password.txt 0664, directory 0775
         fix, as deploy: cd /home/deploy/mascope/.runtime/secrets && chmod 600 jwt_secret_key.txt postgres_password.txt && chmod go-w .
```

Run it as the user named, the files' owner. The backend reads its secrets as
the uid its image runs as: 1000 for the published image, or the `MASCOPE_UID`
it was built with. A secret closed to an owner other than that uid is one the
backend can no longer read. The doctor asks the running backend for its uid.
When a file the backend reads is owned by another uid, the fix it prints
starts with `sudo chown <uid>` and runs as root. When the backend is not
running, it cannot ask, and says so: check `ls -n` against that uid before you
run the fix. Afterwards run `mascope prod doctor` again. The backend keeps the
secrets it read at startup, so a restart (`mascope prod up --detach`) is what
shows it can still read them.

Unlike `UNREADABLE`, an open secret exits `1`, as an unhealthy stack does.
So the fleet's rollout stops at the first server that has one, after
updating it, and the Kuma push reports the server down until the files are
closed.

## The settings a deployment overrides

A deployment's settings come from three layers, applied in order:
`base.mascope.toml` and `prod.mascope.toml`, both shipped with the release,
then the env's own `.runtime/env/<env>/prod.mascope.toml`. Whatever makes one
server run differently from another is in that last file, or in a default a
release changed. `mascope prod config` shows both, read-only:

```
$ mascope prod config
Env "prod" in prod mode: settings that differ from the model defaults
Layers, applied in this order:
  base  /app/base.mascope.toml
  mode  /app/prod.mascope.toml
  env   /app/.runtime/env/prod/prod.mascope.toml

[backend]
  calibration_quality_gate = "enforce"     env      default "warn"

[backend.database]
  shm_size = "20g"                         mode     default "1g"
  ...

[file-converter]
  raw_threads = 1                          base     default 2
```

Each line is a setting whose value differs from the config model's default,
with the layer that set it: `base`, `mode` or `env`. A setting the release's
`base.mascope.toml` moves away from the model's default shows as `base`, not
as a default. A setting is credited to the last layer that writes it, even
when it writes the value the layer below already gave: such a pin stays when
a later release changes that value. A setting the mode or env layer moves
back to the model's default is listed too, since it differs from what the
layers below give. Its note reads `default; over base 1`, naming that layer
and its value. Three more notes a line can carry:

- **`unknown key, ignored by the loader`**: the config model has no such
  setting, so the backend drops it without a word. Usually a misspelt key, or
  a setting from another release.
- **`no default`**: a setting the model leaves to the layers, such as an
  agent's `host`. It is listed only when the mode or env layer sets it.
- **`<hidden>`**: a credential, such as `[file-agent] access_token`. Its value
  is never printed, nor is one nested in a table, such as under a misspelt
  section. Nothing is read from `.runtime/secrets` either.

`--all` prints every setting of the effective config, defaults included, and
`--json` emits the same rows for scripting. Values are shown as the files
write them: a relative path stays relative, and a `MASCOPE_LOGLEVEL` or
`MASCOPE_API_PORT` set in the environment is not applied.

**It reads the image's layers, not the host's.** The backend container reads
the `base.mascope.toml` and `prod.mascope.toml` baked into its image; only the
env directory is mounted from the host. A home made by `mascope init` keeps
its own copies of those two files until `mascope init --force`. So the command
runs its report inside the running backend container, against the image's
files and config models, and needs the stack up. When a host copy differs
from the image's, it warns on stderr and names the file. The report shows
the image's copy, which is what the backend reads. The host's copy still
sets what `mascope prod up` passes to compose, though: the Postgres server
settings and user in `[backend.database]`, the container names, `filestore`
in `[meta]` and the whole `[frontend]` section. For those settings the host
copy is the one in force. `mascope init --force` brings it back in line with
the release.

On a development machine, `mascope dev config` reports the active env the same
way, from the files `mascope dev run` reads. Set `MASCOPE_ENV` to report
another env.

## Provisioning

```sh
git clone git@github.com:ultra-trace-systems/mascope.git && cd mascope
./tooling/ubuntu.sh install
```

`ubuntu.sh` installs system dependencies (Docker, uv, Node, restic, jemalloc,
...), builds the `mascope` binary, writes `MASCOPE_PATH` to `/etc/environment`,
and installs the systemd units (below) by running `mascope prod units install`.
Re-run with `reinstall` after pulling new tooling, or `uninstall` to remove the
binary and units.

### The systemd units without the script

`mascope prod units install` puts the units in place on its own, on a
checkout install or a wheel install (`pip install mascope-cli` or
`uv tool install mascope-cli`, then `mascope init`). Run it as the deploy
user. It runs the privileged steps through `sudo`, and refuses to run as root
or off Linux.

```sh
mascope prod units install --dry-run   # print every file and command, change nothing
mascope prod units install
mascope prod units remove              # stop, disable and delete them; /etc/mascope stays
```

- It fills in the deploy user, the runtime home and the `mascope` executable
  that runs the command (`--bin` names another).
- It writes the units to `/etc/systemd/system`, seeds the settings files in
  `/etc/mascope` once, and enables the boot service, the disk check and the
  assignment-run retention. The update timer stays off until you enable it.
- The units read `MASCOPE_PATH` from `/etc/environment`. It adds the line
  there when it is missing, and refuses when the file names another home.
- A checkout's units come from its `tooling/systemd`. A wheel install's come
  from the copies in the CLI, which are the same files. An update does not
  rewrite the units or the copied scripts: the update runs without `sudo`,
  and they are root's. Re-run it after an update whenever
  `mascope prod doctor` reports them `OUTDATED`.
- The scripts the units run are copied to `/usr/local/lib/mascope`, so a
  rollback to an older CLI leaves the update and the disk check working. A
  checkout's disk check runs its own `tooling/disk-check.sh`.
  `mascope prod doctor` flags a unit that still runs a script from inside a
  venv.
- A re-run keeps each existing settings file and says so. It never changes
  the update timer's state: an enabled timer stays enabled.

> The provisioning user is the deploy user. `mascope.service` and
> `mascope-update.service` run as that user, from the deployment checkout
> (`WorkingDirectory`), and read `MASCOPE_PATH` / `LD_PRELOAD` from
> `/etc/environment`.

> Servers provisioned before `WorkingDirectory` was added got units that
> systemd ran from `/`: with no repository there, the checked-out release tag
> could not be read and every boot deployed `latest` instead. Re-run
> `./tooling/ubuntu.sh install` from the checkout on such a server (it rewrites
> the units and reloads systemd) - a release update alone does not refresh the
> installed units. `mascope prod doctor` reports the drift while it lasts.

Verify a fresh deployment end to end with `mascope prod doctor` plus the
release smoke test, then reboot once and check both again - boot-time
problems (a unit change, a kernel setting that did not persist) only show
on a reboot. Against a production stack the smoke test needs the origin
URL, its owner credentials, and - with the self-signed certificate -
`SMOKE_INSECURE`:

```sh
SMOKE_BASE_URL=https://localhost SMOKE_INSECURE=1 \
SMOKE_EMAIL=<owner email> SMOKE_PASSWORD=<owner password> \
bash tooling/smoke-test.sh
```

### The filestore on a data volume

Uploaded raw files and their processed arrays land in the filestore at
`.runtime/env/<env>/filestore` - usually the fastest-growing part of the
deployment. To keep it on a separate data volume, replace that directory with
a symlink while the stack is down; the tooling resolves the link when it
mounts the filestore into the containers:

```sh
mascope prod down
sudo mkdir -p /mnt/data/filestore
sudo chown 1000:1000 /mnt/data/filestore    # the containers run as uid 1000
rsync -a .runtime/env/default/filestore/ /mnt/data/filestore/
rm -rf .runtime/env/default/filestore
ln -s /mnt/data/filestore .runtime/env/default/filestore
mascope prod up --detach
```

Do not point `[meta] filestore` in the env config at an absolute path
instead: that file is read both on the host (where it picks the volume to
mount) and inside the containers (where the host path does not exist), so
the stack fails to start.

## The stack (boot service)

`mascope.service` brings the stack up on boot and down on shutdown:

```sh
sudo systemctl status mascope.service
sudo systemctl restart mascope.service     # = mascope prod down && up
```

It runs from the deployment checkout, so a boot deploys whatever the checkout
selects - the release tag checked out, or `latest` on a `master` checkout,
exactly like running `mascope prod up` by hand. To hold a server on one release
regardless of the checkout, pin it in `/etc/environment`
(`MASCOPE_VERSION=vX.Y.Z`, read by the unit) - at the cost of editing it by
hand at every update. A `.env` file in the checkout has no effect: the CLI
resolves `MASCOPE_VERSION` itself and passes it to compose.

The pin holds a server on v1.17.0 or later only. An older release pinned under
a newer checkout starts a backend that never reads healthy, so the file
converter and the frontend do not start. To hold a server on one of those,
check its tag out instead, as [Manual update](#manual-update) shows.

A stop (`systemctl stop`, a reboot, a shutdown) runs `mascope prod down`,
which lets the work in flight finish first. The file converter finishes the
file it is converting, then the backend finishes the processing it has
running. Docker gives each up to 90 s before it kills it. An idle stack stops
in a few seconds, and the unit waits up to 300 s (`TimeoutStopSec`) for a busy
one.

Day to day you can also drive it directly:

```sh
mascope prod up --detach       # start (db_init runs pending migrations first)
mascope prod ps                # container status
mascope prod logs --follow backend
mascope prod restart backend
mascope prod down
```

## Updating

A release is either a **fast update** (new container images, no schema change,
near-zero downtime) or a **migration update** (a database migration runs on
startup and causes a short outage). The tooling tells the two apart so you only
schedule downtime when it is real.

### Preflight - know before you apply

```sh
mascope prod update --check        # classify the pending update, change nothing
mascope prod update --check --json # machine-readable
```

Outcome (also the exit code): `up-to-date` (0), `fast-update` (10),
`migration-update` (20), error (2).

### Manual update

```sh
mascope prod update                   # follow the rolling `latest` (master) build
mascope prod update --version v1.18.3 # deploy a specific pinned release
```

`mascope prod update` on its own follows the rolling **`latest`** master build,
whose version shows in the UI as a date+hash build id (e.g.
`2026.07.08-ab12cd34`) - *not* the newest `vX.Y.Z` release. A wheel install
deploys only the release its CLI was cut with, and refuses any other
`--version`, `latest` included, naming the CLI to install for it. To run a pinned
release, pass `--version vX.Y.Z` - a successful update then also moves the
deployment checkout to that tag, so the server keeps tracking (and
reporting) that release across restarts and future updates.

You can also check the tag out first, and **a release older than v1.17.0 needs
that**. Its backend never reads healthy under a newer checkout's compose file,
so on a checkout `--version` alone refuses it before pulling anything and leaves
the running stack as it was. Check the tag out, reinstall the CLI from it, then
update:

```sh
git fetch --tags && git checkout v1.18.3

# CLI before stack: the checkout just swapped in that release's
# docker-compose.yaml, and a release that adds a compose secret has it created
# only by the matching CLI.
CFLAGS="-std=c17" uv tool install --force --reinstall --python 3.12 .   --with-executables-from mascope-cli

# By name: a MASCOPE_VERSION pin in /etc/environment would otherwise win over
# the checked-out tag.
mascope prod update --version v1.18.3   # the UI then shows v1.18.3
```

This pulls the target images and does a rolling restart. Database migrations run
automatically on startup; `db_init` takes a **pre-migration dump** into
`.runtime/database/backups/prod/` first. A failed image pull aborts before the
running stack is touched. (You do **not** need `mascope prod down` first - that
only adds downtime.)

The command then waits, up to 6 minutes each, for the backend and the frontend
to report healthy. Only then does it [delete the previous release's
images](#automatic-image-pruning). If either does not come up, it exits 1 and
names the one that failed. Nothing is rolled back, and the old images stay on
disk: see [Troubleshooting](#troubleshooting). On a checkout whose compose file
is from before the frontend had a healthcheck, the command warns that it does
not wait for the frontend, and you check the site yourself.

#### An image that is not the release's

A release tag such as `v1.18.3` can be moved to another image after the release
was built. A release's manifest can therefore name the digest of each image it
pushed. When it does, every update to that release, by hand or by the timer,
compares the images it pulled with those digests before it recreates any
container. An image with another digest stops the update:

```text
Fast update to v1.18.3 refused: ghcr.io/ultra-trace-systems/mascope/backend:v1.18.3
is sha256:4c1f..., but the release manifest names sha256:9a07.... No container was
recreated. The release's tag may have been moved: find out why before installing
it (docs/maintaining.md, 'An image that is not the release's'). If its checkout
or CLI was moved to v1.18.3 for this update, go back to the previous release's
before a restart: 'mascope prod up' and a reboot do not check the images. --auto
holds v1.18.3 until 'mascope prod update --confirm'.
```

- The stack keeps running what it ran. The command exits 1 (`--auto` exits 2),
  and `.runtime/update/status.log` keeps the message.
- The release is held as after any failed update, so the timer does not install
  it, and `mascope prod doctor` shows it as failed. `--confirm` only has it
  checked again: an image that still does not match is refused again. A
  release candidate is not held, as the timer never installs one; a hold on
  another release stays as it was.
- The refused image loses its local tag. When the stack already ran that
  release, the tag goes back to the image that runs, so a reboot starts that
  one.
- **Go back to the previous release before a restart** if you moved the server
  to this one for the update. `mascope prod up` and a reboot start the release
  the checkout or the CLI names, and they do not compare digests.
    - On a checkout whose tag you checked out first, which the fleet playbook
      does too: check the previous release's tag out again and reinstall its
      CLI.
    - On a wheel install, always after an update by hand: reinstall the
      previous release's CLI with `uv tool install mascope-cli==<calver>`.
- A pull that fails halfway is checked as well: an image that did arrive and
  does not match is refused in the same way.

Then find out what moved the tag: compare the release on GitHub with the image
in the registry, and install a later release or the same one once its tag is
right. *(its container already runs it)* in the message means that image is
already in use on this server, so treat the server accordingly.

Nothing is compared for `latest`, or for a release whose manifest names no
digests. If the manifest cannot be fetched or read, the update warns that the
images are not checked and goes on. `mascope prod update --check --manifest
<file>` makes the same comparison, and exits 2 on a mismatch.

#### Running a release candidate

A **pre-release** (`vX.Y.Z-rc.N`, also `-beta.N` / `-alpha.N`) deploys exactly
like a release - `--version v2.0.0-rc.1`, or check the tag out - and the UI
reports it as `v2.0.0-rc.1`. Nothing that follows releases on its own will
adopt it: `releases/latest` excludes a pre-release, and that is what `--auto`,
the update timer and the in-app **Download File Agent** button all read. So
pair the machines of a piloting site from the pre-release's own versioned
installer asset on its GitHub release page.

Three things to get right, because a candidate is normally short-lived:

- **CLI before stack**, as for any release and more so: the candidate's
  `docker-compose.yaml` can want a secret only the matching CLI creates, and a
  candidate cut on `develop` is further from the installed CLI than a release
  ever is. Check the tag out, reinstall the CLI from that checkout, then
  update - the recipe above. Deploying with `--version` alone moves the images
  while the checkout stays put until the update succeeds, so the stack starts
  under the *previous* checkout's compose file; prefer the tag checkout for a
  candidate.
- **Migrations are forward-only.** A candidate's schema changes are the
  release's schema changes; going back to the previous release means restoring
  the pre-migration dump `db_init` just took, losing everything written since.
  Confirm you can restore *before* updating, not after.
- **Pin it where the boot service reads it.** If you deploy by checking the tag
  out, `mascope prod update` aligns the checkout for you and a reboot redeploys
  the same candidate. If you instead pin by hand, put
  `MASCOPE_VERSION=vX.Y.Z-rc.N` in `/etc/environment` (the unit's environment),
  not just in your shell - a pin only your shell can see leaves the boot
  service deploying something else against a database the candidate has already
  migrated.

You can leave the update timer enabled. `--auto` never moves a deployment
backwards: it compares the newest release against what this deployment would
boot, and when the candidate already supersedes it the run reports "nothing to
do" and changes nothing. Without that check the timer would read the older
release as a pending update and apply it - reverting the pilot silently, or
booting images whose migrations do not know the revision the candidate has
already written to the database. Leaving a candidate is therefore always a
deliberate step: `mascope prod update --version vX.Y.Z`. The timer picks the
site back up on its own once the real `vX.Y.Z` ships, because that supersedes
the candidate.

### Unattended updates (the timer)

`mascope-update.timer` runs `mascope prod update --auto` nightly. It is
installed **disabled**. `--auto` automatically tracks the newest GitHub
**release tag** (`vX.Y.Z`) - there is no version to pin by hand. It only ever
moves forward, so a deployment already running something newer than the newest
release (a release candidate; see above) is left alone. To turn it on:

1. Make sure the stack is running - the applied database revision is read from
   the live Postgres container. **No credentials are needed**: `--auto` reads
   the public GitHub releases API over plain HTTPS.
2. Enable the timer (adjust the window / grace first if you like):

   ```sh
   sudoedit /etc/mascope/update.env      # optional: MASCOPE_UPDATE_WINDOW, grace
   sudo systemctl enable --now mascope-update.timer
   ```

Each run:

- **Already ahead** (this deployment supersedes the newest release) -> nothing.
- **Up to date** -> nothing.
- **Fast update** -> applied inside the maintenance window
  (`MASCOPE_UPDATE_WINDOW`, e.g. `2-5`), then health-checked: the backend and
  the frontend both have to report healthy. A failed health check **alerts and
  stops - it never rolls back automatically**, and it keeps the previous
  release's images (see Troubleshooting).
- **Migration update** -> recorded and reported (exit 30), then applied at the
  next window once its grace period elapses (`MASCOPE_UPDATE_GRACE_DAYS`,
  default 7 days) **or** you confirm it - unless it has been snoozed.
  Deploying that release (or a later one) yourself with `mascope prod update`
  settles the record as well, so `prod doctor` stops reporting it as pending;
  rolling back to an older release keeps it.
- **Failed earlier** (an apply of this release did not come up healthy: its
  migration failed, or the backend or the frontend never turned healthy, see
  [Health at a glance](#health-at-a-glance)) ->
  held: not applied again, and the run exits 2 every time until you act, so
  the timer does not undo your rollback. `mascope prod update --confirm`
  retries it once at the next window; `--snooze <days>` keeps it held but
  quiet for those days. A newer release is tried as usual. Deploying the
  failed release by hand (`mascope prod update --version <tag>`) lifts the
  hold too. If the stack still runs the held release and came up healthy
  once you fixed the cause in place, with no redeploy, `--confirm`
  acknowledges that: the next run finds the stack up to date and only clears
  the record. After a rollback, a `--confirm` retries the release instead.
- **An image is not the release's** (its digest is not the one the release's
  manifest names) -> refused before any container is recreated, whatever the
  hour, and held like a failed apply. See [An image that is not the
  release's](#an-image-that-is-not-the-releases).
- **A secret file is missing** (see the next paragraph) -> not applied, and
  nothing is touched: the stack keeps running the release it ran. The run
  exits 2 and its status names each missing file. It is not held: the next
  window applies the release once the file is there.

Before any start of the stack, the CLI checks every secret file the compose
file in use declares. That is every `mascope prod up` and every update, by
hand or by the timer. A file the compose file's `x-mascope-secrets` block
says how to make is made when it is missing: the MFA key as a random value,
the origin-pull CA and the Turnstile secret key empty. The block is read from
the compose file itself, so a CLI older than that file still makes a secret a
newer release added. Any other missing file stops the start before compose
touches a container, with an error naming it: the database password, the JWT
and owner keys, and the TLS pair are never invented. Restore each from the
deployment's copy of its secrets, or supply it.

An applied update also moves the deployment checkout to the release it
deployed, so a reboot redeploys that same release and `mascope prod doctor`
stays clean.

!!! warning "Reinstall the CLI after an unattended update"

    The updater deliberately never reinstalls itself - a self-reinstall
    mid-run is risky, more so unattended - but it *does* move the checkout,
    which installs the new release's `docker-compose.yaml` beside the **old**
    CLI. `prod doctor` will not catch this: it compares the image tag the
    checkout would deploy against the running containers, and both are already
    on the new release, so it reports clean.

    The next `mascope prod up` - a restart, or a reboot - then drives the new
    compose file with the old CLI. A CLI from before the `x-mascope-secrets`
    block does not read it: if the release added a compose secret, as 1.16.0
    does with `turnstile_secret_key`, compose refuses to create the backend
    *after* replacing Postgres and Redis, and the server comes up with no
    database. A CLI that reads the block makes such a secret, or refuses the
    start with nothing touched; it still runs the old CLI's code.

    So when the timer reports a release applied, reinstall the CLI from the
    checkout before the next restart:

    ```sh
    cd "$(mascope path)"
    CFLAGS="-std=c17" uv tool install --force --reinstall --python 3.12 .       --with-executables-from mascope-cli
    ```

    For a release with migrations this is worth doing deliberately rather than
    leaving to the timer - see [Rolling out a release across several
    servers](#rolling-out-a-release-across-several-servers), which puts the CLI
    first by design.

The checkout move is deliberately cautious - it never discards local
changes - so on a checkout with modifications (or one whose `origin` cannot
be reached to fetch the tag) the update still succeeds with a warning, and
doctor reports the gap as DRIFT until the checkout is aligned by hand:

```sh
cd "$(mascope path)"
git fetch --tags && git checkout vX.Y.Z   # the release the update applied

# Reinstall in the same breath. The unattended updater deliberately never
# reinstalls itself, so aligning the checkout alone leaves the new release's
# docker-compose.yaml paired with the old CLI - and the next reboot's
# `mascope prod up` runs that pairing.
CFLAGS="-std=c17" uv tool install --force --reinstall --python 3.12 .   --with-executables-from mascope-cli
```

Steer a pending migration update, or a release held after its apply failed:

```sh
mascope prod update --confirm    # apply at the next window: skip the grace wait, or retry a held release
mascope prod update --snooze 7   # postpone 7 days
```

Configuration lives in `/etc/mascope/update.env` (`MASCOPE_UPDATE_WINDOW`,
`MASCOPE_UPDATE_GRACE_DAYS`, `MASCOPE_UPDATE_REPO`). Observe activity:

```sh
systemctl list-timers mascope-update.timer
journalctl -u mascope-update.service
cat "$(mascope path)/.runtime/update/status.log"   # applied / pending history
cat "$(mascope path)/.runtime/update/state.json"   # the current pending update
```

### Rolling out a release across several servers

When you run more than one server, roll a new release out **canary-first** and
verify each step rather than updating everything at once.
[`tooling/fleet/update.yml`](../tooling/fleet/update.yml) automates the whole
sequence below (serial, fail-fast, doctor-verified, CLI kept in sync); this
section documents the manual per-server equivalent. The procedure per server
(on the server, from the deployment checkout):

```sh
cd <deployment>            # the mascope checkout, e.g. ~/mascope
git fetch --tags origin
git checkout vX.Y.Z        # the release you are rolling out

# CLI first, stack second. The checkout above already swapped in the release's
# docker-compose.yaml, and a release that adds a compose secret (1.8.0 adds
# mfa_encryption_key) has that file created only by the matching CLI - the
# older one stops the backend and then cannot recreate it.
CFLAGS="-std=c17" uv tool install --force --reinstall --python 3.12 .   --with-executables-from mascope-cli

mascope prod update        # pulls the tagged images, rolling restart (~30 s)
```

Recommended sequence:

1. **Canary.** Update one low-stakes server first. Verify it before touching
   the rest (see the checklist below).
2. **Roll out** to the remaining servers once the canary is healthy.
3. **Watch** error reporting / uptime monitoring for a bit after each wave.

Per-server verification checklist:

```sh
docker ps                                   # mascope_prod_* healthy
mascope prod doctor                          # stack + disk + backups + migrations
curl -sI https://<name>/ | head -1           # app serves through its proxy
```

Two gotchas this procedure exists to avoid:

- **The CLI is not refreshed by `prod update` - and it has to be refreshed
  first.** `prod update` only pulls images; the `mascope` binary is a `uv` tool
  installed by `tooling/ubuntu.sh`. Reinstall it between the checkout and the
  update, as in the sequence above: the checkout brings in the release's
  `docker-compose.yaml`, and a release that adds a compose secret (1.8.0 adds
  `mfa_encryption_key`) has it provisioned only by the matching CLI - compose
  then refuses to recreate the backend it has just stopped. Prefer the
  `uv tool install` line over `ubuntu.sh reinstall`: reinstall goes through the
  uninstall path, which deletes `.runtime/state.json` and with it the server's
  active environment. `prod update` still warns when the running CLI has
  drifted from the checkout - but by then the update has already run.
- **Host env vars apply at login.** If a rollout also changes something in
  `/etc/environment` (e.g. a new `MASCOPE_*` var), start the stack from a
  **fresh** shell session, or the value interpolates empty.

### Expect a burst of restart noise

Each server's rolling restart briefly tears down Postgres, container DNS and
the backend/file-converter socket link, so error monitoring reliably lights up
for ~30 s per server: `the database system is shutting down`,
`Name or service not known`, `... not registered in file converter`,
`/file-converter is not a connected namespace`, and a cluster of socket
token-validation failures as clients reconnect. A user who loads the page while
the backend is down sees "No connection to the server. Retrying..." until it is
back, and then the app loads by itself.

This is expected and self-healing - the converter retries, and files are
ingested normally. Auto-processing rides it out too: when the database refuses
a connection (`too many clients already`, `the database system is starting
up`), it tries the file again, three times over three and a half minutes,
before it records the file failed. What matters is whether it **stops**:

```sh
# on a server, a few minutes after its restart - expect 0
docker logs mascope_prod_backend --since 30m 2>&1 | grep -c "not registered in file converter"
# and nothing quarantined: failed_files sits beside the streams folder
find "$(mascope path)"/.runtime/env/* -type d -name failed_files
```

Errors that keep arriving after the restart window, or any `failed_files`
directory with contents, are real and worth investigating. Resolve the
restart-window issues in the error tracker so a recurrence stands out.

One line in that noise is never expected: the file converter's WARNING that
the backend **is reachable but refused the file converter's service token**
(its error-tracker issue is `file-converter-service-token-refused`). The
backend refuses the converter's connection when the two derive different
service tokens, which they do from `jwt_secret_key`: the usual cause is a
secret changed with only one of the two restarted. It comes at the first
refusal, once for each stretch of refusals, and the backend's log says the
same from its side (`File-converter connection rejected: the supplied service
token does not match`). The converter keeps retrying, but no retry heals it
and no file is converted meanwhile: restart the file converter, or the whole
stack, so both read the same secret. A backend that is simply not up yet
logs differently: `Backend not ready yet` at INFO and, after two minutes, one
WARNING that it is `still unreachable`.

A file the converter found in the streams folder with no upload registered
for it - one left there across a converter restart - can never be stored,
and its uploader cannot be told. Every active global admin and owner is told
instead, under "Needs attention" in the notifications pane, as "Upload
lost" with the file's name. The backend also looks through `failed_files` at
every start and names each file there that no record was made of, so a file
the converter could not report reaches them too. The startup scan names each
file to a person once; the converter names a file again if it is lost again.
The scan also finds files the converter could not read, whose uploader was
told why at the time, so the pane says under each file how it was found.
Upload a lost file again from the instrument, or from `failed_files`, and
then delete it from the folder; a file that could not be read needs looking
at first. A TOF `.h5` file that uses HDF5 features referencing other files
is always refused and kept in `failed_files`, whatever else it holds.

## Backups

[`tooling/backup-cron.sh`](../tooling/backup-cron.sh) runs a two-layer nightly
backup from cron:

1. **Local dumps** — `mascope prod db backup create` writes a compressed `.dump`
   file (PostgreSQL custom format, `pg_dump -Fc`) of the **active environment's
   database** to `.runtime/database/backups/prod/`, then prunes dumps older than
   `LOCAL_RETENTION_DAYS` (default 7). These give fast same-host restores.
   The script prunes only after it finds a dump newer than its own start. With
   none, it stops there and fails: nothing is pruned or pushed off-site, and
   no success is reported. So a night without a dump never ages the last good
   dumps out.
2. **Encrypted off-site copy** — [restic](https://restic.net/) pushes the dump
   directory **and the filestore** (uploaded raw files) to an encrypted remote
   repository, then applies the `KEEP_DAILY`/`KEEP_WEEKLY`/`KEEP_MONTHLY`
   retention policy (defaults 7/4/6). These survive host loss.

Off-site backups are encrypted client-side by restic, so the storage provider
never sees plaintext — this is what lets the privacy notice claim encrypted
backups (GDPR Art. 32).

Neither layer includes `.runtime/secrets/` - deliberately, so no backup medium
holds both the database and the keys that make its secrets usable. The flip
side: restoring onto a fresh host needs the secrets restored separately. Keep
a copy of the secrets files wherever the deployment's other credentials live -
the [two-factor encryption key](#two-factor-authentication) in particular
cannot be regenerated, only lost.

### Prerequisites

```bash
which mascope   # /home/<user>/.local/bin/mascope
which docker    # /usr/bin/docker
which restic    # /usr/bin/restic (installed by tooling/ubuntu.sh)
echo $MASCOPE_PATH   # e.g. /home/<deploy-user>/mascope (from /etc/environment)
```

### Setup

1. **Create the off-site repository.** Any restic-supported backend works:
   - *Hetzner Storage Box* — enable SSH support in the Storage Box settings and
     install the host's SSH key (`ssh-copy-id -p 23 u123456@u123456.your-storagebox.de`).
   - *S3-compatible object storage* (e.g. Contabo Object Storage) — create a
     bucket and an access key pair.
   - *Own backup server* — see below.

   Prefer the **other** hosting provider than the one the server runs on, so a
   provider-level incident cannot take out both the service and its backups.

   #### Using your own backup server

   A machine with large disks (e.g. an office server) can serve as the backup
   target over plain SFTP. Do not expose its SSH port to the internet — connect
   the VPSes and the backup server through a VPN overlay instead
   ([Tailscale](https://tailscale.com/) is the quickest: install on both ends,
   no inbound router ports needed).

   Give **every backed-up server an account of its own** on the backup server,
   one that can do nothing but SFTP into its own directory. The obvious setup,
   one shared account with an ordinary shell, hands every server a key that can
   delete or overwrite every other server's backups, open a shell on the backup
   server and tunnel through it into the rest of the network: one compromised
   server would cost you all of them. The commands below use a group
   `site-backup`, an account `backup-<server>` per backed-up server, a chroot
   per account under `/srv/site-backups` (put it on the big disk) and the keys
   in `/etc/ssh/site-backup-keys`; any names work. `<server>.pub` is the public
   half of the key that server's backup cron uses (made further down), and
   `203.0.113.10` stands for that server's VPN address (`tailscale ip -4`).

   On the backup server, once — the group, two root-owned directories, and an
   sshd drop-in that applies to every member of the group:

   ```bash
   sudo groupadd --system site-backup
   sudo install -d -o root -g root -m 755 /srv/site-backups /etc/ssh/site-backup-keys
   sudoedit /etc/ssh/sshd_config.d/30-site-backups.conf
   ```

   ```
   # Backups: one sftp-only account per backed-up server (group site-backup).
   # Each sees only its own chroot, its repository at /repo; no shell, no
   # terminal, no tunnels. Its keys sit in a root-owned file named after it.
   Match Group site-backup
       ChrootDirectory /srv/site-backups/%u
       ForceCommand internal-sftp
       AuthorizedKeysFile /etc/ssh/site-backup-keys/%u
       DisableForwarding yes
       PermitTTY no
   Match all
   ```

   The closing `Match all` is load-bearing. A `Match` block runs until the
   next `Match` line or the end of the file, so without it a line added to
   this file later — or the block pasted into the middle of `sshd_config` —
   would quietly apply to the backup accounts alone. `Match all` ends the
   block; whatever follows it is global again.

   Then for each backed-up server — an account with no password and no shell,
   its chroot, and its key:

   ```bash
   sudo useradd --system --user-group --groups site-backup --no-create-home \
     --home-dir /nonexistent --shell /usr/sbin/nologin backup-<server>
   # sshd refuses a chroot that is not root's or that anyone else can write;
   # the account cannot create its repository directory there, so make it
   sudo install -d -o root -g root -m 755 /srv/site-backups/backup-<server>
   sudo install -d -o backup-<server> -g backup-<server> -m 700 \
     /srv/site-backups/backup-<server>/repo
   printf 'restrict,command="internal-sftp",from="%s" %s\n' \
     203.0.113.10 "$(cat <server>.pub)" \
     | sudo tee /etc/ssh/site-backup-keys/backup-<server>
   sudo chmod 644 /etc/ssh/site-backup-keys/backup-<server>
   ```

   In the key line, `restrict` turns off forwarding, the terminal and
   `~/.ssh/rc`; `command="internal-sftp"` keeps the key to SFTP even without
   the drop-in; `from=` refuses it from any address but that server's own, so
   a copy of the key is no use anywhere else (it takes a comma-separated list
   if the server may also connect over IPv6). Adding a server later needs no
   reload: sshd reads the account and its key file at login.

   Check the drop-in before reloading sshd, and keep an automatic revert armed
   while you test, so a mistake cannot lock you out of the backup server:

   ```bash
   sudo sshd -t     # syntax; prints nothing when the config is valid
   # a backup account: expect its chroot, internal-sftp, its key file,
   # "disableforwarding yes" and "permittty no"
   sudo sshd -T -C user=backup-<server>,host=<server>,addr=203.0.113.10 \
     | grep -E '^(chrootdirectory|forcecommand|authorizedkeysfile|disableforwarding|permittty) '
   # your own account: chrootdirectory and forcecommand must still be "none"
   sudo sshd -T -C user="$USER",host=<your-machine>,addr=<your-address> \
     | grep -E '^(chrootdirectory|forcecommand) '
   # takes the drop-in out again in 15 minutes unless stopped
   sudo systemd-run --on-active=15min --unit=site-backup-revert \
     /bin/sh -c 'rm -f /etc/ssh/sshd_config.d/30-site-backups.conf && systemctl reload ssh'
   sudo systemctl reload ssh   # the unit is `ssh` on Debian/Ubuntu, often `sshd` elsewhere
   ```

   Keep your current session open, test a fresh login of your own and the
   backed-up server (below), then `sudo systemctl stop site-backup-revert.timer`.
   The revert fails closed: without the drop-in, sshd looks for the backup
   accounts' keys in their (nonexistent) home and refuses them.

   On each backed-up server, as the user that runs the backup cron, make the
   key (no passphrase: cron cannot type one), copy its `.pub` to the backup
   server as `<server>.pub` for the step above, and give the backup server an
   ssh alias that names the account and the key:

   ```bash
   ssh-keygen -t ed25519 -N "" -C "backup@$(hostname)" -f ~/.ssh/id_ed25519_backup
   ```

   ```
   # ~/.ssh/config
   Host <backup-host>
       HostName 203.0.113.20        # the backup server's VPN address
       User backup-<server>
       IdentityFile ~/.ssh/id_ed25519_backup
       IdentitiesOnly yes
   ```

   Connect once by hand to accept the backup server's host key (cron cannot
   answer that prompt; compare the fingerprint with
   `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` there), and check what
   the account can do:

   ```bash
   sftp <backup-host>       # accept the host key; `ls /` then shows only /repo
   ssh <backup-host> true   # refused: "This service allows sftp connections only."
   ```

   In `backup.env` the repository is then the alias and the path the account
   sees inside its chroot — the same `/repo` on every server:

   ```bash
   RESTIC_REPOSITORY=sftp:<backup-host>:/repo
   ```

   Moving from one shared account: take one server at a time, while its
   backup is not running (its repository's `locks/` directory is empty). Set
   up its account as above, but instead of creating an empty `repo/`,
   `sudo mv` its repository there (on the same filesystem that is a rename)
   and hand it over (`sudo chown -R backup-<server>:backup-<server>`,
   `sudo chmod 700`); move its key line
   out of the shared account's `authorized_keys` into the new key file; then
   change `User` in the server's alias and its `RESTIC_REPOSITORY` to
   `sftp:<backup-host>:/repo`. Once the shared account holds no keys, give it
   `/usr/sbin/nologin` (`sudo usermod -s /usr/sbin/nologin <account>`).

   This contains a compromised server; it does not protect that server's own
   backups from it. restic over SFTP cannot be append-only: every server
   prunes its own repository (`tooling/backup-cron.sh` runs
   `restic forget --prune` after each push), so its account must be able to
   delete, and an attacker who holds the server can delete its history — but
   no longer anyone else's. The alternative is restic's
   [rest-server](https://github.com/restic/rest-server) with `--append-only`
   (and `--private-repos`, so each user reaches only its own repository), with
   the pruning moved to the backup server, which then needs every
   repository's password. `backup-cron.sh` always prunes, so that route needs
   the script changed as well.

   Caveats: the backup server needs disk redundancy (RAID/ZFS) and monitoring
   like any other piece of infrastructure, and its location is a
   data-processing location (Art. 30 record / DPA). Keep the drop-in and
   `/etc/ssh/site-backup-keys` in the backup server's own configuration
   backup — a rebuilt box without them refuses every server.
   Migrating to a hosted target later is just a `RESTIC_REPOSITORY` change
   (`restic init` on the new target, or `restic copy` to carry snapshots over).

2. **Configure the host:**

   ```bash
   cp tooling/backup.env.example "$MASCOPE_PATH/.runtime/secrets/backup.env"
   chmod 600 "$MASCOPE_PATH/.runtime/secrets/backup.env"
   # then edit: repository, encryption password, FILESTORE_PATH, retention

   # the backend image runs as UID 1000, so new dumps land owned by the
   # deploy user — but dumps created by releases older than that (or by the
   # docker daemon creating the mount dir) may still be root-owned. Hand
   # them to the user that runs the cron job once, or pruning fails:
   sudo chown -R "$(whoami)" "$MASCOPE_PATH/.runtime/database/backups"
   ```

   ⚠️ Store the `RESTIC_PASSWORD` in the company password manager **before the
   first run** — without it the backups are unrecoverable, by design.

3. **Test manually** before relying on cron:

   ```bash
   MASCOPE_PATH=$MASCOPE_PATH bash tooling/backup-cron.sh
   restic snapshots   # with backup.env sourced — should list the new snapshot
   ```

4. **Install the cron job** (`crontab -e`). Cron does **not** load
   `/etc/environment` or shell profiles, so the header must set the environment
   explicitly:

   ```
   SHELL=/usr/bin/bash
   PATH=/home/<deploy-user>/.local/bin:/usr/bin:/usr/local/bin
   MASCOPE_PATH=/home/<deploy-user>/mascope

   # Nightly backup at 4 AM: local dump + prune + encrypted off-site push
   0 4 * * * $MASCOPE_PATH/tooling/backup-cron.sh 2>&1 | logger -t mascope-backup
   ```

   Output goes to syslog: `grep mascope-backup /var/log/syslog | tail -20`.

   The backend image runs as UID 1000 (override with the `MASCOPE_UID` /
   `MASCOPE_GID` build args), so filestore files are owned by the deploy user.
   Files written by releases that still ran as root need a one-time
   `sudo chown -R "$(whoami)" <filestore>` — until then a user-level cron
   cannot read them.

5. **Monitoring (recommended):** set `HEALTHCHECK_URL` in `backup.env` to a
   [healthchecks.io](https://healthchecks.io) ping URL. The script pings it on
   success and `<url>/fail` on failure, so a silently broken cron job (the
   classic backup failure mode) still raises an email alert. A run that made
   no fresh dump counts as a failure. That includes a night when Docker does
   not answer `docker info` within 5 seconds: `mascope prod db backup create`
   then logs "Docker daemon is not running or not accessible" and exits 1, as
   it does when no database is configured. So do the other database commands
   that check Docker first, `mascope prod db script run` (the assignment-prune
   unit's command) among them. The
   log line names the cause, so read the cron output first
   (`journalctl -t mascope-backup` with the crontab line above).

### Restoring

```bash
# Same-host restore from a local dump (stop the app, list, restore, start):
mascope prod docker stop backend file_converter
mascope prod db backup list
mascope prod db restore <dump>      # without a name: the newest dump
mascope prod up --detach

# Disaster recovery from off-site (new host):
set -a; source "$MASCOPE_PATH/.runtime/secrets/backup.env"; set +a
restic snapshots                                  # pick a snapshot
restic restore latest --target /tmp/mascope-restore
# then: mascope prod db restore from the recovered .dump file, and copy the
# recovered filestore back to the MASCOPE_FILESTORE path.
```

A restore drops the database and loads the dump into an empty one. Three
steps come before the drop, and when one fails the command exits 1 with the
database as it was:

1. **The dump must be readable.** An empty file, a file that is no dump, or one
   cut short in its table of contents is refused. A dump cut short later, in
   its table data, is not noticed until the restore fails on it.
2. **The app must not be running on that database.** What the backend and the
   file converter write while the dump loads would be lost or mixed into it.
   Stop the two with `mascope prod docker stop backend file_converter`.
   `mascope prod down` does not do: it stops Postgres too. File Agents
   retry the uploads that fail meanwhile. `--live` restores with the app
   running all the same. An app that serves another environment is no
   obstacle. The command looks again right before the drop, as the safety dump
   can take hours. It does not look while the dump loads, so stop
   [the update timer](#unattended-updates-the-timer) if it is on: an update
   starts the app.
3. **A safety dump of the database is taken** into
   `.runtime/database/backups/prod/`, and its path is printed. It needs as much
   free disk as any dump of that database, and the time of one. On a disk with
   no room for it, `--skip-backup` restores without one: the data the restore
   replaces is then gone. An environment with no database yet gets none.

A safety dump's name ends in `_pre-restore.dump`. To go back to it, restore it
by name: a restore without a name leaves safety dumps out. The backup cron
prunes them with the other dumps; without the cron, delete them by hand.

A restore has no time limit and runs for as long as it takes; a database of
tens of GB takes well over ten minutes. Run it in `tmux` or `screen`, so a
dropped SSH session does not cut it short. `--jobs N` (`-j N`) runs
`pg_restore` with `N` parallel jobs, which loads the data and builds the
indexes in parallel; keep `N` at or below the server's CPU core count.

Ctrl-C during the safety dump stops the dump and removes its partial file, and
the database is as it was. Ctrl-C after that stops `pg_restore` inside the
Postgres container too, and the command says so. After a restore that was
interrupted or failed there, the target database is incomplete: restore it again, or restore the
safety dump, before starting the stack. Pass `--skip-backup` then, as the
incomplete database is not worth a dump. The read-only role's grants are
issued only after a restore that finished.

Do a **restore drill** (restore latest snapshot to a scratch directory and
`pg_restore --list` the dump) after first setup and then periodically — an
untested backup is not a backup.

### Notes

- All `mascope prod db backup` commands operate on the **active environment's
  database only**; deletion never touches other environments' dumps.
- `pg_dump` for large databases (tens of GB) can take several minutes — the
  dump file grows incrementally while in progress. restic uploads are
  incremental/deduplicated, so nightly pushes are much smaller than the first.
- **Large databases: dump uncompressed.** `pg_dump -Fc` compresses with
  single-core gzip, which is both the dump-time bottleneck and the reason
  restic cannot deduplicate consecutive dumps (each night re-uploads the full
  dump). Set in the env's `prod.mascope.toml`:

  ```toml
  [backend.database]
  dump_compression = "0"
  ```

  This speeds up nightly dumps *and* the pre-migration dump during upgrades
  (shorter downtime window), and lets restic deduplicate and zstd-compress
  dump generations off-site. Uncompressed dumps take 2–4× more local disk —
  lower `LOCAL_RETENTION_DAYS` in `backup.env` to compensate. One-off
  override: `mascope prod db backup create --compress 0`.
- Backup filenames embed a timestamp and the `cron` label, e.g.
  `mascope_test_env_20260313_040001_cron.dump`.
- The script chains dump create and prune sequentially to avoid simultaneous
  writes to `state.json`.
- Pre-migration dumps created by `tooling/db-init.sh` land in the same
  `.runtime/database/backups/prod/` directory, so they are pushed off-site and
  pruned locally by the same run. Use https://crontab.guru to adjust schedules.

### Pre-migration dumps

Separately from the backup cron, `db_init` takes a **pre-migration dump** into
`.runtime/database/backups/prod/` whenever a migration update runs on startup.
To keep these from piling up on a server that has auto-updates but no backup
cron, `db_init` keeps only the most recent `MASCOPE_PREMIGRATION_KEEP` of them
(default 5) and prunes older ones - it only ever touches `*_pre-migration.dump`
files, never the cron/manual dumps. Raise the count (or set up the backup cron
above) if you want a longer local history.

## Copying an environment

`mascope env sync` copies a runtime environment - its filestore and its database - to another env, on the same host or to or from a remote one: the way to stand a test server up on a copy of a site's data, or to move a deployment to a new host. It transfers both the filestore (via [rsync](https://linux.die.net/man/1/rsync)) and the PostgreSQL database (via `pg_dump`/`pg_restore`
staged through .runtime/database/transfer/). Both source and target require an explicit mode (dev or prod) to identify which PostgreSQL server to use.

> [!IMPORTANT]
> Both PostgreSQL containers must be running on source and target machines before executing `env sync`.

A sync to or from a remote host copies both the filestore and the database dump with rsync over ssh. So rsync must be installed on **both** machines, also for a database-only sync with `--skip-filestore`. A path with a space in it, on either machine, is copied whole.

Usage examples:

```bash
# local → local
mascope env sync default dev foo dev

# local → remote
mascope env sync foo prod user@192.168.1.100:bar prod

# remote → local, database only
mascope env sync user@192.168.1.100:bar prod baz prod --skip-filestore

# local → local, filestore only
mascope env sync foo dev bar dev --skip-db
```

The `sync` command follows symbolic links on Linux filesystem both ways - syncing into and from a symlinked directory.

If the target environment does not exist, you will be prompted to create it. Pass `--yes` to skip the prompt.

On transfer failure the staged dump is preserved in `.runtime/database/transfer/` for manual recovery. On success it is deleted and 7-day retention pruning runs automatically.

The sync replaces the target's database, so a **prod** target gets the same three steps as [a restore](#restoring), on the machine that holds it:

- A dump that cannot be read is refused before the target's database is dropped. A dev target gets this step only.
- A target environment the app is serving is refused until the app is stopped there: `mascope prod docker stop backend file_converter`, on the remote host when the target is remote. Stop it before the sync, as the refusal comes after the dump and its transfer.
- A safety dump of the target's database is taken first, which needs free disk on the target machine.

`env sync` has no flag past the last two. The refusal keeps the staged dump and prints the `mascope prod db restore ... --transfer` command that restores it with `--live` or `--skip-backup`; run it on the target machine. The filestore is still synced after a refused database, unless you passed `--skip-filestore`.

### Syncing only part of the filestore

A full filestore can be far larger than the link between the two machines. `--from` and `--to` (both `YYYY-MM-DD`, both inclusive, either one optional) narrow the transfer to a window of acquisition dates:

```bash
# everything acquired since the start of the year
mascope env sync user@192.168.1.100:bar prod baz prod --from 2026-01-01

# one quarter, filestore only
mascope env sync user@192.168.1.100:bar prod baz prod --from 2026-01-01 --to 2026-03-31 --skip-db
```

The filter is a path filter, not a database query: the filestore stores samples as `filestore/<instrument>/<YYYY.MM.DD>/<sample_name>/`, where the date directory comes from the acquisition timestamp in the sample filename. So the window selects on **acquisition date**, not on when a file was uploaded, reprocessed or last modified. The batch cache under `filestore/sample_batches/` has no date in its path and is always transferred; it is rebuildable, so dropping it would only cost recomputation.

> [!IMPORTANT]
> `--from` / `--to` filter the filestore only - **the database is never filtered**. A date-limited sync that also syncs the database leaves the target holding sample rows whose files were not transferred, and those samples fail to load. The command warns when you do this; add `--skip-db` to sync only the files.

If no filestore data falls inside the window the sync fails rather than silently transferring nothing. When the source is on a **remote** host it also fails if the filestore cannot be listed in full - a mistyped env name, a missing filestore, an unreadable directory - rather than filtering against a partial listing and reporting success on an incomplete transfer.

> [!NOTE]
> Two cases still read as an empty window rather than as a failure. `find -L` skips a dangling symlink silently and exits 0, so a filestore whose data volume is not mounted looks empty; and a local source is listed with a glob that cannot report an error at all, so an unreadable directory there narrows the transfer without a word. Check the target after a sync that reports fewer dates than you expected.

### Ownership and permissions after sync

rsync is run without `-o`/`-g`, so ownership is not carried across: every file lands owned by whoever runs the **receiving** side - the SSH login user for a push, the invoking user for a pull or a local sync. Mascope's containers run as the deployment's own uid (1000 by default; see `MASCOPE_UID` in `server/backend/Dockerfile`), so if those two differ the app cannot read or write what was just synced.

The sync detects this by comparing the receiving uid against the owner of the target env directory, and prints the exact command to fix it:

```
sudo chown -R 1000:1000 /srv/mascope/.runtime/env/default
```

Pass `--chown` to have the sync attempt that itself. It uses `sudo -n` (non-interactive) on the receiving machine and falls back to printing the command when passwordless sudo is not available - the sync is not failed either way.

If the filestore is a symlink to a data volume (see [The filestore on a data volume](#the-filestore-on-a-data-volume)), chown its target too: `chown -R` does not follow symlinks. `--chown` resolves the link and covers both paths.

File modes are forced to `755` for directories and `644` for files - the same bits the backend writes under the default umask, so a synced tree is indistinguishable from a natively written one. Note that this also applies on a **re-sync**: modes hand-tightened on an existing target filestore are reset to `755`/`644`.

## Packaging a dataset for deposit

A user who publishes their data deposits it in a data repository such as
Zenodo, which keeps it and mints its DOI. `mascope export package` writes what
they upload: one zip archive of a dataset, holding its raw files, its batch
spreadsheets, its target collections, a README that says what was measured,
how, under what licence, by whom and with which software, and a manifest with
the SHA-256 of every file, also written as an RO-Crate for repositories and
RO-Crate viewers. The user guide's
[Export files](user/reference/exports.md#the-deposit-package) lists what it
holds.

A user with the editor role in the dataset's workspace builds the same archive
from the app: right-click the dataset, *Prepare for publication*. The app and
the command run one builder, so the archive is the same. The app builds it in
a directory of the build's own under the env's `temp/packages/`, then moves it
into the user's own temp directory, from which the browser downloads it. It
stays there for 24 hours, the latest one per dataset and user, as every temp
download does ([Disk space](#temp-downloads)). On a server where users package
large datasets, plan for a day's worth of their raw files' size again on the
env's disk.

```bash
mascope export package <dataset id>                 # into the current directory
mascope export package <dataset id> -o ~/deposits/  # into a directory
mascope export package <dataset id> -o deposit.zip  # under a name of your own
```

The dataset id is in the app's address bar, after `d=`, when the dataset is
open. The archive is named `mascope-package_<dataset id>_<dataset name>.zip`,
and an archive already at the output path is replaced. An output path that
ends in `/` is a directory, made if it is missing; its parent must exist.

The archive is built inside the running backend container, from the database
and filestore of the env the stack runs, in a directory of the run's own under
that env's `temp/packages/`. Then it is copied to the output path and removed
from the container. Two runs at once, of one dataset too, do not meet. Ctrl-C
stops the build in the container as well, and it removes what it had written.
The stack must be up. While the archive is built it needs the archive's size
free on the env's disk, and again where it is copied. A developer's source
checkout builds the package itself instead, from the active env's dev database
and filestore; `--in-container` asks for the container there too.

The archive holds every raw file of the dataset, deflated: plan for most of
the raw files' size, and a few seconds per hundred megabytes. Zenodo takes
up to 50 GB a record.

The command reads whatever dataset it is given, whichever workspace it is in:
whoever runs it has the database. When it is done it says what it wrote, and
warns when the archive is not ready to deposit as it stands:

- **No licence, no authors, no description, or no samples.** These are the
  gaps the app's **Prepare for publication** flags, by the same rule. A
  repository asks for the first three, and a package of no samples describes
  no measurement. The user fills them in on the dataset in the app, and the
  package is built again. A deployed release from before this check reports
  no gaps, and has no **Prepare for publication** either: the command says
  so, and the operator checks the dataset's licence, authors, description and
  samples by hand.
- **Sample files with no raw file.** The filestore keeps only the data
  converted from them, so the package describes them without the file.
- **Raw files changed since upload.** Their SHA-256 is not the one recorded
  when they were uploaded. The manifest gives both. A file that changed on the
  server's disk is worth looking into before it is published.

A deposit is public once uploaded. The acquisition records beside the raw
files go out without their `machine`, the host name and Windows machine GUID
of the instrument computer. The raw files themselves are packed as they were
uploaded, and a Thermo `.raw` file's header can still name the instrument and
its computer: a user who must not publish those de-identifies the raw files
before depositing.

Hand the archive to the user to check its README and upload it. Once the
repository has minted a DOI, it goes into the dataset's related identifiers,
so that a package built later points at the deposit.

## Disk space

A full disk is the classic way to take the whole stack down: Postgres cannot
write and wedges. Everything that grows lands on the host - the Postgres data,
the filestore (uploaded raw files) and dumps under `.runtime/`, and docker's
image store under `/var/lib/docker` - usually sharing one filesystem. Three
guards keep it from filling silently, and a fourth - the
[upload disk floor](#upload-disk-floor) - refuses new uploads once the spool's
filesystem runs short.

### The monitor (early warning)

`tooling/ubuntu.sh` installs and **enables** `mascope-disk-check.timer`, which
runs [`tooling/disk-check.sh`](../tooling/disk-check.sh) every 15 minutes. It
never deletes anything - it measures free space on the `.runtime` filesystem,
each env's filestore when that is a symlink to a volume of its own, and the
docker filesystem, and reports to the journal. When a filesystem drops below
the floor it pings a healthchecks.io-style URL so you are alerted with lead
time; when one is filling fast enough to reach the floor soon, it pings a
second one.

A floor alone gives a disk that fills fast little warning: at 19 GiB a day, a
10% floor on a 1 TiB disk is crossed about five days before the disk is full.
So each run also appends the free space to
`$MASCOPE_PATH/.runtime/disk-check/history.tsv` (the only file it writes besides
a lock beside it, kept to the last 60 days), fits how many GiB a day the
filesystem has been filling
over the last 7 and 30 days, and projects when it reaches the floor and when
it is full, at the faster of the two rates - the 7-day rate catches an
instrument that has just started a long run, the 30-day rate keeps a quiet
week from hiding a disk that fills in bursts. Every journal line carries it:

```
[disk-check] ok:  state (.runtime) (/) has 647.3 GiB / 37% free; rate +2.1 GiB/day (7d), +1.8 GiB/day (30d); 174.9 GiB floor in ~225 days, full in ~308 days
```

The rate is a least-squares fit of *used* space over every sample in the
window, so growing the filesystem does not read as freeing space and one
reading taken while a dump is being written is not projected forward. Freeing
space does lower the rate for as long as the cleanup stays inside the window,
so after a large cleanup the projection is optimistic for a while - the floor
still applies. Rates appear after a day of history.

Configure it in `/etc/mascope/disk-check.env` (chmod 600, template
[`tooling/disk-check.env.example`](../tooling/disk-check.env.example)):

- `MIN_FREE_GB` (default 10) - absolute floor; the "about to crash" signal.
- `MIN_FREE_PCT` (default 10) - percentage floor; an earlier warning. Set to
  `0` on a very large disk to avoid paging while tens of GiB are still free.
- `MIN_DAYS_TO_FLOOR` (default 30) - warn when the filesystem is projected
  to drop below the floor within this many days. `0` disables the warning; the
  rates are still logged. An env file seeded before this setting existed does
  not list it, and the default applies. A threshold that is not a plain number
  is logged and replaced by its default.
- `HEALTHCHECK_URL` - **set this to actually get alerted.** Every run pings
  the URL while no filesystem is below the floor (so a stalled monitor is
  itself flagged) and `<url>/fail` while one is. Use a check separate from the
  backup one.
- `HEALTHCHECK_FILLING_URL` - a **second** check, for the fill-rate warning:
  `<url>/fail` while a filesystem is projected to reach the floor within
  `MIN_DAYS_TO_FLOOR` days, or is below it, and `<url>` otherwise - so it does
  not report "recovered" at the moment the floor is crossed. It is kept apart
  because healthchecks.io notifies on a change of state: one check already
  down for the warning would say nothing when the floor is actually crossed.
  Without it, the warning is journalled and recorded as a `/log` event on
  `HEALTHCHECK_URL`, which notifies no one.

```sh
sudo systemctl start mascope-disk-check.service   # run it now
journalctl -u mascope-disk-check.service          # what it found
```

### Temp downloads

Every download the app writes - a spreadsheet, a CSV, the raw-file bundle, a
dataset's [deposit package](#packaging-a-dataset-for-deposit) - goes into the
user's own directory under the env's `temp/`, from which the browser fetches
it. The bundle zips raw files and the package copies them, so either can be
as large as a dataset. The bundle is one zip, written straight from the stored
raw files, with no folder of copies beside it. It is refused, with nothing
written, when the raw files it would hold, summed, would leave less free space
in `temp/` than the uploads keep ([Upload disk floor](#upload-disk-floor)):
the user is told how much is free, how much the bundle needs and how much
must stay free. Each bundle is checked on its own and nothing is reserved, so
several large bundles started at once can pass together and still fill
`temp/`. How often an account may ask for one is the
[Raw file download budget](#raw-file-download-budget). A single raw file is not
written there at all: the browser fetches it from the filestore through
`GET /api/sample/files/{id}/raw`, which checks the user's access to it again,
so it takes no space in `temp/`. A download stays for
**24 hours** after it was written: each new export removes every user's
downloads older than that. So `temp/` holds about one day of downloads. While
no one exports, the older ones wait for the next export. A restart empties
`temp/` as a whole. A user who comes back after a day exports again. The
uploads in flight under `temp/tus/` and the package builds under
`temp/packages/` are not downloads; uploads have a sweep of their own
([Upload disk floor](#upload-disk-floor)).

### The update disk guard

`mascope prod update` (and the unattended `--auto`) refuse to pull new images
when free space on the docker image store is below `MASCOPE_UPDATE_MIN_FREE_GB`
(default 5 GiB) - a pull that fills the disk mid-flight is worse than a deferred
update. Under `--auto` the shortfall is written to the update `status.log` and
exits with the error code, so the timer surfaces it. Tune the floor in
`/etc/mascope/update.env`.

### Automatic image pruning

After a **successful** update, one that left the backend and the frontend
healthy, the tooling runs `docker image prune -af`, which removes the
superseded release's images (new images are pulled on every update
and the old ones are otherwise left behind, accumulating gigabytes over time -
especially with unattended updates). The running stack's images are referenced
and kept; a manual rollback re-pulls the previous release (guarded by the disk
guard above), the same as the documented rollback flow. After a failed update
nothing is removed.

## PostgreSQL tuning

Settings live in `[backend.database]` in `.mascope.toml` layer files.
Postgres tuning parameters are passed as `-c` flags via Docker Compose command override.
`shm_size` is a Docker field - applied via `shm_size:` in compose, never passed to postgres.

**References:**

- [PostgreSQL Parameter Tuning Best Practices - mydbops](https://www.mydbops.com/blog/postgresql-parameter-tuning-best-practices)
- [How to Tune Database Parameters - EnterpriseDB](https://www.enterprisedb.com/postgres-tutorials/comprehensive-guide-how-tune-database-parameters-and-configuration-postgresql)
- [PostgreSQL Resource Consumption Docs](https://www.postgresql.org/docs/current/runtime-config-resource.html)

### Recommended Values

| Setting                        | PG Default | Base (dev, ~16 GB SSD) | Prod (64 GB NVMe) |
| ------------------------------ | ---------- | ---------------------- | ----------------- |
| `max_connections`              | 100        | 100                    | 200               |
| `shared_buffers`               | 128MB      | 512MB                  | 16GB              |
| `effective_cache_size`         | 4GB        | 4GB                    | 48GB              |
| `work_mem`                     | 4MB        | 32MB                   | 64MB              |
| `maintenance_work_mem`         | 64MB       | 512MB                  | 4GB               |
| `autovacuum_work_mem`          | -1         | -1                     | 2GB               |
| `wal_buffers`                  | auto ~16MB | 16MB                   | 16MB              |
| `min_wal_size`                 | 80MB       | 512MB                  | 1GB               |
| `max_wal_size`                 | 1GB        | 2GB                    | 4GB               |
| `checkpoint_completion_target` | 0.9        | 0.9                    | 0.9               |
| `wal_compression`              | off        | on                     | on                |
| `random_page_cost`             | 4.0        | 1.1                    | 1.1               |
| `effective_io_concurrency`     | 1          | 200                    | 200               |
| `default_statistics_target`    | 100        | 100                    | 100               |
| `jit`                          | on         | off                    | off               |
| `autovacuum_max_workers`       | 3          | 3                      | 4                 |
| `shm_size` (Docker)            | 64m        | 1g                     | 20g               |

### Connections

- **`max_connections`** — Server-side cap on concurrent connections. Size it from the app:
  `workers × (pool_size + max_overflow)` plus ~10 headroom (`superuser_reserved_connections`
  defaults to 3, plus `db_init`, backup dumps, and interactive psql). Each idle connection
  costs only a few MB, so a generous cap is cheap — but every *active* connection can
  allocate `work_mem` per operation, so check the `work_mem` formula below when raising it.
  Requires a postgres container restart.

- **Sample assignment runs per worker** — A sample assignment run holds up to two of its
  worker's pooled connections. One stays pinned to the sample's claim from the run's
  start to its end; the other serves the run's own reads and writes. So one worker runs only
  as many at once as its pool carries beside its requests, at least one:

  ```
  (pool_size + max_overflow - 2 × min(pool_size, max_overflow)) ÷ 2, rounded down
  # Prod (3 + 7): (10 - 6) ÷ 2 = 2 runs per worker
  # Dev (5 + 10): (15 - 10) ÷ 2 = 2 runs per worker
  ```

  `min(pool_size, max_overflow)` is the requests a worker admits at once, two connections
  each. A run started past that number waits as `pending`, holds no connection, and starts
  as an earlier run on the worker ends, so many runs started at once through the API or the
  SDK all complete, a few at a time. To run more at once per worker, raise `max_overflow`,
  which costs nothing while idle, and `max_connections` with it. Raising `pool_size` alone
  admits more requests first, and can leave fewer runs.

  Two kinds of assignment do not queue. **Assign batch** walks its samples one after another
  in a task of its own and takes no sample's claim. With
  `peak_assignment_ingest_ledger = "sample"`, the automatic run of a processed sample starts
  at once, so processing never waits for the queue. Such runs add to the number above: up to
  three for newly acquired files, which a worker processes at most three at a time, and one
  for each sample being processed on request, which nothing limits.

### Memory

- **`shared_buffers`** — PostgreSQL's dedicated data page cache. The single largest performance
  lever - pages cached here cost zero I/O on repeated reads. Rule: **25% of RAM**. Above ~40%
  competes with the OS page cache and yields diminishing returns. PostgreSQL's 128MB default is
  a historical artifact.

- **`effective_cache_size`** — Planner hint only, **no memory is allocated**. Tells the planner
  how much total cache (shared_buffers + OS page cache) is available. Too low causes the planner
  to prefer sequential scans over index scans on large tables. Set to **75% of RAM**.

- **`work_mem`** — Per-operation memory for sorts, hash joins, hash aggregates, window functions.
  **Allocated per operation per connection** - a query with three sort nodes uses 3× work_mem.
  Too low causes disk spills (10–100× slower). Worst-case formula:

  ```
  workers × (pool_size + max_overflow) × ops_per_query × work_mem
  # Prod: 12 × 10 × 3 × 64MB = ~22.5GB theoretical worst case - acceptable on
  # 64GB next to shared_buffers=16GB (assumes every connection running 3 sorts
  # at once, which real workloads never reach)
  ```

  Diagnostic: set `log_temp_files = 0` and watch for spill entries in logs.

- **`maintenance_work_mem`** — Memory for `VACUUM`, `CREATE INDEX`, `ALTER TABLE`, `pg_restore`.
  Only a few maintenance ops run concurrently so this can be set high safely.

- **`autovacuum_work_mem`** — Memory per autovacuum worker. `-1` inherits `maintenance_work_mem`.
  Set explicitly in prod so background autovacuum workers don't consume the full
  `maintenance_work_mem` allocation.

- **`wal_buffers`** — Shared memory buffer for WAL records before flush to disk. Auto-tunes to
  1/32 of `shared_buffers`, capped at 16MB. Set explicitly so it's visible in config.
  **Requires container restart** (shared memory allocation).

### Checkpoints and WAL

- **`min_wal_size` / `max_wal_size`** — WAL files below `min_wal_size` are recycled rather than
  deleted. `max_wal_size` is the ceiling before a checkpoint is forced. Too small causes I/O
  spikes from forced checkpoints. Scale with `shared_buffers` - a larger buffer pool accumulates
  more dirty data between checkpoints.

- **`checkpoint_completion_target`** — Fraction of the checkpoint interval over which dirty page
  writes are spread. At `0.9`, writes are distributed evenly - no I/O spike at checkpoint
  boundary. Default since PG14 but set explicitly for visibility.

- **`wal_compression`** — Compresses WAL records before writing. Reduces WAL volume and disk
  usage at minor CPU cost. `on` uses zlib - available in standard `postgres:16-alpine`.
  `lz4` requires PostgreSQL compiled with `--with-lz4` (**not in the standard image**).

### Planner

- **`random_page_cost`** — Cost of a random page fetch relative to sequential (always 1.0).
  Default 4.0 assumes spinning disk - causes the planner to avoid index scans and prefer
  sequential scans even when an index would be faster. Set to **1.1 for SSD/NVMe** where random
  reads are nearly as fast as sequential. Getting this wrong causes full table scans on large
  tables that have usable indexes.

- **`effective_io_concurrency`** — Concurrent I/O requests for bitmap heap scans. Default 1
  assumes a single spinning disk. Set to **200 for SSD/NVMe**. No effect on sequential scans.

- **`default_statistics_target`** — Histogram depth per column collected during `ANALYZE`. Higher
  values give the planner more accurate row estimates for skewed data. PostgreSQL default 100 is
  adequate as a baseline. For heavily skewed columns (isotope counts, intensity values), set
  per-column:

  ```sql
  ALTER TABLE match_isotopes ALTER COLUMN intensity SET STATISTICS 500;
  ANALYZE match_isotopes;
  ```

- **`jit`** — JIT compilation benefits long analytical queries but adds overhead on short
  transactional ones. Disabled for Mascope's mixed workload - re-evaluate with profiling data
  if specific long queries would benefit.

### Autovacuum

- **`autovacuum_max_workers`** — Parallel autovacuum workers. Each consumes `autovacuum_work_mem`.
  Default 3 is fine for dev; 4 in prod with many large tables prevents dead tuple accumulation.

  The global `autovacuum_vacuum_scale_factor` default of 0.2 means vacuum triggers after 20% of
  the table is modified - on a 450M-row table that's 90M dead tuples before cleanup. For large
  tables, override per-table:

  ```sql
  ALTER TABLE match_isotopes SET (
      autovacuum_vacuum_scale_factor = 0.01,
      autovacuum_analyze_scale_factor = 0.005
  );
  ```

### Docker: shm_size

`/dev/shm` tmpfs inside the postgres container. PostgreSQL uses it for shared_buffers, WAL
buffers, lock tables, and IPC. Docker default 64MB causes crashes with any real shared_buffers:

```
ERROR: could not resize shared memory segment: No space left on device
```

Rule: `shm_size >= shared_buffers + 2GB overhead (WAL buffers, lock tables, IPC)`

> **Uses Docker byte format: `m` / `g` - not PostgreSQL format `MB` / `GB`.**
> The Pydantic validator rejects PostgreSQL format values for this field.

### Verifying Settings

```bash
# Confirm settings applied
mascope prod db cli -p
postgres=# SHOW shared_buffers;
postgres=# SHOW work_mem;
postgres=# SHOW random_page_cost;

# Check /dev/shm allocation and usage
docker exec mascope_prod_postgres df -h /dev/shm

# Check postgres shared memory segments
docker exec mascope_prod_postgres psql -U mascope_user \
  -c "SELECT name, size FROM pg_shmem_allocations ORDER BY size DESC LIMIT 10;"
```

## User accounts

### Requiring a password change

Requiring a change puts every account through the password policy in
[authorization.md](authorization.md#passwords). Reach for it whenever you want
every password re-set - after tightening a rule, on a periodic refresh, or if you
suspect credentials are exposed. Accounts keep whatever password they had until
then: the policy is only enforced at the moment one is set.

It is a **soft** requirement, not a lockout. Everyone signs in with their existing
password as usual, and is then held at a password screen until they set a new one
that passes the policy and differs from the old. Nobody is excluded - the owner
who triggers it and deactivated accounts included, so a reactivated account cannot
come back on a pre-policy password.

An owner can do it from **Manage users** in the web interface or with a script on
the server. Either way, anyone with the app open is moved to the password screen at
once. On the server:

```sh
# report what would change, without changing anything
MASCOPE_REQUIRE_PASSWORD_CHANGE_DRY_RUN=1 mascope prod db script run require_password_change

# require the change
mascope prod db script run require_password_change
```

The script reaches open tabs through Redis, as the app's own workers do. If it
cannot reach Redis it says so, and open sessions move to the password screen when
their next request is refused. If Redis stops answering while the script runs,
the script tries those tabs again for up to 30 seconds (three retry intervals),
then ends with an error, "Dropped N eviction(s) that found Redis out of reach",
and a closing warning in place of "moved to the password screen at once": those
tabs move when their next request is refused.

Maintenance scripts like this one ship in the backend image, and
`mascope prod db script` lists and runs them inside the backend container -
`mascope prod db script list` shows what the deployed release offers, and both
`list` and `run` need the stack up. The CLI itself needs no source checkout.

**Ctrl+C ends the command, not the script.** `run` starts the script through
`docker exec`, which passes no signal on. Ctrl+C, or the terminal or SSH
session going away, ends the command on the host, and the script goes on in
the container through everything it has left. On a Ctrl+C the command says
whether the script still runs, and exits with status 130. To see for yourself,
`docker exec <backend container> pgrep -f <script>` prints nothing once it has
ended. Its output no longer reaches the terminal, but still goes to the
backend's log file, `<date>.backend.log` in `.runtime/env/<env>/logs/prod/`.
Whether a script can be stopped, and how, is its own section's to say: one
interrupt is safe for some scripts and not for others. Do not start a script
again while it still runs.

**Time it deliberately.** Changing a password revokes that user's API access
tokens; see below.

### Undoing it

There is no way to withdraw the requirement through the web interface. On the
server:

```sh
mascope prod db script run clear_password_change_requirement
```

Anyone held at the password screen leaves it at once, as they were moved to it.
If the script cannot reach Redis, or Redis stops answering while it runs and
does not answer again within 30 seconds, it says so, and they leave the screen
when they reload the page. Its closing line then is a warning, not "leave the password
screen at once".

Set `MASCOPE_CLEAR_PASSWORD_CHANGE_EMAILS` to a comma-separated list to release
only some accounts. Note that the pre-script database dump is a whole-database
restore, not a per-account undo - use the script, not the dump.

Accounts whose password an administrator reset keep that administrator-issued
password, so releasing them leaves it in place. Reset those accounts again
instead.

### Effect on API access tokens

When a user changes their password, that user's access tokens are revoked.
New uploads are unaffected, since each upload is given a file-converter token of
its own, but **SDK and notebook tokens are not reissued** - their holders must
regenerate them.

A **paired instrument agent is not affected**: its credential belongs to the
machine account the pairing created, not to the person who approved it, so no
password change touches it. The exception is an agent still running on a
pre-registry token issued to a human before it was re-paired - that token sits on
the person's row and is revoked with the rest. Re-pair those machines before a
deployment-wide password requirement, not after. A **TOF agent** is always such
an exception: it has no pairing support, so its token stays a person's for as
long as it runs. Replace it with the File Agent before the requirement, or regenerate its
token from that person's settings and put it in the agent's config once they
have changed their password.

Requiring the change does not revoke anything by itself; tokens are revoked per
user, as each one complies.

### Paired instrument machines

An instrument agent authenticates as a **device**: approving a pairing request
creates a registered device named after the machine, a dedicated machine account
the agent signs in as, and a device-bound token. **Paired machines** under
Settings lists them with their service, the instrument each agent reports
watching, the agent release last seen and when each was last seen, and lets you
rename or revoke one machine on its own. The instrument and the release are
what the agent reported, and both follow what it reports now: a machine
repointed at another instrument, or rolled back to an older agent, says so on
its next upload rather than keeping what it first reported. A machine running
an agent that predates the fields shows neither, which is how far an agent
upgrade has got. Correct a wrong instrument in that machine's `config.toml`
and restart its agent - the server takes the agent's word for what it
watches, so correcting it anywhere else would not stick.

The token opens what an upload needs and nothing else: uploading raw files, the
list of raw files, the server's version and the token's own renewal. Any other
request with it is refused with a 401, whatever role the machine account has. A
script that borrowed an agent's token to read or change data stops working for
that reason, and needs a personal token instead
([authorization.md](authorization.md#access-tokens)).

Two consequences worth knowing before an upgrade:

- **Revoking is per machine.** Revoking a device deactivates its machine account
  and clears its tokens, stopping that machine and nothing else. *Regenerate* -
  which replaces the tokens issued to **you** - no longer affects a paired agent,
  because the credential is not yours.
- **The Settings list is scoped to the devices you sponsor.** Reviewing or
  revoking someone else's device is an API call, not a click:
  `GET /api/auth/devices/all` and `DELETE /api/auth/devices/{id}`, within the
  usual user-management role ceiling.

#### Requiring paired credentials

Agent tokens issued before the device registry existed keep working, so a
deployment upgrading into this does not have to re-pair every machine the same
day. Once every agent machine **has** been re-paired, close that door:

```toml
[backend]
require_device_tokens = true
```

then `mascope prod up`. Any `file-agent`, `instrument-agent`, `tof-agent` or
`export-agent` bearer token with no device behind it is then refused with a
message telling the operator to re-pair, instead of being accepted as a
person's token. It ships
**off**, and turning it on before a machine is re-paired stops that machine's
uploads - so treat it as the last step of the rollout, not the first. The TOF
agent and the export agent have no pairing support on the client side, so it
stops those outright: replace every TOF agent with the File Agent before turning
it on. Personal and
SDK tokens are unaffected either way: the rule applies only to agent services.

### Two-factor authentication

Accounts can protect sign-in with a second factor (TOTP), and a deployment can
require one by role - [authorization.md](authorization.md#two-factor-authentication)
describes the feature as users and admins see it, and the
[user guide](user/guides/two-factor.md) walks through enrolment. Three things
concern the operator: one secret, one policy setting, and the last-resort
reset.

**The encryption key.** `.runtime/secrets/mfa_encryption_key.txt` encrypts the
stored TOTP seeds. `mascope prod up` generates it when missing, so it appears
on a deployment's first start once that release's CLI is installed. Two properties
matter:

- **It is not in the nightly backups** - deliberately, so a database dump (or
  a stolen off-site copy) cannot be used to mint codes. That makes the file on
  the host the only copy: keep one off the server, wherever the deployment's
  other credentials live. On a server rebuilt from backups without it, every
  enrolled account's TOTP stops verifying; recovery codes still work (their
  hashes live in the database), so each user can sign in and enrol again - but
  every one of them has to.
- **Never rotate it casually.** Replacing it has exactly the same effect as
  losing it. Unlike `jwt_secret_key.txt`, there is no routine reason to change
  it.

**Requiring it.** Set `mfa_required_min_role` under `[backend]` in the env's
config toml (`admin` covers admins and owners, `guest` covers everyone), then
`mascope prod up` to recreate the backend. No image rebuild is needed - the
frontend reads the policy from the API. Two guards catch misconfiguration at
startup rather than at someone's expense: a value that is not a role name
stops the backend, and so does an active policy with no usable encryption key
(which would otherwise hold every covered account at an enrolment screen that
cannot complete).

**When someone is locked out.** Recovery codes and in-app resets (Manage
users) cover most cases. The host-level escape hatch exists for the case
nothing in the app can reach - the only account that could reset the factor
has lost its own authenticator and its codes:

```sh
mascope prod mfa status          # who holds a second factor (machine accounts: exempt) + unused code counts
mascope prod mfa reset <email>   # clear it so its holder can enrol afresh
```

The reset changes no password and reveals nothing; it only stops the second
step being demanded, so the account's holder can sign in and set up a new
authenticator. Open sessions are not ended - restart the backend if you need
them closed.

## The edge (Cloudflare) and authenticated origin pulls

A fleet server is reached through Cloudflare. Its firewall admits port 443 from
Cloudflare's address ranges only (the fleet `firewall` role, or
[`tooling/ufw-allow-cf.sh`](../tooling/ufw-allow-cf.sh) on a single host), and
the frontend restores each visitor's address from `CF-Connecting-IP`. Until a
site's CDN IP allowlist comes off, the allowlist is what keeps the internet away
from its sign-in page. Before it comes off, the edge has to carry the rest: the
console settings below, and the origin refusing anything that did not come
through our own zone.

**Do it on the staging deployment first**, leave it a week, and check GlitchTip
for new issues before the next site. Then repeat it per site, recording each
step as done for that site.

### The host's own listener, :8443

The frontend also listens on port 8443, published on the host's `127.0.0.1`
only. It is the same server as :443, except that it never asks for a client
certificate. Neither the internet nor a tailnet peer can reach it. It is how
the host itself reaches the origin once origin pulls are on:

- the reboot playbook's API probe asks it first, and asks :443 only when it is
  not there, as on a release from before it;
- the security suite's origin vantage points at it
  ([monitoring runbook](../tooling/monitoring/README.md), section 10);
- an operator's check from the host:

```sh
curl -sk -o /dev/null -w '%{http_code}\n' -X POST -H 'Content-Type: application/json' -d '{}' \
  --resolve <app host>:8443:127.0.0.1 https://<app host>:8443/api/auth/login   # 422
```

### Console checklist

Settings in the Cloudflare dashboard for the site's zone, one checkbox each. The
application's own limits, which the edge must not undercut for one client, are
10 sign-in attempts per 60 s per address and 15 per 300 s per account
(`api/new/auth/routes.py` and `api/new/auth/login.py`). The plan the zones are on shapes two of the items:
the WAF ships with a small managed ruleset only, and rate limiting is one rule
with a fixed 10-second window.

- [ ] **Managed rules.** The managed ruleset the plan provides is on by itself
  and has no deploy step: check under WAF > Managed rules that it is still
  enabled. It carries a few high-severity rules only; the full Cloudflare
  Managed Ruleset and the OWASP core rules are not on this plan, so nothing
  below relies on them.
- [ ] **Rate limit on sign-in and tokens.** The plan's one rule: `POST` to
  `/api/auth/login` or `/api/auth/access_token/regenerate`, counted per IP,
  **15 requests per 10 s**, action Block. The window is fixed at 10 s, so the
  threshold has to be read against the application's limit over that window:
  a client may send all of its 10 attempts per 60 s inside one 10-second
  window, and any threshold above 10 lets the application's own 429 answer
  that client first. A lower one, such as 5 per 10 s, blocks at the edge
  first, where the attempt is never logged by the application and the user
  sees a Cloudflare block page instead of the sign-in form's message. Leave
  `/api/auth/pairing/` and `/api/auth/mfa/` out: their own limits allow more
  (30 polls per 60 s, 60 verifies per 300 s).
- [ ] **Turnstile on the sign-in form**, not a challenge rule (below). Put no
  Managed Challenge on `/api/auth/login`: the web app signs in with `fetch`, and
  Cloudflare cannot show a challenge to a `fetch` request, so the sign-in gets
  a 403 carrying `cf-mitigated: challenge` that the page never shows. Leave
  everything else challenge-free too: SDK and agent calls with a bearer token,
  `/api/sample/files/upload` and its `tus` route, `/api/auth/pairing/`, and
  `/socket.io/`. A challenge cannot be solved by a script, so any of those
  would stop.
- [ ] **Skip rule for the security suite.** The rule from GitHub #1889, so the
  suite's own runs pass the managed rules and the rate limit.
  Until it is built, the suite runs from its origin vantage only.
- [ ] **Authenticated origin pulls**, with this zone's own certificate (below),
  turned on **before** the switch at the origin.

### Turning Turnstile on

With Turnstile on, the sign-in form shows Cloudflare's human check under the
password, and **Login** stays greyed out until it is solved. The backend has
Cloudflare confirm the check's token before it looks at the password, and
refuses the sign-in without it. Only the password step is checked: the
two-factor code, SDK and agent calls with a token, pairing and uploads never
see it. It is off unless the site turns it on.

The server itself must reach `challenges.cloudflare.com`. The backend checks
each token there with Cloudflare's siteverify, and when it gets no answer it
refuses every password sign-in with a 503. Users' browsers load the check
from the same host. A server behind an egress allow-list needs that host on
the list ([hosting.md](hosting.md#isolated-and-restricted-sites)).

A sign-in the check refuses still counts against the address's 10 attempts,
but not against the account's 15: someone who solves no check cannot lock an
account out by sending its address with no token. Wrong passwords sent with a
solved check count against both, as they do without Turnstile.

1. In the Cloudflare dashboard, under **Turnstile**, add a widget for the
   site: its hostname, mode **Managed**. Cloudflare gives it a **site key**,
   which is public, and a **secret key**, which is not.
2. On the server, put the secret key where the backend reads it, and the site
   key in `/etc/environment`:

   ```sh
   umask 077
   printf '%s\n' '<secret key>' > "$(mascope path)/.runtime/secrets/turnstile_secret_key.txt"
   echo MASCOPE_TURNSTILE_SITE_KEY=<site key> | sudo tee -a /etc/environment
   export MASCOPE_TURNSTILE_SITE_KEY=<site key>
   mascope prod up --detach
   ```

   The CLI creates `turnstile_secret_key.txt` empty on every server, readable
   by its owner alone, so compose starts without it; writing into it keeps
   that mode. With the site key set and the file still empty, the backend
   refuses every sign-in with a 503 and logs why.

   A reinstall drops `MASCOPE_TURNSTILE_SITE_KEY` from `/etc/environment`
   without a word, as it does `MASCOPE_ORIGIN_PULL` (below), and the sign-in
   form loses its check. After a reinstall, add the line again.
3. Check it from a fresh private window: the sign-in page shows the check, and
   signing in works once it is solved. `GET /api/auth/login/options` answers
   with the site key. The app's Content-Security-Policy allows
   `challenges.cloudflare.com` on every site, so nginx needs no change.

The security suite and the release smoke test (`tooling/smoke-test.sh`) sign
in with a password and cannot solve the check. On a site with Turnstile on, the
security suite reads that from `GET /api/auth/login/options` and reports its
signed-in checks as not assessed, with a check of its own that the login
refuses a sign-in with no token (`tooling/monitoring/README.md`, section 10).
The smoke test stops at
`[smoke] FAIL: login rejected` on a healthy server. Read that failure as the
check doing its job, not as a broken deployment.

**Turning it off.** Remove `MASCOPE_TURNSTILE_SITE_KEY` from
`/etc/environment`, unset it, and bring the stack up again. The secret file can
stay.

### Turning origin pulls on

The origin then answers only a connection that presents a certificate signed by
our own CA. Cloudflare presents it for our zone alone. Cloudflare's shared
origin-pull certificate is not used: every Cloudflare customer's zone presents
that one, so it says only that a request came through Cloudflare, not through
our zone.

1. Make the CA and the zone's origin-pull certificate, on a machine you trust,
   not on the server:

   ```sh
   openssl req -x509 -newkey rsa:4096 -nodes -days 3650 -subj "/CN=Mascope origin pull CA" \
     -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign \
     -keyout origin-pull-ca.key -out origin-pull-ca.pem
   openssl req -newkey rsa:2048 -nodes -subj "/CN=origin pull" \
     -keyout origin-pull.key -out origin-pull.csr
   openssl x509 -req -in origin-pull.csr -CA origin-pull-ca.pem -CAkey origin-pull-ca.key \
     -CAcreateserial -days 825 -out origin-pull.pem
   ```

   The CA must sign the certificate directly: the origin checks one level only.
   Keep `origin-pull-ca.key` offline. Put the certificate's expiry date in the
   calendar.
2. Upload `origin-pull.pem` and `origin-pull.key` to the zone as its
   Authenticated Origin Pulls certificate (zone-level, custom certificate), and
   turn Authenticated Origin Pulls on. Nothing changes yet: the origin does not
   ask for the certificate. The other order would cut the site off.
3. On the server, put the CA certificate, never a key, where the frontend reads
   it, and turn the switch on in `/etc/environment`:

   ```sh
   cp origin-pull-ca.pem "$(mascope path)/.runtime/secrets/origin_pull_ca.pem"
   echo MASCOPE_ORIGIN_PULL=on | sudo tee -a /etc/environment
   export MASCOPE_ORIGIN_PULL=on
   mascope prod up --detach
   docker logs mascope_prod_frontend 2>&1 | grep MASCOPE_ORIGIN_PULL
   ```

   The last command prints `MASCOPE_ORIGIN_PULL=on -> :443 accepts only the
   CDN's origin-pull certificate`. The CLI creates the CA file empty on every
   server, so compose starts without it; with the switch on and the file still
   empty, the frontend refuses to start and says why.

   A reinstall turns origin pulls off without a word. Re-running
   `tooling/ubuntu.sh` as `reinstall` (what it does with no argument) or
   `uninstall` deletes every `MASCOPE` line from `/etc/environment` and writes
   back only `MASCOPE_PATH`. The next boot or update then brings the frontend
   up with origin pulls off, and `:443` answers anyone again. The origin
   vantage probes `:8443`, so it cannot see this. After a reinstall, add the
   line again and re-run step 4's `:443` check (403).
4. Check it. Through the public URL the site works as before. From the host,
   `:443` answers 403 and `:8443` answers 422:

   ```sh
   curl -sk -o /dev/null -w '%{http_code}\n' -X POST -H 'Content-Type: application/json' -d '{}' \
     --resolve <app host>:443:127.0.0.1 https://<app host>/api/auth/login   # 403
   ```

   Then an SDK call with a token, and an upload from a paired agent, through
   the public URL.

**Rotating.** Before `origin-pull.pem` expires, sign a new one with the same CA
and upload it to the zone; the origin needs no change. To replace the CA itself,
put the old and the new CA certificates in `origin_pull_ca.pem`, one after the
other, bring the stack up again, upload the new certificate, then remove the
old CA.

**Turning it off.** Remove `MASCOPE_ORIGIN_PULL` from `/etc/environment`,
unset it, and bring the stack up again; then turn Authenticated Origin Pulls off
in the zone, if at all.

## Monitoring

Beyond the healthchecks.io dead-man's-switch pings (backups, disk monitor), a
small self-hosted stack gives error tracking and external uptime monitoring. It
runs off the Mascope servers - typically on a separate internal machine. See
[`tooling/monitoring/`](../tooling/monitoring/README.md) for the full deploy
runbook (GlitchTip + Uptime Kuma, LAN-only).

### Error reporting to GlitchTip (opt-in)

The backend can forward `WARNING`/`ERROR` log records (with tracebacks and
request context) to a self-hosted [GlitchTip](https://glitchtip.com/) instance,
so you stop grepping log files for problems. It is **off by default** and gated
entirely on one environment variable:

- Unset `MASCOPE_SENTRY_DSN` (the default) - no SDK import, no reporting, zero
  behavior change.
- Set it to a GlitchTip project DSN on the **host** - `docker compose` passes it
  into the backend and file-converter containers, which install a loguru sink
  that reports WARNING+ events.

```sh
# on each Mascope server: append to /etc/environment (read by mascope.service),
# then bring the stack up again so the containers pick it up:
MASCOPE_SENTRY_DSN=http://<public_key>@<monitoring-tailnet-ip>:8000/<project_id>
```

The DSN targets the monitoring box's **tailnet IP** — events travel over
Tailscale (the box's LAN address does not route from the servers, and container
DNS cannot resolve MagicDNS names). One-time per server: the backend container
needs a `tailscale0` masquerade line in the `MASCOPE NAT` block; see the
[monitoring runbook](../tooling/monitoring/README.md) step 7.1.

An event carries the log line, the traceback, and the request it was raised
in: method, URL, query string and headers. It leaves out cookies, request
bodies, the client's address and the signed-in account, and it sends
`[Filtered]` for the value of any header, query parameter or variable whose
name reads as a credential, a client address or a whole request
(`Authorization`, `token`, `password`, `session`, `X-Forwarded-For`,
`X-Real-IP`, `request` and the like). Only Mascope's own frames in the
traceback keep their variables: the web framework's frames hold each request
whole, under names no filter can tell, and are sent without theirs, and so
are the frames of the sign-in, second-factor, token, pairing and Turnstile
code and of the config loader, which hold codes, tokens and secrets under
plain names. What the other Mascope frames hold is filtered inside too: a
value under a key that reads as a credential, a client address or a request,
at any depth of a dict, a list, a JSON string or an object's repr, the
password in a URL, and every IP address, whatever variable holds it. The
client address in the Redis keys of the rate limits is filtered from the
breadcrumbs too. The SDK sends GlitchTip no sessions, profiles or logs, and
spans only when performance tracing is on (below).

Code fed to Python on stdin or typed at its prompt never reports, though it
inherits the DSN in the container: a prod job or an operator's
`docker exec -i <container> python - < script.py` keeps its errors on the
terminal instead of filing them as the server's. Run a script by its path when
its errors should reach GlitchTip.

A short Redis outage files nothing from the web sockets. A Redis restart, a
dropped idle connection or a Redis host name that does not resolve yet while the
stack comes up is logged in the backend's log files as a warning ending in
`(Redis out of reach)`, with no stack, and kept out of GlitchTip: the socket
storage rides it out by retrying once, refusing the call, or letting a key
lapse, and so do socket sign-in, which refuses the socket, and the socket
events, which are dropped. Signing sockets out, at a logout or when an account
is disabled, deleted or has its sessions ended, is tried again: the worker that
could not reach Redis keeps the sign-out, asks Redis every 10 seconds, and signs
the sockets out within 10 seconds of it answering. Taking sockets out of the
rooms of a workspace or dataset their user has lost access to is kept and tried
again the same way. Until then the sockets keep
their rooms; nothing reaches them while Redis is down, but the events that flow
again in those seconds do. A sign-out that Redis cuts off partway, after a
socket's session was cleared but before it left its rooms, is finished for that
socket: the worker keeps the socket itself, not a search for it. An eviction cut
off the same way also drops the account's place in the rooms its sockets had
already left. A worker keeps at most 1,000 such sign-outs; one more is dropped
with an `ERROR` in GlitchTip, "Dropped a sign-out that found Redis out of
reach". What a worker keeps is lost when it stops before Redis is back, which
it reports as a warning in GlitchTip, "Dropped N sign-out(s) that found Redis
out of reach at shutdown", and a worker killed outright reports nothing.

What is lost so is caught up on where the account still shows it. Once an hour
the worker holding each web socket reads the socket's account, and evicts the
socket if the account is disabled, deleted, held at the password or the
two-factor enrolment screen, or has had its sessions ended. It says so in
GlitchTip with a warning, "Socket ... held rooms its session may no longer read;
evicting them at its renewal". That costs one account read per open socket per
hour. A logout leaves its mark in Redis, the record of the session it ended, and
the same hourly check reads that too. Lost access to one workspace or dataset is
not caught up on, as the account itself shows nothing: the sockets keep those
rooms until they reconnect or their token expires (`JWT_EXPIRATION_SECONDS`,
7 days by default).
A socket whose sign-out Redis had cut off partway has lost its session, so
neither its token's expiry nor that check reaches it. It is held to a
rule instead: a web socket with no session holds no rooms. Once an hour the
worker holding each web socket that Redis says has no session looks for rooms
it is still in. A tab on the sign-in screen has none, and is left as it is. A
socket that has some, and still has no session five seconds later, leaves
them and is told it was signed out. So it loses its rooms within the hour. It
says so in GlitchTip with a warning, "Socket ... held N room(s) with no
session; signing it out of them at its renewal". A tab that was in fact
signing in at that moment opens a new connection and signs in again by itself.
python-socketio's own "Cannot receive from redis... retrying" and "Cannot
publish to redis... retrying" lines are logged at `INFO`; its other errors, such
as "giving up" on a publish, still reach GlitchTip. A request that names a web socket
session the worker does not hold, python-engineio's "Invalid session ..." line,
is logged as a warning without the session's id, and every worker's such
warnings group into one GlitchTip issue. Only a client that polls sends a
session in its requests; the app and the file converter connect by websocket
alone. A Redis that stays down is
reported by each backend worker's web socket heartbeat, which writes to Redis
every 10 seconds: once 6 heartbeats in a row have failed, about a minute, or two
when Redis hangs rather than refuses connections, the worker files one warning,
"Redis has been out of reach for ...", and when a heartbeat succeeds again one
more, "Redis is back after ... out of reach". Nothing repeats while the outage
lasts, and every worker's warnings group into one GlitchTip issue each. The
heartbeat runs only on a worker a web socket has connected to since it started,
which any open browser tab does. A wrong Redis password, and any other failure
of the socket storage, is still an `ERROR` with its stack.

The login rate limits and MFA do file an error during a Redis outage, even a
short one, because a limit that is off is worth knowing about. A rate limit
that cannot reach Redis lets the request through, and its error says
"... failed open (Redis out of reach)"; the MFA step-up check refuses the
action, "... failed closed, refusing the action (Redis out of reach)". These
errors have no stack. Any other failure of theirs keeps its stack.

**Web sessions are refused while Redis is down.** A logout records the session
it ended in Redis, until the session would have expired, and every request with
a session cookie asks for that record. When Redis does not answer, the request
gets a 503, "Your session cannot be checked right now", and the log says "Web
session check failed; failed closed, refusing the request". That is an error in
GlitchTip like the others here; the 503 itself is logged as information only.
Signing out answers 503 too, and signs nobody out. Browsers keep their cookie
and work again as soon as Redis answers; a page opened or reloaded meanwhile
asks again every five seconds until then. A Redis that hangs, instead of
refusing the connection, holds each web request for about ten seconds before its
503, without a database connection. Requests with an access token are served
throughout: the File Agent, the other instrument agents and the SDK. The record
lives in Redis alone, so emptying Redis makes cookies copied before a logout
work again until they expire; to end them, sign the account out everywhere or
change its password.

Backend images ship `sentry-sdk` (the runtime's `[sentry]` extra) since
2026-07, so there is nothing to install per server; the DSN alone toggles
reporting. The event `environment` is the runtime mode and `release` follows
`MASCOPE_VERSION` when set, so events group by deployment. Full setup -
creating the project, copying the DSN, and the Uptime Kuma monitors - is in the
[monitoring runbook](../tooling/monitoring/README.md).

### Performance tracing (opt-in, needs the DSN)

With the DSN set, `MASCOPE_SENTRY_TRACES_RATE` additionally samples that
fraction of backend requests as transactions, giving per-endpoint latency and
a slowest-transactions list under GlitchTip's **Performance** tab - the
cheapest answer to "which API got slow after the release". It needs
GlitchTip 7.0 or later on the monitoring box: the backend sends the sampled
requests as streamed spans, which GlitchTip 6 accepts and drops, so its
**Performance** tab stays empty.

```sh
# next to the DSN in /etc/environment; 0.1 = trace 10% of requests
MASCOPE_SENTRY_TRACES_RATE=0.1
```

Unset or `0` (the default) keeps the errors-only behavior and starts no
spans at all; values outside `[0, 1]` log a warning and keep tracing off.
Start low (`0.05`-`0.1`) and watch GlitchTip's Postgres growth on the
monitoring box before raising it - transactions are far more numerous than
errors.

## Feature settings

### Peak assignment

**Peak assignment** (assign a chemical composition to every peak - see
[the user docs](user/how-it-works/peak-assignment.md)) ships **off**; a
deployment switches it on as described under [Turning peak assignment on or
off](#turning-peak-assignment-on-or-off). What it costs a server once on is a
database-stage assignment of every newly processed sample, folded into its
batch's ledger: some extra processing time, and **about 200 bytes of database
per detected peak** - one batch-ledger member row - so roughly 0.4-1.6 MB for a
typical sample of 2,000-8,000 peaks. That is permanent, in the database's
volume, and grows with everything you acquire; on most instruments it is a
fraction of the raw data the sample itself brings. Targeted matching is
unaffected - assignment is an addition, not a replacement - and samples
processed before it was switched on are not assigned retroactively; use
*Assign batch* on their batch for those.

An **explicit** assignment run - *Assign sample* on a sample, or an import from
an external engine - writes a per-sample ledger as well: one row per detected
peak, about 0.8 KB each, with the per-peak alternatives, error figures and
provenance the batch ledger does not keep. Those runs are what the retention
pass described under [Reclaiming assignment runs](#reclaiming-assignment-runs)
bounds: it keeps the newest few per sample and engine and drops the rest. The
batch ledger's member rows are replaced when a sample is re-folded, never
accumulated, and the pass does not touch them. Size the database for the
members you keep plus the runs people ask for - see [Disk space](#disk-space).

Three `[meta]` settings shape the ingest-time cost without switching the
feature off - the views, on-demand runs and imports keep working either way:

```toml
[meta]
peak_assignment_on_ingest = false          # assign on demand only (default true)
peak_assignment_ingest_max_peaks = 20000   # skip denser samples at ingest (default 100000; 0 = no ceiling)
peak_assignment_ingest_ledger = "sample"   # write a per-sample run at ingest as well (default "batch")
```

`peak_assignment_on_ingest = false` is for a deployment that wants nothing
assigned unasked: samples are assigned when someone launches a run on them or
computes their batch's peaks. The ceiling guards against a pathological
acquisition: a sample with hundreds of thousands of peaks is skipped at
ingest, logged, and left for an explicit run.

Under the default, `"batch"`, an ingested sample is assigned from its known
compounds and folded straight into its batch's ledger, with no per-sample run
written. It is judged exactly as an assignment run of the sample without the
untargeted search judges it: the same tiering rules, the same identification
level, and a labelled reagent's lines read at the purity of the sample's
ionization setup. So the batch ledger shows each of its peaks at the tier such
a run gives.

`peak_assignment_ingest_ledger = "sample"` restores the behaviour releases
before the batch-primary ledger had: every ingested sample also gets a
per-sample run, about a kilobyte per detected peak, most of it placeholder
rows for peaks nothing assigned - on a high-throughput instrument tens of
gigabytes a month. It buys the inspector's per-peak alternatives and error
figures and hand curation on every sample without an explicit run. All three
take effect on the next stack restart.

#### Samples assigned before the one measurement model

Releases after 1.16.1 record one measurement model per assignment run: the
centre and width its rows are scored and capped at. A run from 1.16.1 or
earlier kept two: the centre and width it scored at, and a separate
calibration its mass gate capped at. The batch's untargeted search, the
search step of *Assign batch*, reads such a run at the first alone. Where its
known compounds matched too few library ions to measure the sample (a TOF
sample with a thin library is the usual case), that model is not the
sample's own, so the search caps none of its rows off calibration and gives
them no mass z. The old release capped them at the run's calibration.

So after the upgrade, assign such a sample again with *Assign sample* before
its batch is searched. *Assign batch* alone does not do it: the search reads
the sample's latest per-sample run, and a batch pass writes none. In
`mascope prod db cli`, this lists the samples whose latest assignment run is
of this kind, with their batch:

```sql
SELECT s.sample_batch_id, s.sample_item_id, s.sample_item_name
FROM sample_item s
JOIN LATERAL (
  SELECT r.config
  FROM peak_assignment_run r
  WHERE r.sample_item_id = s.sample_item_id
    AND r.status = 'completed' AND r.engine = 'mascope' AND r.decoy IS NULL
  ORDER BY r.peak_assignment_run_utc_created DESC
  LIMIT 1
) latest ON true
WHERE latest.config -> 'measurement_model' IS NULL
  AND latest.config -> 'pattern_scoring' IS NOT NULL
  AND (latest.config -> 'pattern_scoring' ->> 'mu_source' IS DISTINCT FROM 'fitted'
       OR latest.config -> 'pattern_scoring' ->> 'sigma_source' IS DISTINCT FROM 'fitted')
ORDER BY 1, 3;
```

An empty answer means nothing needs doing. A server that never had peak
assignment switched on has no such runs.

#### Turning peak assignment on or off

Set it in the env's config toml (see [Where a deployment's settings
live](#where-a-deployments-settings-live)):

```toml
[meta]
peak_assignment = true
```

and restart the stack (`mascope prod up`). Samples are assigned at ingest from
then on, the write routes accept work, and the assignment views appear in the
UI. Setting it back to `false` and restarting reverses all three.

There is also a `MASCOPE_PEAK_ASSIGNMENT` environment variable, but it is a
**development knob, not an operator switch**: it is read by the backend only,
and it is not forwarded into the backend container by the production compose
file. Setting it does not move the web app, which reads the `[meta]` value - so
on a stack it would at best leave the assignment views on screen over write
routes answering 403. Use the toml.

!!! note "One switch, both halves - no image rebuild"

    Both the backend and the web app read this value at **start**, from the same
    place: `mascope prod up` hands the frontend container the runtime config it
    resolved, and the container publishes it to the browser
    (`/runtime-config.js`). A restart is therefore the whole procedure, on
    published images as much as on a source build.

    Older releases baked the flag into the frontend bundle at image build time.
    That made switching it off a two-step affair - and worse, it meant a
    deployment whose config layers are its own (`mascope init`, no source
    checkout) could run an image built against *different* config than its
    backend, showing assignment views whose *Assign peaks* button answered 403.
    If you are on such a release, upgrading is what fixes it; there is nothing
    to reconcile by hand afterwards.

A server with it off is unaffected by the feature: samples process as they did
before it landed, the UI shows no assignment views, and the
`/api/peak-assignments` write routes refuse to launch runs (403; the read
routes stay open, so ledgers written while it was on remain visible).

#### What a start seeds

Every backend start creates, before the server listens, the ionization
mechanisms the engine's chemistry needs - the mechanisms the shipped ionization
modes declare and every secondary channel an assignment profile can open,
nineteen in all - then the eleven shipped modes, and then the calibrant and
diagnostic collections of the seven among them that have a reagent of their
own. Each mechanism is built with the target ions of every compound already in
the library, so a fresh server searches under the same chemistry as any other
from its first run. A mechanism the deployment already holds under that
notation, in either spelling, is adopted as it is; the shipped modes arrive
with no token and are left out of the ionization listing until a deployment
adopts one; a second start changes nothing.

The shipped collections are read off the reagent-ion library. Nitrate,
15N-nitrate, bromide, iodide, uronium and the two charge-transfer (EASY-IC)
chemistries each get a calibrant collection, the reagent ion and its own
clusters (`[Br]-`, `[Br2]-` and `[Br3]-` for bromide; the fluoranthene ion of
an Orbitrap's EASY-IC beam for charge transfer), and a diagnostic collection,
every ion the reagent makes on its own. Protonation, deprotonation and the
ammonium chemistries have no reagent there and get none. The charge-transfer
chemistries are an Orbitrap's EASY-IC source, not an APi-TOF's ambient ions
with no reagent: their one calibrant is the source's lock mass, which a TOF
fit cannot use. A cluster series gives a TOF fit the three points it needs to
run and none to spare, all at the low end of the range: the series ends at
m/z 188 for nitrate and 381 for iodide. Uronium's calibrants carry a second
tier behind the urea series, for a window that starts above it: the compounds
of the shipped `cyclic-siloxanes` and `caprolactam` reference lists, which a
uronium source's background carries. A file is fitted on the ones it holds,
and one holding none of the calibrants still fails its calibration. A mode
whose files reach well above the series, or whose spectra do not show every
cluster, is better served by a calibrant collection of the deployment's own. The collections are global,
named after their chemistry (*Bromide, negative calibrants*, *Bromide,
negative reagent ions*) under fixed ids (`sysBromideCal`, `sysBromideDia`),
and a start points each shipped mode at its own only where the mode points at
no collection, so a deployment that points a shipped mode at a collection of
its own keeps it. A shipped mode that files were already processed under takes
them as its next version, as an edit of the mode would: those files keep the
version their results came from until they are processed again, and their
batches are not flagged. A deployment may also edit a shipped collection: each
start compares a shipped collection with what releases of Mascope seeded it
with, brings one that still holds that up to date, flagging the batches it
serves as an edit would (*recalibrate* for the batches whose files a mode
calibrates on it, *rematch* for the rest), and leaves an edited one as it is. The
start's log line `System target collections: ...` counts both and names the
edited ones. A deleted one comes back at the next start, as a deleted shipped
mechanism does; to stop a mode using it, point the mode at another collection.

A release may also change the mechanisms a shipped mode declares, which no
deployment can: *Uronium, positive* gained `[M+NH4]+` in this one. A start
brings a shipped mode still declaring what an earlier release defined it with
onto the current mechanisms: in place while no file is processed under it,
else as its next version, with the method bindings following it, as an edit
would. Files processed before keep the version their results came from until
they are processed again. The new version alone flags no batch, but this
release also brings the *Uronium, positive calibrants* collection up to date,
so the first start after the upgrade flags every batch holding Uronium,
positive files *recalibrate*, unless the mode was pointed at a calibration
collection of the deployment's own: their calibration was made on the old
collection, and processing them again calibrates and matches them anew. The start's log
line `System ionization modes: ...` counts the modes brought onto their
chemistry's mechanisms; a shipped mode declaring mechanisms no release gave it
is left as it is and logged as a warning.

Earlier releases shipped the two charge-transfer modes as *Ambient,
negative* and *Ambient, positive*. A start renames a shipped mode still under
the name an earlier release gave it, in place, under the same id. It leaves
the old name where another mode already holds the new one, or where
acquisition batches are named for either, since a mode's daily batch is found
by its name; the start logs a warning naming the mode then.

The first start on a large library is the slow one: about 6.5 s per missing
mechanism against a 1,466-compound library, 85 s for thirteen. The backend's
compose healthcheck allows a start 300 s for this (`start_period`); a
healthcheck of your own in front of the backend has to allow the same, or it
marks a slow first start unhealthy. It should also ask the same route as the
compose healthcheck, `GET /ready` on the backend's port 8090, and count only
a 200 as up: that route answers once the backend listens, and only while it
reaches Postgres and Redis ([Health at a glance](#health-at-a-glance)). Ask it
from inside the stack's network; nginx does not pass it on. A shipped mechanism cannot be deleted: the
settings show a lock, and the delete route refuses it as it refuses a shipped
mode.

#### Mechanism notation

An ionization mechanism is written in the standard adduct form, the ion's
charge at the end: `[M-H]-`, `[M+Br]-`, `[M+NH4]+`, `[M]+.`, `[M-H]+`, a
labelled moiety kept as it is (`[M+^NO3]-`). Rows stored in the older
`<operation><moiety><charge>` form (`-H+` for deprotonation, `+Br-`) were
rewritten in the standard form by a data migration (alembic `5193d1e942e0`,
whose downgrade is the inverse) when the release that shipped the notation was
applied, so there is no operator step; the mode editor, the exports and the SDK
show the standard form. The old form is still accepted on input and converted.
**The 2.0 release refuses it on input**: a client, a script or a list of your
own that still writes `-H+` has to write `[M-H]-` before the update to 2.0.

Beside the string, each mechanism row holds the same mechanism as a structured
row: `operation` (`add` or `remove`), `species` (the formula, empty for the
electron), `species_charge`, `multimer_n` (2 for `[2M+H]+`), `neutral_loss`
(`H2O` for `[M+H-H2O]+`) and an optional `name`. The string decides: the
backend writes the row from it whenever it is set, and the API reports the
row with the ion's charge and mass shift derived from it. The migration that
added the columns (alembic `c39f8f2c0b3b`) fills them by reading every stored
string, and **stops the upgrade on a row that reads in neither notation**,
listing each such row by id and text and writing nothing. Such a row is a
free-text label an older validator let through (the notation migration left
it in place and logged it). Correct it to a mechanism, or delete it, then
apply the update again:

```sql
UPDATE ionization_mechanism SET ionization_mechanism = '[M+H]+'
  WHERE ionization_mechanism_id = '<id>';
-- or, when nothing should keep it:
DELETE FROM ionization_mechanism WHERE ionization_mechanism_id = '<id>';
```

Deleting a mechanism deletes its target ions with it. Peak assignment and the
composition search read every mechanism that reads in a notation, a multimer,
a charge above one and a neutral loss among them. A mechanism that only
removes and names one H among other terms (`[M-H-H2O]-`, `[M-CO2-H]-`) is read
as the proton removed and the rest lost: its row holds `species` H and the
rest as `neutral_loss`, its string and legacy spelling stay as they were, and
an upgrade from 1.16 writes that row by the migration above. A row written
earlier by a development build keeps `species` `(H)H2O` until its string is
set again; both rows give the same mass shift and the same legacy spelling.

#### Batches that had samples deleted before the update

A release before the fix for deleting a sample (mascope#2034) left the batch
peaks that sample sat on as they were: they kept counting it, and one it
alone had stayed in the ledger with no members. Nothing is repaired on its
own after the update. A batch is put right the next time its ledger is
rebuilt: **Re-assign from scratch** on the batch (the API's `fold: always`),
or an *Assign batch* pass that folds its samples first. A plain pass that
skips the fold, because `needs_fold` finds no reason, repairs nothing. The
rebuild counts again every batch peak whose count is wrong, and removes those
left with no members. No script or migration is needed.

#### Samples put into another batch by an API edit before the update

A release before this one let an edit of a sample through the API
(`PATCH /api/sample/items/{id}`, the SDK's `samples.update`) set another
batch. It changed only the sample's batch: the sample's members stayed on
the batch peaks of the batch it left, which kept counting it. The edit is
refused now: a sample is moved with **Cut sample** and **Paste sample** in
the app, or with `samples.move`. A sample moved by such an edit is counted
in the batch it left until that batch's ledger is rebuilt, as above. The
rebuild takes out the members of every sample that is now in another batch,
and counts those batch peaks again.

### Reclaiming assignment runs

Each assignment run writes **one row per observed peak** of its sample -
including peaks it could not assign, because the ledger is deliberately
complete - and re-assigning a sample adds a whole new run beside the old one,
so on a server where assignment is re-run routinely `peak_assignment` grows
without bound.

That re-run growth is all the pass below bounds. A sample's ingest run is its
only run until someone re-assigns it, and one run per sample is never
superseded, so the baseline ledger described under
[Peak assignment](#peak-assignment) stays whatever was acquired. Batch-peak
occurrences (`batch_peak_occurrence`, one per peak per sample for the latest
run) are bounded the same way - replaced when a sample is re-folded, never
accumulated - and the prune does not touch them either: a pruned run leaves
its occurrences in place with their assignment link set to NULL.

A deployment provisioned by `tooling/ubuntu.sh` handles this automatically:
`mascope-assignment-prune.timer` runs a retention pass nightly at 03:30 and is
**enabled by default**. Each pass keeps the newest few completed runs per
sample *and engine* (so a result can still be compared against the one it
replaced) and drops the rest, plus failed runs past a short grace period;
deleting a run cascades to its rows. It deletes only superseded derived data -
assignments are recomputable by re-running assignment - and it runs whether or
not the `peak_assignment` flag is enabled, since ledgers written before opting
out still age out and an empty table costs one cheap query. Tune the policy in
`/etc/mascope/prune.env` with `MASCOPE_PRUNE_KEEP_PER_SAMPLE` (default 2),
`MASCOPE_PRUNE_KEEP_PER_SAMPLE_TOTAL` (default 12),
`MASCOPE_PRUNE_KEEP_FAILED_HOURS` (default 24),
`MASCOPE_PRUNE_KEEP_RUNNING_HOURS` (default 72, minimum 12 so runs that may
still be executing cannot be pruned out from under a worker) and
`MASCOPE_PRUNE_KEEP_IMPORTING_HOURS` (default 24, minimum 1); disable it
entirely with `sudo systemctl disable --now mascope-assignment-prune.timer`.
A value **below** one of those minimums is rejected rather than raised to it:
the pass exits non-zero and prunes nothing that night, so check
`journalctl -u mascope-assignment-prune.service` after changing one. Leaving a
variable unset, or setting it to something that is not an integer, uses the
default. The unit also shows **failed** on a night when Docker does not answer
or no database is configured: its database script command exits 1 then,
where it used to exit 0 with nothing pruned. The journal names the cause.

The keep-newest budget counts **per sample and engine**, which matters on a
server where assignment runs are also published from an external engine rather
than only computed in the app: on a shared budget a few republished imports
would evict every in-app run for that sample, ledger rows cascading with them.
Each engine ages out of its own quota instead.

That split needs an outer bound, because the engine name comes from the
importing client: one that names itself per build or per release would mint a
fresh quota on every import and grow the table without limit, defeating the
pass. `MASCOPE_PRUNE_KEEP_PER_SAMPLE_TOTAL` caps how many completed runs a
sample keeps across all engines. The in-app engine is exempt from that cap -
otherwise a burst of imports would fill it and start evicting exactly the
history the per-engine quota exists to protect - so a sample keeps at most the
total plus the in-app engine's own quota. A decoy run (the in-app engine
re-run with the sample's chemistry made wrong on purpose, to bound its false
assignments; `docs/user/how-it-works/peak-assignment.md`, *Decoy runs*) is
stamped with the in-app engine too, but is no part of that history: each of a
sample's decoy arms ages out of a quota of its own, so its decoys never evict
the run they are decoys of, and they count against the total as an import's
runs do.
`MASCOPE_PRUNE_KEEP_IMPORTING_HOURS` covers a different case - an import that
was started and never finished. Such a run holds staged rows *and* blocks new
assignment work on its sample, so it is reclaimed on its own, shorter grace; a
client that still knows the run id can also delete it outright instead of
waiting for the nightly pass.

The same pass can always be run by hand, e.g. ahead of schedule when the disk
monitor flags growth:

```sh
MASCOPE_PRUNE_DRY_RUN=1 mascope prod db script run prune_peak_assignment_runs
mascope prod db script run prune_peak_assignment_runs
```

The dry run reports what it would delete and changes nothing.

Deleting rows returns space to Postgres for reuse but not to the filesystem;
`VACUUM FULL peak_assignment` (or `pg_repack`) afterwards does that, and takes
an exclusive lock while it runs.

**Interrupted runs.** An assignment run that a backend stop interrupts - a
restart, an update, a crash - cannot finish or fail itself. At its next start
the backend marks every run still in a state a server task owns as `failed`,
with the error "Interrupted: the server restarted while this run was in
progress.", so the run no longer holds its sample against new work; re-run the
assignment. A batch run (a pass of **Assign batch**, a rebuild, a search, an
import of an external engine's batch result) is reset the same way, and so is
a batch stage a pass left running, so its batch takes a new pass again. The
same holds for a run or a stage that fails while Postgres refuses connections
("too many clients already"): the backend retries recording its end for about
a minute, and one whose end it still cannot write stays running until that
next start; the backend log then has an error saying so. A sample's
assignment import that a client started and did not finish is not a server
task and is left to `MASCOPE_PRUNE_KEEP_IMPORTING_HOURS` above.
On a database not yet migrated to the release's head the step warns and the
server starts anyway.

### The composite cut

**The composite cut** (`composite_scan_streams` in the server's `[backend]`
config) detects the peaks of a file whose acquisition method measures more
than one m/z range in a polarity per range, and stitches the ranges into one
spectrum per polarity: each m/z is read from the range that owns it, averaged
over that range's own scans, so an ion a short range measures no longer reads
low for being divided by every range's scans. The 1.11.0 and 1.12.0 release
notes describe it, and [the design note](dev/ingest_routing_and_splitting.md)
(section 4.5) the design. It is **on** by default from 1.14.0; from 1.11.0 to
1.13.0 it shipped off, and two sites ran it as canaries. A site that has to
keep pooling - to keep new files comparable with a pooled history it will not
re-process - turns it off in the `[backend]` section of its env's
`prod.mascope.toml`:

```toml
[backend]
composite_scan_streams = false
```

The backend and the file converter read the setting when they start, so after
changing it restart both:

```sh
mascope prod restart backend
mascope prod restart file_converter
```

Switching it on changes only files converted from then on, and upgrading to a
release where it is on by default is switching it on: a site whose methods
measure several ranges in a polarity starts stitching their new files at the
upgrade, while its older files of those methods stay pooled until they are
re-processed (below). Whether a file's
peaks are detected per range is decided at its first conversion and recorded
with the file, and every later rebuild of its peak store goes by that record;
a file converted pooled stays pooled. The one run that decides again is a
**re-process** - *Re-process* in Raw files, or `POST /api/sample/files/reprocess`
from a signed-in web session (the route does not accept API tokens yet) - which
detects the file's peaks under the setting as it is at that moment, then
calibrates and matches as a first processing does. With the setting off, a
re-process leaves a pooled file alone.

#### Re-processing a site's older files under the cut

Done on both canary sites in October 2026, with the site acquiring throughout.
What to expect and how to pace it:

- **Which files.** The files acquired before the switch whose method measures
  several ranges in a polarity. The scan-stream census in each file's `.props`
  says which; by the database, they are the files of the methods whose files
  since the switch carry a composite stream row (`acquisition_stream` with no
  `signature_key`) that have no such row themselves. Files parked without a
  chemistry have no samples to re-process and are left as they are until a
  chemistry binds them; a re-process then stitches them too.
- **Batch size and pace.** 25 files per re-process, one batch at a time, the
  next only once every file of the last has reached a terminal status (`done`,
  `calibration_failed`, `failed` or `needs_chemistry`) with a processing time
  after the submission. Inside a batch each file took 2.5 to 3 s on a 32-core
  server - the detection per range, the calibration and the matching - so a
  batch is about a minute; with a minute's pause between batches, 7,300 files
  took ten hours. Hold while the site's own ingest has more than about twenty
  fresh files still processing; at 80 to 110 files an hour the live ingest
  never queued behind the re-processing, and the load stayed under 1.
- **What to watch.** Every file of a batch ends `done` and carries a composite
  stream row; the fresh files keep ending `done`; error tracking shows only
  the drift warning a drifting instrument raises anyway, at most once a day
  per instrument and threshold, so that count stays flat however many files
  are re-processed (each file's drift is in the logs at INFO). A re-process
  takes no database dump, so the backups directory is untouched. Keep a list of what
  was submitted, so an interrupted run resumes where it stopped rather than
  re-submitting.
- **What it changes.** A pooled file becomes stitched: one reading of each
  m/z from the range that owns it, averaged over that range's scans, so ions a
  short range measures read higher than they did, and a batch mixing
  re-processed and untouched files shows a step at the boundary until every
  file is done. A file already stitched by 1.11.0 gains, when re-processed
  under 1.12.0, a calibration factor per range and the overlap readings in its
  processing detail.

### Method bindings

**A method binding** records which chemistry an acquisition method has been
seen running - keyed on the instrument, the method file's name and the scan
signature of the method's MS1 streams - so that a later file of the same method
can be bound to its ionization mode without a token in its name. Every file
bound by its acquisition record, a person's choice or a filename token teaches
its method's binding; [the design note](dev/ingest_routing_and_splitting.md)
(section 5.3) has the rules. What a deployment does with the bindings is
`method_binding` in the `[backend]` section of the env's config toml:

```toml
[backend]
method_binding = "shadow"   # "shadow" (the default), "route" or "off"
```

- `"shadow"` learns a binding from every file that routes on a stronger rung
  and routes nothing on what it learned.
- `"route"` also binds a file **no token names** to the chemistry its method
  has been seen running, instead of parking it as *Needs a chemistry*. It sits
  below the filename token, so a file a token names is bound exactly as before.
  A method seen running two chemistries is skipped rather than guessed at, and
  so is a method whose name is a constant the instrument reports for every
  acquisition (some TOF configurations), which is keyed on the signature class
  alone and yields to a token. What it gains is concentrated at the sites whose
  file names carry no token: switch it on there first and watch the parked
  count.
- `"off"` records nothing.

It takes effect on restart (`mascope prod up`) and applies to files converted
from then on. With the rung on, re-processing a parked file from Raw files asks
its method too, so the files that waited for a chemistry are picked up once one
file of their method has been given one.

**Prime the table from history.** Bindings are learned as files arrive, so a
server that installs the feature knows nothing of the methods it has routed
for years until the backfill reads them. Two scripts, in this order:

```sh
DRY_RUN=1 mascope prod db script run backfill_scan_stream_census   # what it would do
mascope prod db script run backfill_scan_stream_census             # again, until nothing is left
DRY_RUN=1 mascope prod db script run backfill_method_bindings
mascope prod db script run backfill_method_bindings
```

- `backfill_scan_stream_census` records, in the files converted before the
  census existed, the scan-stream census the signature class comes from,
  reading it off the raw data kept beside each converted sample. Orbitrap files
  only: a TOF acquisition is one stream and has nothing to fill in. Reading a
  raw file per census is slow, so a run is bounded and resumable:
  `CENSUS_LIMIT` caps how many files one run reads (run it again until it
  reports nothing left to do), a file whose census could not be read is
  remembered and passed over on the next run, and `CENSUS_RETRY=1` tries those
  again once the cause is dealt with. A file without a census is skipped by
  the binding backfill, not guessed at, so on a server with Orbitrap history
  this one runs first or the next learns nothing from that history.
- `backfill_method_bindings` folds every acquisition sample auto-processing
  made into the table. It merges with what live learning has written, so
  running it twice changes nothing, and the mode a binding points at is the
  newest one its method's files bound to.

Both take the pre-script database dump the runner makes for any script that
writes.

**Read what the bindings would do** before and after a change to the switch:

```sh
mascope prod db script run report_method_binding_disagreements
BINDING_REPORT_FILES=100000 mascope prod db script run report_method_binding_disagreements
```

For every binding it says what the newest files of that method bind to by
their token today and what they would bind to by their method - asked of every
file read, including the ones a token names, which production never asks -
plus the files `route` would bind and `shadow` parks, the keys a guard holds
back and why, the keys following a change of mode that has not landed, and the
files whose name matches two chemistries, which park whatever the bindings say.
Both answers come from the code the pipeline runs. It writes nothing, so no
dump is taken before it. `BINDING_REPORT_FILES` caps the files one run walks
(20,000 by default, newest acquisition first) and `BINDING_REPORT_PER_KEY` how
many of them each binding is compared on (200).

**Where the composite cut is on**, `report_stitch_overlaps` reads what the
scan ranges of stitched files record where two of them overlap: per layout and
per overlap, which range owns it today, how many ions the two share and how the
second reads them against the first (the ratio and the m/z offset), how many
peaks each range holds in the overlap that the other does not, and the ions the
two ranges do not measure alike. It decides nothing - a ratio far from one can
be the layout's window factor or chemistry inside the instrument - and writes
nothing. `STITCH_REPORT_FILES` caps the raw Orbitrap files one run walks
(5,000, newest first).

```sh
mascope prod db script run report_stitch_overlaps
```

### Calibration quality gate

What happens to a sample whose m/z calibration falls below the quality bar is
`calibration_quality_gate` in the `[backend]` section of the env's config
toml:

```toml
[backend]
calibration_quality_gate = "warn"   # "warn" (the default) or "enforce"
```

`"warn"` marks such a calibration with an amber badge and its reasons, and
still matches and assigns the sample. `"enforce"` leaves the sample out of
matching and peak assignment until it is recalibrated or an operator accepts
the fit in the calibration dialog.
[How it works: calibration](user/how-it-works/calibration.md#verification)
describes both. Run on `"warn"` first, fix the calibration collections the
badges point at, then switch. It takes effect on restart (`mascope prod up`),
for calibrations from then on: a stored calibration keeps the verdict it was
given.

### Chemistry detection

Chemistry detection reads which chemistry each MS1 polarity's spectrum names
by its reagent ions, as a file is bound to an ionization mode or parked. It is
`chemistry_detection` in the `[backend]` section of the env's config toml:

```toml
[backend]
chemistry_detection = "audit"   # "audit" (the default) or "off"
```

`"audit"` stores the detector's call on the file, beside the rung and mode that
bound it, and binds nothing: no file is routed, calibrated or matched any
differently. `"off"` stores nothing. The audit reads the polarity's peak list
once more per file, a fraction of a second. Its calls are how the detector is
measured against the bindings before it may ever bind a file itself
([the design note](dev/ingest_routing_and_splitting.md), section 5.4). It
takes effect on restart, for files bound from then on. Each stored call names
the rules version that made it. Version 3 calls nitrate on a TOF only where
its reagent ions reach an area of 100, which holds the air's own nitrate in an
ambient-ion spectrum off. Version 4 lets the reagent ions' disagreement
widen the window they are claimed in by at most that window: 20 ppm on a TOF
and 5 ppm on an Orbitrap, so 40 and 10 at the most. Read again on production,
it changed no call, so a version 3 call and a version 4 call mean the same. A
call stored under an earlier version is not re-read.

### Axis fingerprint

The axis fingerprint of a raw Orbitrap file is the m/z offset its mass
calibration stored in each frequency band of the Orbitrap axis, read back
from the stored profile ([How it works:
calibration](user/how-it-works/calibration.md#the-orbitrap-axis-fingerprint),
and [the SDK](user/sdk/index.md#the-axis-fingerprint-of-an-orbitrap-file)
that serves it). It is `axis_fingerprint` in the `[backend]` section of the
env's config toml:

```toml
[backend]
axis_fingerprint = "ingest"   # "ingest" (the default) or "off"
```

`"ingest"` computes it as each file is converted and stores it in the file's
`.props`, adding about a second to the conversion. `"off"` stores `{}` in its
place. It is a measurement for clients that correct the axis themselves:
nothing in Mascope's own processing reads it and no m/z is altered by it, so
switching it off changes no result. It takes effect on a restart of the file
converter, for the files converted from then on. Switching it back on does not
compute it for the files converted while it was off.

A file converted before fingerprints existed, or while the setting was
`"off"`, has none, and the API answers `missing` for it: the server never
computes one on request. Compute them from the raw files the server keeps:

```sh
DRY_RUN=1 mascope prod db script run backfill_axis_fingerprint   # what it would do
mascope prod db script run backfill_axis_fingerprint             # again, until nothing is left
```

Nothing is converted again and no sample changes.
`AXF_LIMIT=<n>` caps how many files one run reads, and `AXF_RETRY=1` tries
again the files an earlier run could not read.

### The MS2 store

A raw Orbitrap file that holds fragmentation scans gets an MS2 store when it
is converted: its MS2 scans read once, which the MS2 routes read instead of
the raw file. A file converted before the store existed has none, and its
MS2 routes go on opening the raw file on every request. **After updating to
the release that adds the store** (its changelog: "A file's MS2 scans are
read once, when it is converted, and kept"), write the stores of the files
already there:

```sh
mascope prod db script run backfill_ms2_store                     # count only
MS2_STORE_MODE=run mascope prod db script run backfill_ms2_store  # write; again until nothing is left
```

- The count reads only each file's `.props` and writes nothing. Per
  instrument it says how many files hold fragmentation scans and no store,
  how many already have one, and how many hold **no scan-stream census**.
- It also fills the **group inventory**, the `ms2_group` table that lists
  each file's MS2 groups. The samples listing counts them
  (`ms2_group_count`), and a batch's groups are one request
  (`GET /api/sample/batches/{id}/ms2/groups`). A store it writes is listed
  at once. A file whose store was written before the release that adds the
  inventory is counted as one "whose groups the inventory does not list",
  and a run lists it from its store alone, opening no raw file. Until then
  such a file's samples count 0 groups.
- A file with no census is left alone: nothing says whether it holds
  fragmentation scans without opening it. Run `backfill_scan_stream_census`
  (under [Method bindings](#method-bindings)) first, then this again.
- A run reads one raw file at a time and rests `MS2_STORE_PAUSE` seconds
  (default 1) after each, so the server keeps serving. It logs each file's
  groups as it writes them.
- **A file that is being converted is left.** A run takes each file's
  processing claim while it writes its store, as **Re-process** and the
  pipeline do, and the file shows as queued meanwhile. A file that is being
  converted, processed or rebuilt is claimed already: the run leaves it,
  names it in the log, counts it at the end, and the next run writes it.
- It can be stopped at any time: a file whose store is written is not read
  again. Stopped with one SIGINT, it finishes the file under way first. A run
  that is killed leaves that file queued: the next start of the backend marks
  it failed. `MS2_STORE_LIMIT` caps how many files one run reads.
- A file whose store could not be written is remembered and passed over;
  `MS2_STORE_RETRY=1` tries those again once the cause is dealt with. Its MS2
  routes read the raw file meanwhile, as before.
- Besides the stores in the filestore it writes only the group inventory's
  rows, which a run writes again from the stores, so `--skip-backup` loses
  nothing.
- A store of another version than the release reads is not read, and the
  backfill counts its file as one to write. A release that changes the
  version says so in its changelog: run the backfill again after it. Until
  then those files' MS2 routes read the raw file, as before. Version 3
  records each group's located precursor, which the group inventory lists
  and `GET /api/samples/{id}/ms2/window` serves: until a file's store is
  written again, its groups list none. Version 4 holds the scans the reader
  selects since it leaves out a first scan far above the rest of its own
  experiment (*Peak stores a file has outgrown*, below).
- A store also caches the readings `GET /api/samples/{id}/ms2/readings`
  makes of its groups, in its `readings/` group: the newest 64 per file,
  written on request under the store's lock. It is no part of the layout and
  needs no backfill: a store written again starts with none, and removing
  `readings/` only makes the next requests read again.

### Peak stores a file has outgrown

A raw Orbitrap file's peak store keeps the scans it was built on, while the
reader selects a file's scans anew on every read. The rule that leaves a
file's first scan out as an outlier is one of those choices
(`docs/user/how-it-works/peak-detection.md`, *The First Scan (Orbitrap)*),
and a release that changes it leaves some stores holding one scan more, or
one fewer, than their files now read: 1.15.0 kept an ordinary first scan of
files with MS2 scans that it used to leave out, and a later release leaves
out first scans 1.5 to 5 times the rest of their experiment that it used to
keep. Every read that divides such a store's sums by the file's scans
refuses it as stale: the file's peak list fails, and so does the alignment
of every batch that holds one of its samples. Matching and the sample's
spectrum read the store otherwise, spike and all.

A store that keeps no peak ids is stale too: one written before peak ids
were kept and missed by the migration that gave stores their ids. The
sample's peak list and its timeseries by peak id refuse it with the same
stale-store message, and a batch's **Refresh matches** counts its samples as
stale and queues their file's peak detection, as it does for any stale
store. After updating, see what is stale and rebuild it:

```sh
DRY_RUN=1 mascope prod db script run rebuild_stale_peak_stores
mascope prod db script run rebuild_stale_peak_stores
```

- Every raw Orbitrap file whose store holds peaks is checked: its store's
  scan axis against the scans its file reads now, from the raw file's scan
  index alone, a per-stream store stream by stream: a few milliseconds a
  file, read four at a time. A store with no peak ids is stale whatever its
  scans, an empty one included.
- **The dry run writes nothing.** Per instrument it counts the stores that
  are stale, current, empty or missing, and lists each stale one: its
  `sample_file_id`, its name, the scans stored against the scans read (or
  "keeps no peak ids"), and how many samples and batches hold it.
- **A rebuild keeps every sample.** It detects the file's peaks again by the
  decision its `.props` records, whole or per stream, on the m/z calibration
  it has, as *Detect peaks* does. No sample is deleted or made anew, in any
  workspace, so a file copied into a workspace's batch, which a
  re-processing refuses, is rebuilt like any other. No calibration is refit.
- Once the file's peaks are detected, and before the store is written, each
  sample's TIC is read again from the file, and a file with an MS2 store has
  it written again with its group inventory. Then every batch holding one of
  the file's samples is set to **rematch** (one already waiting on
  **recalibrate** keeps it, as its recalibration rematches it too), every
  match of those samples is removed and the batch's aligned peaks are
  dropped: the new peak list has new peak ids. The peak store is written
  last, so a run that stops partway leaves the file stale for the next run.
- **Rematch those batches afterwards**: their status icon, **Refresh
  matches**, or a dataset's rematch, which takes each of its batches in
  turn. Until then their samples show no matches.
- Files are rebuilt one at a time, on a server that keeps serving: a
  detection takes as long as *Detect peaks* on the same file.
  `REBUILD_LIMIT=<n>` caps how many one run rebuilds; run it again
  until it reports nothing to rebuild. A file whose rebuild fails, or whose
  rebuilt store still disagrees with its file, is named at the end and tried
  again by the next run.
- **A file that fails does not count against the cap.** A capped run goes on
  to older stale files until it has rebuilt `<n>`, so files that keep
  failing at the top of the list never hold back the rest. A capped run says
  to run it again only when it stopped before the oldest file. When only
  failures are left, it says so instead: another run fails on them again. A
  rebuild that failed names its cause, such as a missing instrument
  configuration. A store still stale after its rebuild needs looking into:
  detecting it again does not change it.
- **A file whose detection fails keeps its batches and its matches.** One
  with no instrument configuration, or whose peaks cannot be detected, fails
  before anything of it is reset, so a run that fails on it again changes
  nothing of it. One that fails later, up to the write of its store, gets
  back what the run had changed: its TIC, its MS2 store, its matches and its
  batches' status. A batch that was being processed stays at **rematch**. A
  *Detect peaks* of the same file waits until that is done. A store that is
  written but still stale has had its batches set to **rematch** and its
  matches removed, on every run that rebuilds it.
- **A file being processed is skipped.** A run takes the file's processing
  claim while it rebuilds it, as **Re-process** and the pipeline do: the
  file shows as queued in Raw files meanwhile, and neither starts on it. A
  file whose processing is queued or under way is skipped, named at the end,
  and read again by the next run. Once its rebuild ends, worked or failed,
  the file gets back the status it had, such as done or needs a chemistry,
  unless something else set one meanwhile. The dry run takes no claim.
- **To stop a run, send it one SIGINT in the container:**
  `docker exec <backend container> pkill -INT -f rebuild_stale_peak_stores`.
  Ctrl+C does not reach the script, as for every script run through
  `docker exec`. The run finishes the file under way, gives it back its
  status, and starts no other. The log names that file at once, and says
  when its rebuild has ended.
- **A run that is killed leaves the file it was rebuilding queued**, as a
  pipeline run that dies does. So does a second SIGINT. The next start of
  the backend marks it failed, and a **Re-process** takes it over a day
  after the rebuild began. The next run of the command rebuilds it from the
  start.
- The `pg_dump` taken before it covers the batch statuses, the matches and
  the TICs. The stores are in the filestore.
- *Detect peaks* on one file does the same for that file alone, and
  rematches its samples at once.

**Stores without scan counts.** A raw Orbitrap file's store also keeps, per
peak, how many of the scans averaged into it hold it, and how many those are
(`docs/user/how-it-works/peak-detection.md`, *Scan Presence (Orbitrap)*).
Peak assignment reads a dim isotope line by them; a store detected before
they were kept reads as it always did, the curve each run fits standing in
for them. Such a store is not stale: the run counts it as current without
scan counts, says how many there are, and leaves it alone. To fill them, ask
for those stores to be rebuilt too:

```sh
FILL_SCAN_COUNTS=1 DRY_RUN=1 mascope prod db script run rebuild_stale_peak_stores
FILL_SCAN_COUNTS=1 mascope prod db script run rebuild_stale_peak_stores
```

- The dry run lists them beside the stale ones, each as keeping no scan
  counts.
- Their rebuild is the one above, matches removed and batches set to
  rematch included: run it when those batches can be matched again, and
  rematch them afterwards. `REBUILD_LIMIT` bounds it the same way.
- A store whose rebuild still keeps no counts is named at the end with those
  that still disagree with their files.
- *Detect peaks*, a re-processing and every new file write the counts
  anyway: the command is only for the stores detected before.

### Raw files an earlier reader misread

Conversion is the only step that reads what a raw Orbitrap file's scan
events say: its polarity, range and length, its scan-stream census, its MS2
store and its peaks. After a release that fixes how the reader reads them,
the files converted before it keep what the old reader made of them.
**Re-process** does not repair such a file. It stops at a polarity no
ionization mode matches, or runs on the stored peaks. Deleting the file and
uploading it again loses its uploader, and takes its samples out of every
batch they were copied into. Convert it again in place instead, from the raw
file kept beside its stores.

**List the files.** There are two ways to name them, and the command refuses
to run with neither or both:

- **By id**, for files you know were misread. A file misread into a polarity
  it never recorded waits for a chemistry. List those in
  `mascope prod db cli -p`, and check each against its instrument and its
  method, since a missing ionization mode parks a file the same way. The dry
  run shows what each one reads as now:

  ```sql
  SELECT sample_file_id, filename, polarity
  FROM sample_file
  WHERE instrument_type = 'orbi'
    AND processing_status = 'needs_chemistry'
    AND processing_detail LIKE '%no mode matches polarity%';
  ```

- **`BLANK_CENTROID=1`**, for files whose MS1 scans store centroids alone,
  which were once converted as blanks. It finds every Orbitrap file with an
  empty peak store and a centroid MS1 stream in its census. A file with no
  census is not found: run `backfill_scan_stream_census` first (above).

**Then run the dry run, read it, and convert:**

```sh
SAMPLE_FILE_IDS=<id>,<id> DRY_RUN=1 mascope prod db script run reconvert_raw_files
SAMPLE_FILE_IDS=<id>,<id> mascope prod db script run reconvert_raw_files

BLANK_CENTROID=1 DRY_RUN=1 mascope prod db script run reconvert_raw_files
BLANK_CENTROID=1 mascope prod db script run reconvert_raw_files
```

- **The dry run writes nothing.** For each file it prints the stored and the
  newly read polarity, range, length and census streams. It also prints the
  ids of the samples and batches a run would touch, and the samples that read
  something the file no longer has. It names a file whose processing is
  queued or under way as refused, as a run would refuse it, and takes no
  claim.
- **What a run writes:** the file's polarity, range, length and method, its
  census and the rest of what conversion records in `.props`, its MS2 store,
  its peaks and its stream rows. Peaks are detected whole or per stream, as
  the server is set now. A blank gets an instrument function fitted first.
  One with too few peaks for that stays blank and is reported so.
- **What it keeps:** the file's id, name, acquisition time and time zone,
  SHA-256, source name, acquisition record and uploader, and every sample of
  it, in every workspace. A calibrated file keeps its m/z calibration and the
  range that came with it. Calibrate it again if its old range was misread.
- **Refused files are not changed:** a file that is not a raw Orbitrap file,
  one whose raw file (`data.raw`) is missing or does not match its stored
  SHA-256, one that is being converted again already, and one whose
  processing is queued or under way. A file with no stored SHA-256 is
  converted, and the report says it was not checked.
- **A file shows as queued while it is converted.** The conversion takes the
  file's processing claim, as **Re-process** and the pipeline do, so neither
  starts on it until the conversion ends. Then the file gets back the status
  it had, worked or failed: a done file stays done, and one that needs a
  chemistry still needs one. A status something else set meanwhile stays.
- Once the file's peaks are detected, and before they are stored, each
  sample's TIC is read again. Every batch holding one of the samples is set
  to **rematch** (one already waiting on **recalibrate** keeps it) and its
  aligned peaks are dropped, and every match of the samples is removed. The
  peak store is written last, so a run that is killed partway can be run
  again.
- **A file that fails is left as it was,** and the run goes on. The end of
  the report names it. One thing is not put back: a batch that was being
  processed stays at **rematch**, since its run may have ended meanwhile. A
  file that failed after its peak store was written, or whose changes could
  not all be put back, is named apart from the rest with the ids to convert
  again.
- Files are converted one at a time, on a server that keeps serving: each
  takes about as long as *Detect peaks* on it. `RECONVERT_LIMIT=<n>` caps how
  many one run converts, and the run says what it left. A file that is
  refused, fails or stays blank does not count against the cap.
- **Ctrl+C does not stop a run.** The script runs in the backend container
  through `docker exec`, which passes no signal on. Ctrl+C, or the terminal
  or SSH session going away, only ends the command: in the container the run
  goes on through every file that is left. Its output no longer reaches the
  terminal, but the report still goes to the backend's log file,
  `<date>.backend.log` in `.runtime/env/<env>/logs/prod/`, as for every
  script (see "Ctrl+C ends the command, not the script" under [Requiring a
  password change](#requiring-a-password-change)). To keep a run short, cap
  it with `RECONVERT_LIMIT`.
- **To stop a run, send it one SIGINT in the container:**
  `docker exec <backend container> pkill -INT -f reconvert_raw_files`. It
  finishes the file under way and starts no other. The log has that file's
  id at once. When the file is done, the log says whether the conversion
  worked, and after a failure whether to convert the file again. There is no
  summary, and that file's samples and batches are not listed: a dry run on
  it lists them. The run has ended when
  `docker exec <backend container> pgrep -f reconvert_raw_files` prints
  nothing.
- **Do not send a second SIGINT.** The run still waits for the peak detection
  under way. But it no longer finishes the file or puts it back, so the file
  can be left partly changed, and the log does not say so. It also leaves
  the file queued, as a killed run does (next item). Convert that file again
  after one.
- **A run that is killed leaves the file it was converting queued**, as a
  pipeline run that dies does. The next start of the backend marks it
  failed, and a **Re-process** takes it over a day after the conversion
  began. Until then the command refuses it: convert it again after either,
  which starts from the raw file whatever state the rest is in.
- A file that stays blank is found again by the next `BLANK_CENTROID=1` run,
  which sets its batches to **rematch** again.

**Afterwards:**

- **Rematch the batches the run set to rematch:** their status icon,
  **Refresh matches**, or a dataset's rematch. Until then their samples show
  no matches.
- **Re-process the files the report says have no samples.** They were most
  likely waiting for a chemistry. The command runs no pipeline and binds no
  chemistry.
- **Look at each sample that reads a polarity or a scan stream its file no
  longer has.** The report names it with its batch. It is kept as it is, its
  TIC included, and is not bound to anything else. Delete it, or make the
  sample you want from the file.

**Undoing it.** The `pg_dump` taken before the run covers the rows, the
matches, the TICs and the batch statuses. The stores and `.props` are in the
filestore, which the dump does not cover. They are made from the raw file,
which the command only reads, so converting the file again makes them again.

### Orbitrap peaks under a local floor

A raw Orbitrap peak is weak when its signal-to-noise is under 3, or when it
sits under the floor of a dense stretch of its own spectrum
(`docs/user/how-it-works/peak-detection.md`, *Local Floor*). The flag is set
when a file's peaks are detected, so a store written before the floor keeps
the signal-to-noise flag alone. Around the reagent ions of a file averaged
over many microscans, that leaves tens of thousands of noise peaks in the
peak list, the calibration and the matches. Flag them in place after
updating; this clears the matches made on them, but leaves each file's
calibration as it was fit:

```sh
DRY_RUN=1 mascope prod db script run reflag_orbitrap_weak_peaks
mascope prod db script run reflag_orbitrap_weak_peaks
```

- It reads each raw Orbitrap file's peak store, and nothing else: no raw
  file, no new detection. It computes the flag as a detection does and
  writes it only where it differs. A stitched store's `stitch_overlaps` are
  read again among the peaks the new flag keeps.
- **The dry run writes nothing.** It lists each file whose flag would
  change, with how many peaks would turn weak, how many samples would lose
  their matches and how many batches would be set to rematch, and totals
  per instrument. Most files change nothing: the floor is reached at
  reagent clusters and in long files with a dense comb.
- Before a changed file's store is written, every batch holding one of its
  samples is set to **rematch**, and every match of those samples is
  removed, as applying a calibration does. Once the run is done, rematch
  those batches: their status icon or **Refresh matches** matches the
  samples again on the new peak list.
- **The calibration is not refit.** Each file keeps the fit it had, made
  on the peaks it had then. To fit a batch's files again on the new peak
  list, use **Recalibrate** in the batch's context menu.
- Each file read is recorded in its `.props`, so a later run moves past it.
  `REFLAG_LIMIT=<n>` caps the files one run reads: run it again until it
  reports nothing left to do. A file it could not read is recorded too, and
  `REFLAG_RETRY=1` reads those again. A raw file with no peak store yet is
  counted apart and not read: it gets the rule when its peaks are detected.
- A file a detection or a calibration was writing at the same time is
  counted as changed while read and left for the next run.
- The `pg_dump` taken before it covers the batch statuses and the matches;
  the flags are in the filestore. The flag before the floor was the
  signal-to-noise cutoff alone, which the store still holds.

### TOF peaks that are only a fit to the baseline

A TOF peak is weak when its signal-to-noise is under 3, or when it stands
less than three times its noise above the baseline it was fitted on
(`docs/user/how-it-works/peak-detection.md`, *Height Above the Baseline
(TOF)*). The flag is set when a file's peaks are detected, so a store
written before the rule keeps its earlier flag. On a file whose baseline
sits above zero, that leaves the peaks the fit tiled the baseline with in
the peak list, the calibration and the matches. Flag them in place after
updating, and before re-calibrating a TOF instrument's files
(*Re-calibrating a TOF instrument's stored files*, below), so that its fits
are made on the peaks the flag keeps. This clears the matches made on them,
but leaves each file's calibration as it was fit:

```sh
DRY_RUN=1 mascope prod db script run reflag_tof_weak_peaks
mascope prod db script run reflag_tof_weak_peaks
```

- The rule reads the spectrum, not the store alone. For each TOF file the
  run reads the peak store, the cached summed spectrum, the instrument
  functions and the m/z axis the `data.h5` recorded. It computes the flag
  as a detection does, on the axis the peaks were fitted on, and writes it
  only where it differs. No peak is fitted again, and the peaks keep their
  ids.
- **The axis the peaks were fitted on.** A file is detected, then
  calibrated, when it is ingested. Its peaks are on the calibrated axis now,
  but they were fitted on the axis the instrument recorded, and the flag
  read on the calibrated one would be another. The run tells the two apart:
  a calibration writes the peaks' m/z from their TOF index alone, which a
  detection never does; and on the axis a fit was made on, the peaks'
  heights are the least-squares heights of their shapes, on another they
  are not. What counts is the share of the peaks that miss by more than
  their baseline's noise:
  - Where both axes are possible, the one with the lower share is taken, if
    that is at most 3 %. On production files the right axis's share has no
    clear upper end, so the comparison picks the axis, and the bound only
    leaves out the files that fit neither well. On 96 files past 1 % on both
    axes, the better one gave the flag a fresh detection gives on every peak.
  - Where only the calibrated axis is possible, there is nothing to compare
    it with, and it may miss at most 1 %.
- **The signal-to-noise** the flag reads is this release's, as a detection
  reads it. The stored column is left as it is, and the run counts the files
  whose stored column differs from it.
- **The dry run writes nothing.** It lists each file whose flag would
  change, with how many peaks would turn weak (and kept), on which axis, how
  many samples would lose their matches and how many batches would be set to
  rematch, with totals per instrument and the files refused, by reason.
- **A file the run cannot read for certain is refused**, keeps its flags,
  and is listed with the reason:
  - *no cached sum signal*: one summed again from the `data.h5` is on the
    recorded axis, not where a calibration put the peaks;
  - *cached axis not its record's* or *cached axis not the recorded one*:
    the cached spectrum is on another axis than the calibration record says;
  - *fitted on neither axis*, *not fitted on its cached axis* or *axis
    cannot be told*: too many of the peaks' heights are no fit's on any axis
    the run can read, with how many peaks miss on each. The instrument functions may
    have changed since the file was detected, or it was calibrated, detected
    again and calibrated again, and no record keeps the axis it was detected
    on;
  - *recorded axis unknown*: it was calibrated since its peaks were
    detected, and its `data.h5` axis cannot be read.

  Re-processing such a file (*Re-process* in Raw files) detects its peaks
  afresh under the rule, then calibrates and matches as a first processing
  does. Its peaks get new ids.
- A TOF file kept as zarr alone, with no `data.h5` (from before the
  converter kept it), is counted apart and left as it is.
- Before a changed file's store is written, every batch holding one of its
  samples is set to **rematch**, and every match of those samples is
  removed, as applying a calibration does. Once the run is done, rematch
  those batches: their status icon or **Refresh matches** matches the
  samples again on the new peak list.
- **The calibration is not refit.** Each file keeps the fit it had, made on
  the peaks it had then. To fit a batch's files again on the new peak list,
  use **Recalibrate** in the batch's context menu, or re-calibrate the
  instrument's files (below).
- Each file read is recorded in its `.props`, so a later run moves past it.
  `REFLAG_LIMIT=<n>` caps the files one run reads: run it again until it
  reports nothing left to do. A file it could not read, or refused, is
  recorded too, and `REFLAG_RETRY=1` reads those again. A TOF file with no
  peak store yet is counted apart and not read: it gets the rule when its
  peaks are detected.
- A file a detection or a calibration was writing at the same time is
  counted as changed while read and left for the next run.
- The `pg_dump` taken before it covers the batch statuses and the matches;
  the flags are in the filestore. The flag before the rule was the stored
  signal-to-noise under the cutoff, and the run leaves that column as it
  was.

### Match intensities of isotope lines that missed their ratio

A matched isotope line outside the isotope ratio tolerance, by less than
100 %, keeps its intensity now; only its score, and so the match category,
takes the miss (`docs/user/how-it-works/matching.md`, *The tolerances: what
a line keeps*). A miss of 100 % or more takes the intensity too, and such a
line was never stored, so the script finds nothing to change for it.
Before, it lost its intensity too, so an ion with two near-equal lines, such
as a bromide adduct, was stored at half its intensity in each file where one
of them missed. The intensity of every match level is written when a
sample's matches are aggregated, so batches matched before the change keep
the old values. Once, after updating, write the new ones:

```sh
DRY_RUN=1 mascope prod db script run reaggregate_ratio_gated_intensity
mascope prod db script run reaggregate_ratio_gated_intensity
```

- It reads only the samples that hold a matched line beyond the smallest
  ratio tolerance any ion can have, and aggregates them again from their
  stored isotope matches, with the parameters a batch match uses. It reads
  no raw file and matches nothing again.
- **Only the intensities are written**, on the ion, compound, collection and
  sample levels, and only where they change. A score or a category is never
  written. The run reports how many ion categories it would compute
  differently: a row stored by an older release or other match parameters.
  A rematch of that batch is what changes those.
- **The dry run writes nothing.** It reports per batch the samples read, the
  rows of each level whose intensity would change, the median factor by
  which the changed ion intensities grow, and those category counts.
- It can run beside a server that is matching: each write takes its batch's
  match-write lock, and a sample matched again since it was read is left
  alone. Running it again writes nothing more.
- `REAGGREGATE_BATCHES=<id>,<id>` limits a run to those batches, to try one
  first. `BATCH_SIZE` sets how many samples are aggregated at once. Unset,
  each batch is aggregated in the chunks a batch match of it takes, sized
  from its target set, so the run stays within the server's memory.
- The `pg_dump` taken before it holds the old intensities.

### Auditing a TOF instrument's mass calibration

`audit_tof_calibration` refits the stored peaks of one TOF instrument's files
exactly as the calibration node does - the same matching, the same 15 ppm
residual rule, the same subset search for five matches or fewer, the same fit -
under the mode's calibration collection and any calibrant sets you name, and
reports how good each fit is per ion and per mass band. It is how a change to a
calibrant collection is measured before it is made and after, in ppm per mass
band rather than one RMS.

```sh
TOF_AUDIT_INSTRUMENT=<name> mascope prod db script run audit_tof_calibration
TOF_AUDIT_INSTRUMENT=<name> TOF_AUDIT_FROM=2026-10-12 TOF_AUDIT_TO=2026-10-18 \
    TOF_AUDIT_SETS='{"proposed": ["C3H9N", "C6H18N2", "C13H25NO2"]}' \
    mascope prod db script run audit_tof_calibration
```

It writes nothing, so no dump is taken before it, and it never computes a peak
timeseries the store lacks, so it can run on a site inside the backend
container or on a copy of a site's database and filestore. For each file in the
range, and each ionization mode the files were acquired in, it reports: each
ion line's median and IQR error where the fit used it and where it did not
(held out); each calibrant's presence rate and how often the fit kept it, and
what sits beside its peak, as the median over the files that matched it; per
mass band, the fitted and the held-out error, and how far strong peaks sit from
the nearest CHO formula under each of the mode's mechanisms, which needs no
identity to be right; and the nitrate, sulfate and bromide cluster series
member by member. It checks that its refit under the mode's own collection
lands on the stored fit to 0.01 ppm on every file the node fitted, and says why
where it does not. That refit is in the model the node then fitted: the
square-root model alone for a record of node version 1 or with no version; for
one of versions 2 and 3, the three-parameter model where it predicted the
calibrants better by more than 0.5 ppm, as those versions chose; and for a
later one the square-root model, or the three-parameter one with the exponent
the record says its fit held, whatever the instrument has now
([below](#fixing-the-exponent-of-a-tof-instruments-mass-curve)).
A file whose record is the converter's own calibration, as on a mode with no
calibrants or after a failed fit, has no `stored` fit: those coefficients count
samples from the start of the raw file's axis, not the stored TOF index the
audit reads at. The report counts such files as `unfitted` instead. The audit
tells them from an applied fit by the file's database record, since `.props`
holds both bare.
A file it cannot audit is counted as unreadable by its cause, and listed with
it in the JSON. "Stored as a blank" is a file the converter took for a blank,
or found too weak to fit instrument functions on: it has an empty peak store
and no instrument functions, so there is nothing to refit. The other causes
are no peak store, no instrument functions on a file that has peaks, and
instrument functions that could not be read. Anything else is counted by the
error's type, and the debug log has its traceback.

What sits beside a calibrant's peak is two readings, the ones a TOF fit's
record lists on each of its points
([calibration.md](user/how-it-works/calibration.md#what-sits-beside-a-calibrants-peak)),
read off every kept peak of the mode's polarity. Each is a median over the
files that matched the ion, under each set that holds it, and the report adds
them to the ion's line after its errors:

- `neighbour 0.50 FWHM x0.33`: the nearest other peak, its distance from the
  calibrant's peak in FWHM at the instrument's resolving power, and its
  intensity over the calibrant's. In the JSON, the ion's `neighbour`:
  `distance_fwhm`, `ratio` and `n`, the files read.
- `13C below 0.15 FWHM, shift up to +3.2 ppm`: the peak nearest 1.003 Th
  (over the charge) below the calibrant's, how far its 13C line falls from the
  calibrant's peak in FWHM, and the shift of the calibrant's centroid that
  line would cause. "up to" where, in one file or more, the peak below is no
  line of the set, so its carbon count, and the shift, is an upper bound. In
  the JSON, the ion's `c13_below`: `distance_fwhm`, `ratio`, `shift_ppm`, `n`,
  and `n_bound`, in how many of the files the shift was the bound.

They are readings, not a judgement: the report flags no calibrant by them.

Everything is set through the environment:

| Variable | Meaning |
|---|---|
| `TOF_AUDIT_INSTRUMENT` | The instrument, as files name it. Required |
| `TOF_AUDIT_FROM` / `TOF_AUDIT_TO` | Acquisition dates, inclusive, `YYYY-MM-DD` (UTC). Default: the seven days up to today |
| `TOF_AUDIT_PER_DAY` | Files per day, spread over the day; `0` (the default) for every file |
| `TOF_AUDIT_MODE` | Only the files of the ionization mode of this name |
| `TOF_AUDIT_SETS` | Named calibrant sets as JSON: a name to a list of compound formulas, which the mode's mechanisms make ions of as a collection would, or to `{"collection": "<id or name>"}`. The mode's own collection is always audited, as `collection` |
| `TOF_AUDIT_MODELS` | The models to fit, comma-separated: `0` (the square-root model) or `2` (the three-parameter one) for that model alone, its calibrants selected with it too, and `node` for the node's own fit, which is the square-root model's since node version 4, the same fit as `0`, or, on an instrument with a fixed exponent, the fit that holds it: `0,node` compares the two there. Default `0`. A fit is reported by its set and model: `collection/mode2`, `proposed/node` |
| `TOF_AUDIT_BANDS` | Mass band edges in Th; default `40,100,150,200,300,500` |
| `TOF_AUDIT_FAMILIES` | Mechanisms whose CHO family is measured, comma-separated (`[M+NO3]-,[M-H]-`); default the mode's |
| `TOF_AUDIT_SERIES` | Cluster series as JSON, a name to `{"core": "HSO4", "unit": "H2SO4", "n": 4, "charge": "-"}`, or `none`; default the three negative-ion series |
| `TOF_AUDIT_FAMILY_SNR`, `TOF_AUDIT_FAMILY_WINDOW_PPM`, `TOF_AUDIT_FAMILY_DBE_MAX` | The family yardstick: strong peaks above this S/N (20), within this window (30 ppm), against formulas of up to this many double bonds and rings (3) |
| `TOF_AUDIT_FAMILY_WINDOW_SPACING` | The family window is at most this share of the distance from a formula to its nearest neighbour (0.5). Above about 600 Th, and under `[M+Br]-` from about 300 Th, where the two bromine lattices interleave 17.7 mDa apart, that is narrower than 30 ppm |
| `TOF_AUDIT_FAMILY_PEAKED_IQR` | A band's family offset is a reading only where its IQR is at most this share of the window (0.5). Where the offsets fill the window, the report says "no reading: flat" instead of a median, and the JSON has `"peaked": false` |
| `TOF_AUDIT_FAMILY_MIN_PEAKS` | ...and only where it rests on at least this many peaks (10). Two or three offsets have a small IQR by chance; below the minimum the report says "no reading: too few peaks" instead of a median, and the JSON has `"peaked": false` beside its `n` and `min_peaks` |
| `TOF_AUDIT_JSON=1` | Also print the whole result as one JSON document, per-file fits and each unreadable file's cause included, as the last line of the output |

The TOF mass calibration plan ([tof_calibration.md](dev/tof_calibration.md))
is where the audit's readings go and what they decide.

### Fixing the exponent of a TOF instrument's mass curve

A TOF file is calibrated as `i = p1*sqrt(m) + p2`. On some instruments the
true curve is `i = p1*m^p3 + p2` with a `p3` a few hundred-thousandths off
0.5, which puts the axis tens of ppm off well above the calibrants, alike in
every file. Such an instrument can carry its `p3`: every calibration of its
files then holds it, and fits `p1` and `p2` as before
([calibration page](user/how-it-works/calibration.md#an-instruments-fixed-exponent)).
No instrument has a value until you set one.

**The value is a measurement of that instrument**: the exponent under which
ions of known formula, well above the calibrants, sit at their exact m/z over
many of its files. Instruments of one model differ, so never take it from
another. Never take it from one file's three-parameter fit either: that `p3`
follows the noise of the file's few calibrants.

**See what there is.** With nothing set, the script lists every TOF
instrument, its value, and how many of its files were calibrated on which
curve; `TOF_CURVE_INSTRUMENT` alone lists one:

```sh
mascope prod db script run set_tof_mass_curve --skip-backup
```

```
<name>: p3 fixed at 0.50003
  4210 file(s): the square root
  96 file(s): p3 fixed at 0.50003
  12 file(s): transferred, p3 fixed at 0.50003
  3 file(s): not calibrated
```

**Set, change or clear it.** `none` clears it:

```sh
TOF_CURVE_INSTRUMENT=<name> TOF_CURVE_P3=0.50003 \
    mascope prod db script run set_tof_mass_curve --skip-backup
TOF_CURVE_INSTRUMENT=<name> TOF_CURVE_P3=none \
    mascope prod db script run set_tof_mass_curve --skip-backup
```

`--skip-backup`, because the script writes one value, and its log names the
one it replaced. It refuses a name that is not an instrument's, an
instrument that has registered no TOF file, and a value outside 0.499 to
0.501; then it writes nothing and exits 1. `<name>` is the first part of the
instrument's file names, in their spelling.

**Then re-calibrate the files the instrument has.** The value holds from the
next file on, with no restart. Every file calibrated before keeps its axis,
and is now due for
[`recalibrate_tof`](#re-calibrating-a-tof-instruments-stored-files), so until
that has run the instrument's files lie on two curves, which part above the
calibrants.

1. Set the value.
2. Run the dry run of `recalibrate_tof`. It says that the instrument's
   exponent is fixed and at what, and its axis change per mass band is what
   the value does to the files.
3. If that is not what the measurement said, clear the value. The files are
   on target again, as nothing was applied, except those measured in between.
4. Otherwise run it.

To compare the two curves on the calibrants themselves, run the
[audit](#auditing-a-tof-instruments-mass-calibration) with
`TOF_AUDIT_MODELS=0,node` once the value is set. Where the fit that holds it
is the worse one on the calibrants of more than a few files, the value is
wrong for the instrument.

### Detecting a TOF instrument's ambient files again

Since this release a TOF file whose own spectrum cannot carry its peak width
and shape takes them from a neighbouring file of a mode with calibrants
(*A TOF File That Borrows Its Instrument Function* in the
[instrument functions page](user/how-it-works/instrument-functions.md#a-tof-file-that-borrows-its-instrument-function)).
That changes what a new file gets. The files stored before it keep what they
got: an ambient file whose own fit failed is a blank, with no peaks, and one
whose fit passed on noise carries a peak list detected with a width narrower
than any ion's. Neither the re-calibration nor a re-processing repairs them:
`recalibrate_tof` detects nothing and leaves a blank alone, and a
re-processing never detects a blank's peaks.
`redetect_tof_borrowed_peaks` brings them to what ingest gives a file now.
Run it on an instrument with ambient or zero-air files **before**
`recalibrate_tof` (next section), one instrument at a time.

- **Which files.** The instrument's TOF files with a sample in one of the
  modes named, newest first. For each, the choice ingest makes is made from
  what is stored. Its lender is found as ingest finds it, but on either side
  of the file: a stored file has neighbours after it as well. A file is
  detected again when that choice is the lender's function: a blank with a
  lender, or a file whose own width is more than 1.3 times off the
  lender's. Every other file is left as it is, and counted under why: no
  lender, its own width agrees, its function is already borrowed, an earlier
  run found no peak in it with the same lender's function, or the live
  ingest is processing it.
- **What a file gets.** Its peaks are detected again with the lender's
  function, on the m/z calibration it has. Each sample's TIC is read again.
  Every batch holding one of its samples is set to `rematch`, and a batch
  waiting on `recalibrate` keeps that. Every match of its samples is removed,
  as the new peak list has new peak ids. Then the peak store is written, and
  last the file gets an instrument function row holding the lender's
  function and the record of where it came from, exactly as ingest writes
  one. Its samples keep their id, name, batch and workspace. No calibration
  is refitted.
- **A file found to have no peak** with the lender's function is left as it
  was: ingest would store such a file as a blank, and the script does not
  take a stored peak list away. The run names it in `no_peaks.tsv` in its
  directory (below), with the lender's function, and later runs leave it
  while its lender is the same. A file whose lender has changed since, a
  new neighbour nearer to it, is detected again.
- **Stopping and failing.** The row is what marks a file done, so a run that
  stops anywhere leaves the file to the next run, which does it again
  whole. A file whose detection fails is left as it was, named in the
  summary, and the run goes on; every later run tries it again. So a second
  run over an instrument already done detects only the files that failed.

**1. Read what it would do.** The default writes nothing. It counts the
files per mode and outcome, detects the peaks of a few of the files it would
detect again without writing them, and estimates from them how long a run
takes:

```sh
TOF_REDETECT_INSTRUMENT=<name> TOF_REDETECT_MODES=<mode>[,<mode>...] \
    mascope prod db script run redetect_tof_borrowed_peaks --skip-backup
```

`--skip-backup` for the dry run alone, as for `recalibrate_tof`'s (next
section).

**2. Run it**, with the backup the runner takes before a script that writes:

```sh
TOF_REDETECT_INSTRUMENT=<name> TOF_REDETECT_MODES=<mode>[,<mode>...] \
    TOF_REDETECT_ACTION=run \
    mascope prod db script run redetect_tof_borrowed_peaks
```

It detects one file at a time, and gives way to the live ingest as
`recalibrate_tof` does: before each file it holds while the ingest has more
than `TOF_REDETECT_BACKLOG` (20) files in progress, and it waits
`TOF_REDETECT_GAP` (2) seconds after each file. `TOF_REDETECT_LIMIT` caps the
files one run finishes, detected again or found with no peak. A file that
fails does not count, so files that fail every time never hold a limited run
back from the files after them. Run it again until a run's **To detect
again** count is no more than the files its summary names as failed: those
are the files left to look at, and each run tries them again. The run's
directory is `<filestore>/tof_redetection/<instrument>/` (`TOF_REDETECT_DIR`
names another). It holds `no_peaks.tsv`, and the file `STOP` there ends a
run before its next file. Remove it before
the next run, which otherwise detects nothing. One run at a time holds that
directory's lock. `TOF_REDETECT_SAMPLE` (3) is how many files the dry run
detects for its estimate.

**3. Re-calibrate the instrument** (next section). The files detected again
have a function and are no longer blanks, so `recalibrate_tof`'s transfer step
takes them: it gives each a calibration from its neighbours and rematches
the batches of the files it calibrates. A batch of a file it does not
calibrate stays at `rematch`: rematch it from its status icon, **Refresh
matches**, or a dataset's rematch.

The pre-script dump covers the instrument function rows, the batch statuses,
the matches and the TICs. The peak stores are in the filestore: a file
detected again holds the store ingest would write now.

### Re-calibrating a TOF instrument's stored files

`recalibrate_tof` refits the TOF files already on a server with the
calibration node as it is now, applies each fit, gives the files of modes
without calibrants a calibration transferred from their refit neighbours, and
rebuilds the matches the applies clear: the re-calibration step of the TOF
mass calibration plan
([tof_calibration.md](dev/tof_calibration.md), section 6). A TOF fit is
absolute - an apply recomputes every m/z axis of a file from its stored TOF
index - so no file is detected or converted again. It works on one instrument
at a time, and an operator runs it on the plan owner's word, in three steps.

**On an instrument with ambient or zero-air files, detect them again
first** (*Detecting a TOF instrument's ambient files again*, above): the
transfer step leaves a blank alone, and a file detected with a width fitted
on noise is calibrated on a noise peak list.

**Before the first step, bring the calibrants' lines up to date.** A TOF fit
reads the stored isotope lines of the mode's calibration collection, and a
target ion made before the current grouping keeps the lines it was given then.
Rebuild them on the instrument's calibration collections first:
`DRY_RUN=1 REBUILD_TOF_COLLECTIONS=<id> mascope prod db script run
rebuild_tof_target_isotopes`, then without `DRY_RUN`. The dry run gives each
mode's isotope hash before and after. Run after a pass, a rebuild that changes
a calibrant's lines changes that hash, so every file the pass fitted is off
target again and the next run fits it once more.

**1. Read what it would do.** The default, which writes nothing:

```sh
TOF_RECAL_INSTRUMENT=<name> mascope prod db script run recalibrate_tof --skip-backup
TOF_RECAL_INSTRUMENT=<name> TOF_RECAL_JSON=1 \
    mascope prod db script run recalibrate_tof --skip-backup > dry-run.txt
```

`--skip-backup`, because the script runner cannot tell a dry run from a run:
without it, it takes a dump of the whole database first, as before any script
that writes. On a large database that is a long pass, a file the database's
size, and load the run's pacing knows nothing of; and the dump gives up after
two hours, which aborts the script. The runner asks once more before it goes
on without one (`--yes` answers for it).

For every file it says whether a run would apply an `ok` or a `poor` fit, keep
the file's `ok` record, or fail, and how far the fit would move the file's m/z
axis in each mass band; the summary gives each band's median over the files.
For each file a run would apply a fit to, it also says where the new record
would keep the file's acquisition axis from (`acquisition`, and a count per
source in the summary): `record`, `converter` or `raw file` keep the axis
itself, `kept offsets` the per-line offsets of the record it replaces, where
the file's TofDaq file is not in the filestore, and `none` nothing (a record
with no lines to keep, or one that was itself a refit's and carried its
acquisition drift, which the new record carries on). A refit replaces the record, so this is what of the
file's acquisition-axis history survives the run (*What a TOF record says* in
the [calibration page](user/how-it-works/calibration.md#what-a-tof-record-says)).
That is what the customer note before a run quotes, with what analysis
batches go through during the run (*What users of analysis batches see*,
below). The dry run refits as the
[audit](#auditing-a-tof-instruments-mass-calibration) does, with the audit's
read-only handler, so the two report the same fit for a file, and it makes
the attempts ingest makes: one, at the mode's own tolerance. Ingest no longer
retries a TOF file at a wider tolerance, which only let a wrong peak pass as a
calibrant (*How a TOF file's calibrants are found* in the
[calibration page](user/how-it-works/calibration.md#how-a-tof-files-calibrants-are-found)).
A file whose fit needed one now ends as a failed fit does, and keeps the axis
it has. One that already holds such a fit from this node version, with
`quality.mz_error_tolerance` above 15, is on target and keeps it. Like the
audit it never computes a peak timeseries a store lacks; the run does, as
ingest would, so on the odd file the run keeps other calibrants than the dry
run reported. The ledger has what the run did.

It weighs each fit against the record the file holds at its turn, read
whole, as the run does, so the two keep the same files. Of the files it
refits, it counts the stored `ok` records today's bar fails, by the issue, under *stored ok
records today's quality bar flags* in the summary and `ok_flagged` in the
JSON: the records that no longer hold back a fit with that issue. The ones
it cannot judge are counted apart (`unjudged`). Each such file's entry
lists the record's issues under `old_issues`, and a file it would keep
lists what holds the fit back under `held_by`.

For the files of modes without calibrants it plans the transfer step (step
2) read-only, file by file, and counts each kind under *The transfer step* in
the summary and under `transfer` in the JSON: the files it would transfer
from two files and from one, with the axis change per band; `no fitted file
within the window`; `its fitted neighbours are not on target`; `cannot take a
transfer:` and why (a fit of its own, a failed fit's marker, scans of both
polarities, a blank, a raw axis it cannot read for want of the `.h5`); and
`on target already`. While the instrument still has files to refit, their
neighbours are planned as they are now, not on target yet, and the summary
says how many files a run refits first.

For the analysis batches waiting on a recalibration, it says what a run
would do to them, in one line of the summary and under `recalibrate` in the
JSON: how many batches at `recalibrate` hold a file it would refit
(`batches`), how many of them a run would take off `recalibrate`
(`would_satisfy`), and those it would leave there (`would_leave`), each
named with how many of its files the run would refit and how many it holds,
as in `b1 (2 of 3 files)`. It judges them as a run does (*Batches waiting on
a recalibration*, step 2), counting the files it would apply a fit to and
those the ledger already refitted. It writes nothing to them.

**2. Run it**, inside `tmux` or `screen`: thousands of files take hours, and
the terminal is where its output goes.

```sh
TOF_RECAL_INSTRUMENT=<name> TOF_RECAL_ACTION=run \
    mascope prod db script run recalibrate_tof
```

The first run takes the pre-script dump: a restore point from before anything
was written. A run that goes on after a `STOP` can be given `--skip-backup`.
The dump is not what a run is undone from: the live ingest goes on for the
days a run takes, and restoring the dump would lose what it added. The ledger
is what undoes a run (step 3).

- **What it applies.** What ingest would: the node's fit, at the same one
  attempt at the mode's tolerance, judged by the same quality bar under the server's
  `calibration_quality_gate`, with a failed fit leaving the same marker on a
  file still on the converter's calibration. One thing differs: a fit below
  the bar never replaces a record that cleared it (`status: ok`). That file
  keeps its record, and the ledger lists it as `kept`, with the issues that
  held the fit back (`held_by`) and the old record's own (`old_issues`).
  The old record is judged by today's bar too, as the fit is, and only an
  issue the old record does not raise holds the fit back. A record stored
  `ok` under an older bar can fail today's: one fitted on two ions, now that
  a mode-0 fit needs three, or one at 8 ppm against today's 7 ppm. It does
  not hold back a fit that fails for the same reason. A fit on two ions
  replaces it as `poor`, and so does one at 7.5 ppm; a fit that fails for
  another reason, such as too few ions against a record whose residual is
  too high, does not. A record whose fit statistics cannot be judged (no
  quality block, or no recorded residual) holds back a fit with any issue.
  `extrapolated` is judged alike on both: how far the file's peaks lie past
  the calibrants belongs to the calibration set, and a record from before
  the check was never judged on it. So it keeps the old record only when
  the old record, held against the new fit's strong peaks, is not
  extrapolated. A fit that is otherwise sound replaces the old record and
  carries `status: poor` with the `extrapolated` issue.
- **Which files.** The instrument's TOF files that ingest calibrates, newest
  first: those whose one acquisition sample is in a mode with a calibration
  collection. A file whose record this version of the node fitted from the
  collection as it is now, on the mass curve the instrument has now, is
  already on target, and is skipped. So
  [setting, changing or clearing the instrument's exponent](#fixing-the-exponent-of-a-tof-instruments-mass-curve)
  puts its files off target, those the ledger has an outcome for included; an
  instrument with no value has none put off by it. A new node
  version puts every record of an earlier one off target: node version 4,
  which no longer chooses the model file by file, refits the
  three-parameter fits versions 2 and 3 stored, with every other file those
  versions fitted. A file the
  live ingest is still processing is left to it, counted as `being processed
  by the ingest`: one in progress for less than the 24 hours after which
  processing counts as stalled. The ingest puts it on target itself, and a
  later run offers it again if it is not. Files in a mode without
  calibrants go to the transfer step, below. A
  blank, a file with more than one sample to calibrate, and a file without the
  stores a refit reads are listed, not refitted. A file's turn can come a day
  after the run chose it, so its record is read again then. One calibrated
  onto the target meanwhile is left, and the `ok` rule judges the record the
  file holds at its turn.
- **The transfer step.** Once the refit has no file of the selection left
  to do, the files in modes without calibrants (an ambient or a zero mode)
  take a calibration transferred from their neighbours, as a new file does at
  ingest ([calibration page](user/how-it-works/calibration.md#modes-without-calibrants-a-calibration-transferred-from-neighbouring-files)):
  newest first, in batches after the refit's, under the same gap, backlog
  hold, `STOP` and matching after each batch. The neighbours are the
  nearest fitted files of the instrument and polarity before and after the
  file, within 30 minutes, interpolated in time when there are two. Only a
  neighbour on target lends, one this node fitted from its mode's collection
  and on the instrument's mass curve as they are now, so the transfer reads
  the new parameters; a neighbour kept on
  an older record lends nothing, and the next one on target on that side
  lends instead. A transfer replaces the converter's record or an earlier
  transfer, never a fit of the file itself nor a failed fit's marker.
  - *What holds it back*: a fittable file the run did not reach (`STOP`,
    `TOF_RECAL_LIMIT`), one that ended in an error, one with an apply left
    open. The summary counts the files `waiting for the refit` and says how
    many fittable files hold them. A file the live ingest is processing does
    not hold it. A fittable file whose refit raises on every run holds it on
    every run: `TOF_RECAL_MODE=<the mode without calibrants>` runs the step
    alone.
  - *On target*: a transferred record is on target when its
    `transfer.sources` names the files the step would take it from now, and
    it was written (`fitted_at`) no earlier than their records. So a second
    run does nothing and a stopped one resumes, while a file transferred at
    ingest before its neighbours were refit, or from one side before its
    later neighbour arrived, is transferred again.
  - *What it counts*: `transferred from two files` or `one file`, and each
    file it leaves, by the reasons the dry run gives (step 1). A file the
    ledger last rolled back is left, counted `rolled back, in the ledger
    already`, until `TOF_RECAL_RETRY=1`. The summary gives the transferred
    files' axis change per band apart from the refit's.
- **Pacing.** 25 files a batch, a minute between batches, and a hold before
  each file and each rematch while the live ingest has more than 20 files in
  progress: the pace the composite cut's re-processing kept beside a site's
  ingest, at 2.5 to 3 s a file. After each batch it matches the acquisition
  samples of the batch's files, as ingest does where a file's record is
  verified, and rematches every other batch its applies set to `rematch`.
  Before matching, each acquisition batch of those files gets the
  calibrant and diagnostic collections of the current version of its
  mode, as ingest does. A batch made under an earlier version keeps that
  version's collections until then. One whose collections changed goes to
  `rematch` and is rematched with the others. It
  runs no peak assignment and leaves every assignment run as it is; the ledger
  lists those on the files it applied, and the summary counts them.
- **What the Raw files view says of a file.** Once a file's samples are
  matched after its apply, the run writes the file's processing status and
  detail, as ingest does at the end of a file's processing. So a file ingest
  left at `calibration_failed`, with *Not m/z calibrated*, no longer says
  so once the run has refit it or given it a transfer. The status follows
  the file's new record:
  - `done` when the record is verified and every match went through. The
    detail says how many samples were matched, and for a transferred record
    where it came from, for a fit below the quality bar its issues, and for
    a stitched file which scan ranges run on a neighbour's calibration.
  - `calibration_failed` when the record is not verified, with what is
    wrong with it: its samples are not matched.
  - `failed` when a sample's match raised, saying for how many of the
    file's samples.

  The detail is the run's own. It ends by saying the file was re-calibrated
  after it was processed: what ingest noted while it bound the file, such
  as its scan streams or a stale store, is not repeated. The status settles
  or raises the instrument's notifications as ingest's does, and the
  ledger's `matched` event records what was written. The ledger keeps the
  status, detail and time the file had before, in the `apply` event's
  `before.processing`. A file ingest is processing again by then, such as
  one a person re-processed from the Raw files view after its apply, keeps
  the status of that run: the run writes none, and the `matched` event says
  so (`processing_left`).
- **Batches waiting on a recalibration.** An apply leaves an analysis batch
  that was at `recalibrate` there: it may owe the recalibration for files
  the run does not reach. Before each rematch, the run takes such a batch to
  `rematch`, and rematches it with the others, when the pass did the
  recalibration it waits on, as a batch **Recalibrate** does for the other
  batches it refits every file of. That is, every sample of the batch is a
  sample of a file whose last refit the ledger applied, and:
  - the file's record is still that fit, on its mode's collection as it is
    now, and fitted by this node version;
  - the collection's optional anchors are the ones the apply recorded;
  - the sample's mode, read at its current version, is the mode the file
    was fitted in.

  A fit below the quality bar counts, as in the app. A file the run kept,
  skipped, found on target already, gave a transfer, or rolled back does
  not count, nor one whose apply is still open. Neither does a fit made
  before a collection edit. The batch then stays at `recalibrate` until a
  person recalibrates it. So does one that a person or the app moved off
  `recalibrate` meanwhile. The ledger records each batch it took off
  (`lowered`). An apply that a later run closes counts at that run's
  matching.
- **Stopping.** Create a file `STOP` in the ledger's directory (below): the
  run ends before its next file, once what it applied is matched. Remove the
  file and run it again to go on; it skips what is done. **Ctrl+C does not
  end a run**: the script runs in the backend container through `docker
  exec`, which passes no signal on. Ctrl+C, or the terminal or SSH session
  going away, ends the command and leaves the run going on in the
  container, with its output lost to the terminal, as for every script (see
  "Ctrl+C ends the command, not the script" under [Requiring a password
  change](#requiring-a-password-change)). The ledger's last lines then say how
  far it is, and `STOP` still ends it.
- **One at a time.** A run and a rollback hold the ledger for as long as they
  go on. Another started meanwhile refuses, with a message naming the one
  that holds it; the file `lock` in the ledger's directory says the same.
  So a run left going after a Ctrl+C is never joined by a second one: end it
  with `STOP`, and once it has ended, remove `STOP` and start again: a run
  with `--skip-backup`, a rollback without it, so it keeps its dump. A run
  started while `STOP` is still there refits nothing: it matches what the
  earlier run left and stops before its first file, and says so as it
  starts. A rollback does not heed `STOP` between files: it
  ends by itself once its files are done, so wait for it. The lock goes with the
  process, so a run that was killed leaves nothing to clear. A dry run takes
  no lock, and can read beside a run.
- **Cut off.** A run ended any other way - the backend container restarted,
  or the script killed in it (`docker exec <backend container> pkill -f
  recalibrate_tof`) - can cut off the apply of the file it is on. So a run,
  and a rollback, first closes every apply the ledger has open, by what the file's
  record holds. An apply that reached the database is finished: its samples'
  matches removed and its batches set to `rematch`, then matched as any other.
  One that did not has the axes it may have written put back, and the file
  is offered again. One that another apply has rewritten since is left to
  that one. An apply that fails part-way during a run is closed at once the
  same way: finished when it reached the database, put back when it did not.
  The summary counts each kind. Then the run matches what was left
  unmatched. A file the ledger has an outcome for - kept, failed, not
  refit-ready, rolled back - is not offered again under the same target;
  `TOF_RECAL_RETRY=1` offers it again. An error that is not the file's own,
  such as a database fault or the runner failing to write its ledger, is
  tried again by the next run.
- **An apply left open.** The summary can count files as `an apply left
  open`: an apply the run could not close. Either closing it raised, as on a
  database fault, or the file's axes could not be put back; the log and the
  ledger say which. The run leaves such a file, and each run tries to close
  it again, so a fault that has passed clears by itself. Recalibrating or
  re-processing the file in the app clears the other: that rewrites the
  file's axes and record, and the next run records the apply as superseded.
- **What to watch.** The batch lines in the log; the summary's count of the
  batches it touched that are still at `rematch`, which should be none when
  it ends (one a person holds open is retried by the next run); the line
  after it, *Satisfied N pending recalibration(s); M batch(es) still at
  recalibrate hold a file the pass re-fitted*, which names each of those M
  with how many of its files the pass refitted and how many it holds (`b1 (2
  of 3 files)`); and the live ingest, whose files keep ending `done`. A batch
  still at `recalibrate` has no matches for the samples of the files the
  pass refitted until a person recalibrates it: its other files are not the
  instrument's, or were not refitted in the mode the batch reads them in.
  `left_at_rematch` and `left_at_recalibrate` under `settle` in the JSON
  hold the same two lists. The summary's rematched batches
  count only rematches that ended with the batch ready. Under that line it
  names each kind of failure the matching met, and only when there was one:
  - *acquisition sample(s) whose match raised*: those samples have no
    matches; a rematch of their batch computes them.
  - *acquisition batch(es) not given their modes' current collections*:
    the file's samples were matched against the collections the batch was
    made with, and no later run comes back to it. Each is also logged as a
    warning, with the batch and the error's type, when it happens. Rematch
    the batch in the app, which brings its collections current.
  - *batch rematch(es) that raised or did not succeed*: one that raised,
    ended `partial` or `failed`, or was locked by another rematch. One
    left at `rematch` is among the batches still at `rematch`, and the
    run's next matching, or the next run, tries it again.

  The ledger names them: the `matched` and `realigned` events list the
  samples and batches under `failed`, with the error, and each `rematched`
  event has the rematch's status. A run with none prints the summary line
  alone. Error tracking sees only the
  acquisition-drift warning a drifting instrument raises anyway, at most once
  a day per instrument, and nothing per file.
- **What users of analysis batches see.** This is the part of a run a site
  notices. Every batch other than an acquisition one that holds a sample of
  the instrument's files goes to `processing` and back to `rematch` at each
  apply of one of its files, and is rematched after each of the run's
  batches. One with 2,000 of the instrument's files goes through that about
  80 times over the run, at 25 files a batch, and while it is at
  `processing` a user's own refresh of it is refused as locked. Between a
  file's apply and the end of the run's batch it is in, the file's samples
  have no matches. And a rematch moves the batch to the current versions of
  its ionization modes and brings its target collections current before it
  matches, as **Process → Refresh matches** on a batch does. So a batch's
  results can change for a reason other than the m/z shift: a collection
  edited since the batch was last matched now applies to it. The customer
  note says so.

**3. Roll back** a batch or a file, if a run did harm:

```sh
TOF_RECAL_INSTRUMENT=<name> TOF_RECAL_ACTION=rollback TOF_RECAL_ROLLBACK=batch:3 \
    mascope prod db script run recalibrate_tof
TOF_RECAL_INSTRUMENT=<name> TOF_RECAL_ACTION=rollback \
    TOF_RECAL_ROLLBACK=file:<sample file id>,file:<sample file id> \
    mascope prod db script run recalibrate_tof
```

A rollback puts back the file's database record and range, and its `.props`
record and range, as the ledger recorded them before the apply, and every m/z
axis of the file bit for bit; then it matches the file again, as after an
apply. It refuses a file whose record changed since the run applied it, by a
manual recalibration for instance, and says so. A store made since the apply,
such as the cached sum signal a time window of the file leaves, goes back to
the file's old axis too; when none of the axes the ledger kept fits it, the
rollback refuses the file before it touches anything, and says which store.
A rollback that ends in an error for a file, or is cut off, may already have
written the old record back. Run the same rollback again: it finishes the
file, and the file is matched again.
The file's processing status goes back too: the status, detail and time it
had before the apply, no status included, where the run wrote its own. The
rollback's ledger event says what it put back (`processing.put_back`), or
why it left the status as it is (`processing.left`): the run had not yet
matched the file and written one, ingest is processing the file now, or the
apply was recorded by an earlier version of the runner, which kept no status
before it. Such a file keeps the status it holds after the rollback.
A batch the run took off `recalibrate` because the pass refitted all of its
files goes back to `recalibrate` when one of those files is rolled back: the
fit that did its recalibration is taken back. The rollback's ledger event
names them (`recalibrate_again`).
A peak timeseries the fit
computed for a peak whose store lacked it stays: it is the peak's on any
calibration. A transferred file rolls back the same way, by its batch or by
the file: back to the record it had before the transfer, the converter's or an
ingest transfer, and its axes. A later run leaves it until
`TOF_RECAL_RETRY=1`.
Rolling back a refit's batch does not touch the transfers made from its
files' new parameters: the transferred files keep them, and a later run
leaves those files as "its fitted neighbours are not on target", or moves
them to a farther lender. To undo a refit, roll back the transfer step's
batches of the same run too. They have numbers of their own, after the
refit's, and the run's log names them.

**The ledger** is `tof_recalibration/<instrument>/ledger.jsonl` in the
filestore, where the site's backup keeps it: keep it for good. It holds one
JSON event per line, appended and synced to disk as it happens. Per file it
has the records before and after, the parameters, the node version, the
residual of each calibrant, the axis change per band, the batches the apply
set to `rematch` and the assignment runs on the file, a few kB a file. A
transfer's events say `"step": "transfer"` and keep, under `transfer`, the
source files with their signed time gaps and weights. Where
the old record does not give the file's axes back by itself - the converter's
record counts samples from the start of the raw file's axis, and its peaks sit
where detection found them - what it cannot give back is kept beside the
ledger in `axes/`, about 10 kB a file. A run holds in memory only what says
what happened to each file, about 70 MB for a ledger of 50,000 files, and
reads the rest back from the ledger for the files it acts on. The script
runner takes its pre-script database dump before a dry run, a run and a
rollback alike, unless it is given `--skip-backup`: steps 1 and 2 say when
to give it.

Everything is set through the environment:

| Variable | Meaning |
|---|---|
| `TOF_RECAL_INSTRUMENT` | The instrument, as files name it. Required |
| `TOF_RECAL_ACTION` | `dry-run` (the default), `run` or `rollback` |
| `TOF_RECAL_FROM` / `TOF_RECAL_TO` | Acquisition dates, inclusive, `YYYY-MM-DD` (UTC). Default: every file |
| `TOF_RECAL_MODE` | Only the files of the ionization mode of this name. A mode without calibrants runs the transfer step alone |
| `TOF_RECAL_BATCH` / `TOF_RECAL_GAP` / `TOF_RECAL_BACKLOG` | Files a batch (25), seconds between batches (60), and the live ingest's files in progress above which the run holds (20) |
| `TOF_RECAL_LIMIT` | At most this many files a run, refits and transfers together; `0` (the default) for all |
| `TOF_RECAL_RETRY=1` | Offer again the files the ledger has an outcome for |
| `TOF_RECAL_ROLLBACK` | For a rollback: `batch:<n>` or `file:<sample file id>`, comma-separated. The log names each batch's number |
| `TOF_RECAL_BANDS` | Mass band edges in Th; default `40,100,150,200,300,500` |
| `TOF_RECAL_LEDGER` | Another directory for the ledger |
| `TOF_RECAL_JSON=1` | Also print the whole report, every file of a dry run included, as one JSON document on the last line |

### Instruments without a model

Each instrument is a row of its own, with its class, vendor, model and the
model's PSI-MS term. Registering a file fills the model from what the file
names. The upgrade that made the table knew no model, so an instrument whose
files were all registered before it has none until a new file arrives, and
the instrument list shows none for it. The batch export and a deposit package
take each file's own model first (its props, then its kept raw file) and the
row's only for a file that names none, so there the gap shows only for a
file whose props name no model and whose raw file is no longer kept. Once,
after that upgrade, fill them from the files already there:

```sh
DRY_RUN=1 mascope prod db script run backfill_instrument_model   # what it would fill
mascope prod db script run backfill_instrument_model
```

For each instrument with no model it looks through the instrument's
Orbitrap files, newest first, and takes the first model one names: in the
file's props (recorded at conversion, or in its axis fingerprint), else, only
when no file's props name one, in the header of the raw file kept beside one
of the newest few files. It writes the model and its PSI-MS term together, as
a registration does, the term left empty for a model the vocabulary has no
term for. A row that already has a model is never touched, so a file
registered during the run wins and running it again changes nothing. A TOF
instrument has no model to find, since a TofDaq file names its digitizer and
not the instrument, and is only counted.

### Sample TIC as the mean per scan

A sample's TIC is the mean TIC per scan of its MS1 scans, in the unit of
its averaged spectrum: counts for an Orbitrap, ions/s for a TOF. Before
this, it was the sum over the scans, so it grew with the sample's length.
A new sample gets the mean, but a stored TIC is never computed again, and a
copied sample carries the stored value. Once, after the upgrade, rewrite
them all:

```sh
DRY_RUN=1 mascope prod db script run fix_sample_item_tic   # what it would write
mascope prod db script run fix_sample_item_tic
```

It reads each file once per polarity, with the rule a new sample gets, and
writes the result to every sample of that file and polarity, copies in other
workspaces included. A sample with no TIC is left for ingestion to fill. A
file it cannot read is skipped and counted in a warning at the end; its
samples keep the old sum. Each file is written as it is read, so a run that
stops keeps what it wrote, and running it again writes the same values.

A sample stitched from several scan ranges has a spectrum that takes each
m/z from the one range that owns it, averaged over that range's own scans.
Its TIC is that spectrum's: each range's mean TIC per scan, for the share of
the range's peak signal that lies in the m/z it owns. Version 1.16.0 took
the mean over the scans of every range pooled, which divided each range's
ion current by scans that record other m/z: on a five-range acquisition it
read under a third of the stitched spectrum's TIC, below the reagent ion
the spectrum holds. Run `fix_sample_item_tic` again after the upgrade that
brings this. It reads every file again, and the TIC it writes changes only
for the stitched samples.

A TOF file that recorded no signal has a TIC of 0. A TIC that reads as no
finite number, a NaN or an infinity, is stored as none: the sample has no
TIC, and the sample listing sends it as null. The database upgrade clears
such a TIC stored before, which the sample listing used to send as null with
a warning on every listing of its batch. Such a sample opens, lists and
edits as any other.

Every TIC changes by this: the TIC trace of the batch charts, the batch
export's TIC column and `samples.list()` in the SDK. A notebook that divides
a peak by the TIC gets a different number afterwards, now on the spectrum's
own scale.

### Origin keys of older copies

A sample copied into a batch records which part of the acquisition record it
was copied from: its raw file, its polarity and its time window. This is its
origin key. A batch built from a filter will use the keys to tell which of
the filter's samples it already holds, so that refreshing it adds only the
new ones. A copy made before the key existed has none, and nothing on it
points back at the sample it came from.

The upgrade leaves those copies as they are. To give them keys, run:

```sh
DRY_RUN=1 mascope prod db script run backfill_origin_keys   # counts only
mascope prod db script run backfill_origin_keys
```

A copy gets the key when its window is still the window of an acquisition
sample of the same file and polarity. The run skips two kinds of copy, and
the dry run counts both:

- **Edited window.** Someone changed the copy's window, or cut it by hand.
  The file can also have been re-processed under another window since.
- **No acquisition sample.** Its file and polarity have no acquisition
  sample at all.

A copy without a key is what every copy was before, so a skipped copy loses
nothing. A refresh counts its part as new and offers to add it again. A key
is never changed once set, so running the script again only keys what is
new. It writes in pages of 5,000 (`BATCH_SIZE=<n>` changes that), and a run
that stops keeps what it wrote. Copies that the copy action makes after the
upgrade get their key when they are made.

### Loading reference chemistry data

Peak assignment can additionally match against a mirror of public chemistry
databases, so a peak gets a named identity and not just a formula. The mirror is
optional: with none loaded, assignment works exactly as described above and
simply reports no identities.

**`mascope reference` is not available on a server.** It is registered only when
the CLI runs from a monorepo checkout, because it pulls the chemistry
dependencies that are deliberately kept out of the operator install - so
reinstalling the CLI does not expose it. A deployed backend image already ships
those dependencies, so load reference data by running the ingest inside the
backend container instead:

```sh
docker compose exec backend python -m mascope_backend.db.scripts.reference_sync custom /data/my_list.csv --name my-list --version 2026-07
```

Mount the dump into the backend service first; the path is resolved inside the
container. `custom` is the adapter for hand-authored CSV/TSV lists - the public
databases have their own adapters, and each load is versioned.

Each load also records the window its formulas may be matched in, whether its
radicals may be, and its polarity. The flags that set them, the CSV schema a
hand-authored list follows, and staging, activating and pruning loads are in
the user guide [Reference compound lists](user/guides/reference-lists.md).

A load replaces the active version of that source only once it has successfully
read records, so a dump the adapter cannot parse leaves the existing mirror
serving rather than emptying it. Re-running the same source is how you update
it; prior versions stay on disk until pruned.

Mascope also ships a small curated seed of atmospheric lists: a monoterpene HOM
list, mass spectrometry background contaminants, and families of species no
formula grid reaches. Nothing loads them on its own. Every active reference
formula is one that Stage A of peak assignment matches peaks against, so loading
them is a choice. To load the lists that load by default:

```sh
docker compose exec backend python -m mascope_backend.db.scripts.reference_seed
```

- `--list` shows what ships and which lists are opt-in.
- Name a list to load it, e.g. `... reference_seed monoterpene-ro2-kang2021`.
- Each list becomes its own source.
- Running it again loads only the lists whose version changed. After an upgrade,
  that is how a revised list reaches the database.
- Running it again also brings the row of every list already loaded up to date
  with the window, radical allowance and polarity the list names, its
  publications, and its regimes and `always_active`. Run it once after
  upgrading to a release that added those fields.

To take a source out without deleting it:

```sh
docker compose exec backend python -m mascope_backend.db.scripts.reference_deactivate cyclic-siloxanes
```

Annotation and peak assignment stop reading it at once. `reference_seed` loads a
shipped list again, and a new `reference_sync` loads any other source.

#### The name universe's sources

Level 3c reads the name universe: how many compounds the reference data knows
for a neutral formula, and the name of the one when there is one. It evaluates
a formula only once every source it requires is loaded. Until then every
formula reads *not evaluated*, and each run records which sources were missing.

| Source | Load as | What to download |
|---|---|---|
| The CompTox (DSSTox) export | `comptox` | The CompTox Chemicals Dashboard bulk CSV export. It names the compounds the lists below hold by DTXSID, so load it first |
| NORMAN SusDat | `norman` | The merged SusDat table, as CSV |
| NORMAN S28, S98, S22 | `norman`, with `--name norman-s28`, `norman-s98`, `norman-s22` | Each list's CSV from the NORMAN Suspect List Exchange |
| The lists Mascope ships | `reference_seed`, then `reference_seed monoterpene-ro2-kang2021` | Nothing: they ship. The second list is opt-in |
| 28 CompTox lists | `comptox-<list>`, such as `comptox-pestactives` | Each list's CSV export from its page on the dashboard, or one CSV with a `list` and a `dtxsid` column that holds them all |
| CPDat v4.0 | `cpdat` | `cpdat_v4.0.zip` from EPA's figshare record ([DOI 10.23645/epacomptox.5352997](https://doi.org/10.23645/epacomptox.5352997)), as downloaded |
| peaky's registry | `peaky-registry` | The `members.csv.gz` that `peaky universe build` writes; [peaky](https://github.com/ultra-trace-systems/peaky) builds one from an overlay with no inputs |
| Kang 2024 | `monoterpene-hom-kang2024` | `peaky/data/peaklists/monoterpene_hom_kang2024.json` from peaky's repository |
| MCM v3.3.1 | not yet | Mascope cannot load it yet: its site's terms do not allow a copy without permission |

```sh
docker compose exec backend python -m mascope_backend.db.scripts.reference_sync comptox /data/DSSTox.csv --version 2025-12
for list in pestactives orgaphospest wikiinsecticides pyrethroids epahaps \
            natadb mmdbambair trirelease tirecrumb article95 anitmicrob2 \
            ubabiocides frfulllist flameretard pahlist motorfuels thsmoke \
            mmdbindoorair s13-eucosmetics epapestinertfrag fragrancebb \
            wikisolvents c10chloroparaff parisiii pfasstructv6 epahfr \
            prodwater naphtha; do
  docker compose exec backend python -m mascope_backend.db.scripts.reference_sync \
    comptox-$list /data/comptox-lists.csv --version 2026-12
done
docker compose exec backend python -m mascope_backend.db.scripts.reference_sync cpdat /data/cpdat_v4.0.zip --version 4.0
docker compose exec backend python -m mascope_backend.db.scripts.reference_sync peaky-registry /data/members.csv.gz --version 0.11.0b1
docker compose exec backend python -m mascope_backend.db.scripts.reference_sync monoterpene-hom-kang2024 /data/monoterpene_hom_kang2024.json --version 2024.2
```

- **The sources only peaky carries load universe-only:** the CompTox lists,
  `cpdat`, `peaky-registry` and `monoterpene-hom-kang2024`. They count and
  name compounds in the name universe and nowhere else. Stage A never matches
  them, annotation does not read them, they are not on **Reference lists**,
  and no target is built from them.
- **Each load ends with what the universe still lacks**, for example
  `Name universe: lacks 1 required source (mcm331)`, or says every source it
  requires is loaded.
- **A CompTox list and CPDat are DTXSIDs.** Each member takes its formula,
  InChIKey and name from the active `comptox` load. One the export does not
  hold, such as a mixture or a salt, or holds with a charged InChIKey, is
  skipped; the load says how many. After loading a new `comptox` export, load
  these again.
- **The licence gate below** decides which of their records may give a
  compound its name in the universe. A record it declines still counts.

#### MS/MS spectral libraries

The same script loads the open MS/MS libraries - MassBank, MoNA and GNPS - as
reference spectra, for the spectral-similarity ranking to score a sample's MS2
spectra against. Nothing reads them yet: loading one changes no annotation and
no assignment.

```sh
docker compose exec backend python -m mascope_backend.db.scripts.reference_sync massbank /data/MassBank-data-2026.03.tar.gz --version 2026.03
```

- `massbank` reads the source archive of a
  [MassBank-data release](https://github.com/MassBank/MassBank-data/releases)
  as downloaded, `mona` a MoNA MSP export (unzipped), `gnps` a GNPS library
  MGF.
- Each load is versioned, and `--stage`, `--prune` and `--name` work as for
  any source. Load two exports of one library under names of their own, such
  as `--name mona-positive`.
- A library cannot be loaded under the name of a compound source, nor a
  compound source under a library's: the load is refused before it starts.
- The window, radical and polarity flags are refused: Stage A never matches a
  spectrum.
- The load reports how many records it left out and why: MS1 or MS3 records,
  predicted (in-silico) spectra, records without a precursor.
- A loaded library is not a reference list. It does not show on
  **Reference lists** or in `GET /api/reference/sources`, and its name answers
  404 on `GET /api/reference/sources/{name}/compounds`. To check that a load
  landed, run `mascope reference status` (monorepo checkouts only), which lists
  spectral loads with their spectrum counts.

Every spectrum keeps the licence its record states. Any of the three libraries
can hold spectra a commercial deployment may not use:

- MassBank's records include non-commercial ones (`CC-BY-NC`, `CC-BY-NC-SA`).
- A MoNA export of MassBank's records keeps those tags.
- GNPS tags every spectrum it imported from another library, MassBank's
  included, `gnps-unstated`.
- A record that states no licence is tagged `massbank-unstated`,
  `mona-unstated` or `gnps-unstated`.

An `-unstated` tag means the terms are unknown, not that they are open. The
licence gate below is Stage A's and does not apply to spectra.

### Reference licence gating

Every mirrored record carries a licence **tag** - a short exact string, not a
licence document. The registered adapters carry seven distinct tags between
them, and a hand-authored list can also set the tag per row, in which case the
row's own tag wins over the adapter's:

| Licence tag | Default for | Note |
|---|---|---|
| `Apache-2.0` | `peaky-registry` | universe only: names formulas in the name universe |
| `CC-BY-4.0` | `chebi`, `lipidmaps`, `monoterpene-hom-kang2024` | attribution required |
| `CC0` | `coconut`, `cpdat` | |
| `custom` | `custom`, `peaklist` | every hand-authored row with no `license` column of its own, and every row of a schema 1 list file |
| `hmdb-attribution` | `hmdb` | free with attribution; verify commercial terms first |
| `open` | `norman` | |
| `public-domain` | `comptox`, `comptox-<list>`, `pubchem` | `comptox-<list>` is the 28 CompTox lists |

`mascope reference sources` names each source's tag and `mascope reference
status` prints this whole table with the gate's verdict on each row (monorepo
checkouts only, like the rest of `mascope reference`). Those two read the
adapter registry, so they cannot fall out of date when a source is added - the
table above is written by hand and can, which is why the allowlist is worth
re-checking after an upgrade that adds a source.

**By default peak assignment matches against every active source, whatever its
licence.** That is the behaviour every deployment has always had, and it is
unchanged.

A deployment that must not match against some of them restricts assignment to
an allowlist of tags in the env's config toml. The gate is an **exact string
match** on the tag, so the allowlist has to name every tag you want kept -
anything left out is dropped, and dropped silently:

```toml
[backend]
# Declines HMDB, keeps the other six tags. An example, not a default.
reference_licenses = ["public-domain", "CC-BY-4.0", "CC0", "open", "Apache-2.0", "custom"]
```

Write it that way round - start from the full list and delete the tags you
decline - rather than allowlisting the two or three you had in mind. An
allowlist of `["public-domain", "CC0", "CC-BY-4.0"]` reads as harmless and
also drops every `norman` record, plus every hand-authored row that carries no
licence of its own - which on most deployments is the target list loaded with
`reference_sync custom` above.

Restart the backend to apply it (`mascope prod up`); no rebuild is needed -
this is backend-only and never reaches the browser. The gate gets applied at
the database stage of assignment: records whose licence is not listed are not
matched, so they never produce an identity, an alternative, or a score.
Annotation of a formula you look up by hand is *not* gated - that reads the
mirror directly - so removing a source from the gate is not the same as not
loading it. If you must not hold the data at all, do not ingest it.

Only add the line when you mean to restrict something. Narrowing the gate makes
assignment quietly find less, and nothing in the UI says why a peak went
unidentified. Two places do say so:

- `mascope reference status` (monorepo checkouts only, like the rest of
  `mascope reference`) prints the effective set and, for each active source,
  whether Stage A matches all, some, or none of its records. It reports the
  **per-record** licences, which the `custom` adapter lets a hand-authored list
  set per row, so a list can be partly matched. It then repeats the tag table
  above with each tag marked matched or not, so the tags an allowlist leaves
  out are named on screen - including tags belonging to a source this
  deployment has not loaded yet.
- Every assignment run records the set in force when it ran, as
  `reference_licenses` in the run's `config` - served by
  `GET /api/peak-assignments/sample/{id}/runs`, and by the SDK's
  `mascope.peak_assignments.list_runs(sample_id)`. `null` means the run was
  ungated. This is how you tell, months later, what a result was allowed to
  match - and it is the way to check the gate on a server, where
  `mascope reference` is not installed. The backend log names the set on each
  expansion too.

An empty list is refused at startup rather than honoured: `reference_licenses =
[]` reads like "no restriction" but would block every record. Delete the line
to allow every licence. The list is also not something an API client can set -
it is deployment configuration, so a caller cannot widen the gate its own run
is matched under.

### Upload size cap

A single resumable (tus) upload is capped at 5 GB by default, so one runaway
transfer cannot fill the disk. The cap applies **per upload** - it does not
limit how many files agents or users transfer in a day, only how large each
one may be. Instruments producing larger single files can raise it in the
env's config toml:

```toml
[meta]
tus_max_upload_gb = 20
```

Clients see the cap as the standard `Tus-Max-Size` header; an upload declared
larger than the cap is refused up front with HTTP 413.

The web uploader sizes its own client-side limit from the same setting, so
raising the cap lifts it for browser uploads too, on a stack restart and
nothing more - the frontend container publishes the runtime config it was
started with, on a pulled release image as much as on a local build (like
`peak_assignment`). The SDK and instrument-agent paths pick the new cap up on
the same restart.

The setting used to live under `[backend]`. A config toml that still has it
there keeps working - it is promoted to `[meta]` at startup with a warning -
but move it, because only the `[meta]` copy reaches the web app.

### Upload disk floor

The per-upload cap bounds one transfer; it does not bound how much disk several
concurrent uploads take together. A resumable upload is therefore also refused
at creation, with HTTP 507, when admitting it would leave less than
`tus_min_free_disk_gb` (10 GB by default, matching the disk monitor's own
threshold) free on the filesystem holding the upload spool.

The check counts three things against the free space: the size the new upload
declares, the floor, and what the uploads already in progress have declared
and not yet sent. With 30 GB free and the 10 GB floor, four uploads of 5 GB
are admitted and a fifth is refused, even before any of them has sent a byte.
The refusal says how much is free and how much is held for uploads in progress.
More can be held than is free, when something else has filled the disk since.
An upload stops counting when it completes, when its client cancels it, when
it is swept as abandoned (below), or when the backend restarts. Two backend
workers that admit an upload in the same instant do not see each other's, so
the floor can be overrun by at most one upload per worker.

The same setting governs the raw-file bundle a user downloads, which goes into
the same `temp/` ([Temp downloads](#temp-downloads)): it is not written when
the raw files it would hold, summed, would leave less than that free. A bundle
is checked against the free space alone, not against what uploads have yet to
send.

An mzML export (`POST /api/file/mzml`) writes there too. Its size is not known
before it is written, so it checks the free space alone before each file and
again as it writes: once less than `tus_min_free_disk_gb` is free, it stops,
removes what it wrote, and ends in the same 507 error notification. The
conversion of a file writes its first copy in one step, between two checks.
The free space can therefore go below the floor by one first copy for each
export running at the time, before those exports stop.

```toml
[backend]
tus_min_free_disk_gb = 20
```

Set it to `0` to disable the check, for uploads, bundles and mzML exports. A free space
the server cannot read never refuses either. The refusal happens before any
bytes move, and clients retry it, so a squeeze that clears on its own costs
nothing but a delay. A refused bundle ends in an error notification, and the
user asks again later. If uploads or bundles are being refused, free space on
`$MASCOPE_PATH` - see
[Disk space](#disk-space) for what grows there.

Upload spool entries left behind by clients that started an upload and never
finished it are deleted once they have gone 24 hours without progress, checked
whenever a new upload is admitted. Only untouched entries are swept, so a slow
multi-hour transfer is never reaped. Until then an abandoned upload holds the
space it declared. If uploads are refused while most of the free space is held
for uploads in progress, and none are running, restart the backend: that
empties the spool.

A creation carries no data: one sent with a request body is refused with HTTP
400, and the file's bytes follow in `PATCH` requests. The SDK, the File Agent
and the web app all work this way.

### Upload request limits

Uploads carry the same limits in nginx as the rest of `/api/`: 50 requests per
second per client address with a burst of 200, and 64 requests at a time. The
API and uploads draw on one shared budget. Past it nginx answers `429` with an
HTML page of its own, before the request reaches the backend.

A resumable upload sends one request per chunk, 20 MB from the web app and
50 MB from the SDK and the File Agent, one after the other, so a normal upload
stays far below the limit. Behind another proxy, all clients can share one
budget: see [hosting.md](hosting.md) for what to do then.

### Upload metadata

A resumable upload names its file in the tus `Upload-Metadata` header, and
the server needs two fields there: the file's name (`filename`, or `name`)
and its type (`filetype`, or `type`). The type is not used for processing,
but the upload library will not resume an upload without it. An upload
missing either field, or sending it empty, is refused at creation with HTTP
400, before any bytes move. The refusal names the missing field and its key,
for example `Upload-Metadata must carry the file type ('filetype')`.

The SDK's upload, and so the File Agent, sends `filename` and `filetype`,
and so does the web app. A refusal of this kind comes from another client,
such as a hand-written script. Fix it by sending the missing field;
`application/octet-stream` is a fine type for any raw file.

### Raw file download budget

`GET /api/sample/files/{id}/raw` serves a sample file's source data file, the
Orbitrap `.raw` or the TOF `.h5` it was converted from. One file runs to
hundreds of megabytes, so each account may start only so many of these
downloads in ten minutes. An API token's downloads count against the account
that owns it. The web app's single-file download goes through the same route
and counts too.

Past the budget the route answers `429 Too Many Requests` with a
`Retry-After` header: the seconds until the account's ten-minute window ends.
The count is kept in Redis, so it holds across backend workers.

The web app's **Download > Raw files** of a batch and **Download > Sample
file(s)** ask first through `POST /api/file/download/batch` and
`POST /api/file/download`. A request for several files writes them into one
zip in `temp/` ([Temp downloads](#temp-downloads)). These two routes read the
same `raw_download_limit` per ten minutes, in a count of their own that the
two share. The mzML export, `POST /api/file/mzml`, counts in that count as
well. Each request counts once, one file or many; the raw route's count is
apart from it. Past the budget they answer `429` with `Retry-After` too.
A request these routes refuse for access counts all the same.

The budget is `raw_download_limit`, 60 by default: 60 files on the raw route,
and 60 requests on the two download routes and the mzML export together. Set
it to `0` to turn it off on all four; then nothing is counted at all:

```toml
[backend]
raw_download_limit = 0
```

Keep the default on a server many people share: it keeps one script looping
over every file from taking the server's disk and network from everyone else.
A dedicated server whose data is copied off in bulk, say by a weekly script
with an API token, can raise it or turn it off. The window stays ten minutes;
only the count is a setting. Like the other `[backend]` settings it takes
effect on a restart.

### Legal and support links

The sign-in screen and the About tab of the home menu link a privacy
notice, terms of service and a support contact. The documents are published
outside the product, so the links are settings in the env's config toml. The
defaults are:

```toml
[meta]
privacy_notice_url = "https://ultratrace.eu/mascope/privacy"
terms_url = ""                                 # empty: no link is shown
support_url = "mailto:support@ultratrace.eu"
```

A deployment operated by someone other than Ultra Trace should point these at
its own privacy notice and support desk. An empty string hides a link. The
privacy notice and terms take an `http(s)://` URL and the support contact an
`http(s)://` or `mailto:` one; anything else is refused when the config loads,
naming the setting, rather than ending up in a link. Like the other `[meta]`
settings, a change takes a stack restart - the frontend container publishes the
runtime config it was started with.

The About tab also shows the licence and the notices - NOTICE together with
the third-party attributions. Those need no setting: each image generates its
own at build time (the npm packages in the web app's bundle; for the bundled
user documentation, the packages that build it and the assets vendored under
`docs/user/assets`, by the licence files kept beside them; the Python
distributions installed in the server image). A new vendored asset needs its
licence file next to it, or the docs build has nothing to carry for it.

### Deployment identity

Each deployment has an id that names it in the provenance of everything it
exports: the *Provenance* sheet of a batch's *Batch data* spreadsheet, and the
`df.attrs["provenance"]` of the frames the SDK's loaders return
(`GET /api/provenance`). Records are keyed by ids that are unique within one
deployment only, so the deployment id is what tells two deployments' exports
apart.

Nothing needs setting. On its first start the backend generates an id and
keeps it in `deployment.json` at the root of the env's filestore, and every
later start reads it back. The filestore is where the id belongs: it is
persistent in every deployment, and the [off-site backup](#backups) copies it
with the database dumps, so a restored deployment keeps its name. To choose
the name yourself, set it in the env's config toml:

```toml
[backend]
deployment_id = "example-lab"   # 1-64 letters, digits, ".", "_" or "-"
```

A configured id wins over the generated one and is read at start. It is part
of the env's config, which `mascope env sync` copies with the rest of the env,
so an env synced from one with a configured id reports that same id: leave
`deployment_id` unset on envs that are synced from one another.

Copying an env's data does not copy its generated id. `mascope env sync` and
the demo bundle leave `deployment.json` behind, so a synced env or a demo stack
keeps the id it has, or generates its own on its next start. A restore from
backup does bring it back - the point when the original is gone. A backup
restored beside an original that keeps running carries the original's id as
well: move the restored `deployment.json` aside before the copy's first start,
and it generates its own.

The file is never written over. If the backend finds it but cannot read an id
from it, it logs a warning at start and exports name no deployment until the
file is repaired, moved aside (the next start generates a new id), or
`deployment_id` is set.

The deployment id is also the namespace of the global ids an export gives its
records. Beside the dataset and batch ids it names - `inputs.dataset_id`,
`inputs.sample_batch_id` - the provenance carries `inputs.dataset_global_id`,
`inputs.sample_batch_global_id`, in the form

```text
<deployment_id>:<entity>:<local_id>     e.g. example-lab:sample_batch:V1StGXR8_Z5jdHi6
```

where `<entity>` is the record's table (`dataset`, `sample_batch`,
`sample_item`, `sample_file`, `target_collection`, `target_compound`,
`target_ion`) and `<local_id>` its id in this deployment. Neither a deployment
id nor an entity can hold a `:`, so a global id splits back into its three
parts. The format is stable: it is part of the provenance contract, and a
change to it would change the provenance version. A deployment with no id
gives no global ids rather than inventing a namespace. Only a key that holds
one id gains a global id: a list of ids, such as
`inputs.target_collection_ids`, has none.

A global id is only as unique as the deployment id in it. Two deployments
configured with the same `deployment_id` mint global ids that can name
different records with the same string: give every deployment whose exports
may meet a name of its own, and leave it unset where you have no reason to
choose one.

### Raw files time range

The **Raw files** list opens on the last 7 days of acquisitions. A deployment
can open it on another range with `acquisition_filter` in the `[frontend]`
section of the env's config toml. It is unset by default; the lines below are
examples:

```toml
[frontend]
acquisition_filter = { min = '2020-01-01T00:00' }   # a fixed range; max is optional too
# acquisition_filter = 'Last 30 days'              # or one of the list's presets
```

A string names a preset of the list's time selector, or a look-back of the
same form, such as `'Last 14 days'`. One that names neither is logged as a
warning, and the list opens on the default. The web app reads it at
start, so a change takes a stack restart.

### Where a deployment's settings live

| Path | What |
|---|---|
| `/etc/environment` | `MASCOPE_PATH`, `LD_PRELOAD` (read by the systemd units) |
| `/etc/mascope/update.env` | update window / grace / repo, update disk floor (chmod 600) |
| `/etc/mascope/disk-check.env` | disk-monitor thresholds + alert URL (chmod 600) |
| `$MASCOPE_PATH/.runtime/secrets/` | `postgres_password.txt`, `jwt_secret_key.txt`, `server_owner_secret_key.txt`, `mfa_encryption_key.txt`, TLS cert/key, `origin_pull_ca.pem`, `turnstile_secret_key.txt`, `backup.env` |
| `$MASCOPE_PATH/.runtime/database/backups/prod/` | database dumps (incl. pre-migration) |
| `$MASCOPE_PATH/.runtime/update/` | `state.json` (pending update), `status.log` |
| the env's filestore, `deployment.json` | the generated [deployment id](#deployment-identity), unless `[backend] deployment_id` is set |

## Troubleshooting

**Stack won't start.** `sudo systemctl status mascope.service`, then
`mascope prod ps` and `mascope prod logs backend`. Confirm Docker is up and the
secrets in `.runtime/secrets/` exist.

**The stack came back on a different release (e.g. after a reboot).**
`mascope prod doctor` shows this as `DRIFT`. The version a deploy selects comes
from the deployment checkout, so check `git -C "$(mascope path)" describe --tags`
and `systemctl cat mascope.service | grep WorkingDirectory` - a unit without a
`WorkingDirectory` runs from `/`, finds no repository, and falls back to
`latest` (re-run `./tooling/ubuntu.sh install` to fix it). The CLI logs a
warning whenever it cannot resolve a version and falls back:
`journalctl -u mascope.service | grep -i "rolling 'latest'"`.

**Update timer never fires / always fails.** `systemctl list-timers` to confirm
it is enabled; `journalctl -u mascope-update.service` for the reason. Exit 2 is
usually a stack that is down (the DB revision is read from the running Postgres)
or no network to reach the releases API. Exit 30 is *not* a failure - it means a
migration update is pending. Exit 40 is a wheel install's: an update is due
that only the newest release's CLI can apply. The unit handles it: it installs
the CLI named in `.runtime/update/cli-to-install` (`uv tool install
mascope-cli==<calver>`) and runs `mascope prod update --auto` again as a new
process. If that hand-over fails, the unit fails with exit 2 and the journal
says why; do the same two steps by hand. The second run asking for the same
CLI again means the unit's `mascope` is not a `uv tool install` of
`mascope-cli`.

**A migration update won't apply.** It waits for the maintenance window, the
grace period, or a confirm, and never applies while snoozed. Run
`mascope prod update --check` to see the classification and
`cat "$(mascope path)/.runtime/update/state.json"` for its `first_seen_at` /
`snooze_until` / `confirmed` state. `mascope prod update --confirm` applies it at
the next window. To take it now instead, deploy it by hand (check out the tag,
reinstall the CLI, `mascope prod update`), which also clears the record.

**`mascope prod db script` cannot find a mascope Python / lists no scripts.**
The scripts are discovered and run inside the backend container, so the stack
must be up: `mascope prod ps`, then `mascope prod up --detach`. The nightly
`mascope-assignment-prune.service` is affected the same way - a firing while
the stack is down fails, and the next one runs the pass again.

**A file was processed in an unexpected way** - samples missing, or peaks that
look like two measurements mixed together. `mascope file scans <file.raw>` lists
the file's scan streams, one per experiment of its acquisition method: what
each measured (polarity, scan range, scan mode, resolution), when, under which
scan event, and its strongest peaks, which usually include the reagent ions of
its chemistry. Two experiments that measure the same thing on paper - the same
range at another microscan count, or one scan definition repeated later in the
method - are listed apart, with the scan event closing each one's name. A
polarity with more than one MS1 stream is pooled into one peak list by
processing, and the command says so. It
reads a copy of the file on this machine, inside the backend container, so the
stack must be up.

**Acquisition times are hours off for files that were uploaded without a
timezone**, and their ingest appears to precede their acquisition. A raw file
records its acquisition time as the instrument PC's wall clock, with no
offset, and the server can only place it in UTC if the upload says which
zone that clock was in. An upload that reports none - the web app before it
reported the browser's zone, an SDK script, a File Agent older than zone
reporting - has the wall clock read in the converter's own zone, which is UTC
in the backend image. Such a file is stored with `utc_offset_source =
'guess'`, no `acquisition_timezone`, and a `datetime_utc` that is the wall
clock labelled UTC - two hours late in central European summer time. Such
rows keep arriving until every client of the site reports a zone; the rows
already stored are repaired by reading each wall clock in the zone the
instrument PC's clock is *set to* (its Windows time zone), which is not
always the zone the site is in - a PC whose clock is set to UTC needs no
repair, and naming the site's zone for it would shift every one of its rows:

```sh
# report what would change, without changing anything
MASCOPE_FIX_GUESSED_UTC_ZONE=Europe/Vienna mascope prod db script run fix_guessed_datetime_utc --skip-backup

# repair, with the pre-script backup
MASCOPE_FIX_GUESSED_UTC_ZONE=Europe/Vienna MASCOPE_FIX_GUESSED_UTC_APPLY=1 mascope prod db script run fix_guessed_datetime_utc
```

Read the dry run's evidence line before applying: it counts the rows that end
after their own registration time, as stored and as they would be after the
repair. A wall clock stored as UTC east of UTC shows as rows that end after
they were registered, which the repair clears; rows that are already right
show none, and a repair that creates such rows is in the wrong zone.
`MASCOPE_FIX_GUESSED_UTC_INSTRUMENT` narrows the run to one instrument, for a
server whose instruments' clocks are set to different zones, and
`MASCOPE_FIX_GUESSED_UTC_CREATED_MIN` / `_CREATED_MAX` (ISO instants) to a
window of registration time - rows that have no registration time (registered
before the column existed) fall outside any window and are counted as such.
The script repairs Orbitrap rows only: a guessed TOF row's `datetime_utc` is
already right, since its local time is the acquisition's UTC instant plus the
guessed offset, and it is that local column that is off. It touches only rows
guessed with a zero offset; a guessed row stored with another offset was
guessed in a real zone, or repaired by an earlier run, and is counted and left
alone, as is a row that carries a reported zone. A row already right in the
named zone, as a British winter file is, is not written. The instrument
function fitted from a repaired file is moved with it. Every apply writes a
ledger of the rows it changed, old and new value, to
`.runtime/env/<env>/repairs/` under the Mascope home, so a repair made in the
wrong zone can be found and undone row by row without restoring a dump. The
repair follows the converter's rule for the hour the clocks repeat or skip,
and names the rows that fall in one.

**Backend or frontend unhealthy after an update.** The updater stops and leaves
the stack in place (no automatic rollback), with the previous release's images
still on disk. Its message names the service that did not come up. For the
frontend, read `mascope prod logs frontend`: its entrypoint names a missing
certificate or a setting it refuses, and nginx names a certificate it cannot
load. A failed migration ends the same way: it stops `docker compose up` before
the backend starts. Investigate that, and an unhealthy backend, with
`mascope prod logs backend` (and `mascope prod logs db_init` for a migration):
a backend that runs but cannot reach Postgres or Redis says which in a
`Backend not ready - ...` line, and `mascope prod doctor` shows whether
`postgres` and `redis` themselves are up.

Once the cause is fixed, run the same update again with
`mascope prod update --version v<new>`, not `mascope prod up`. A checkout moves
to the new release only when an update succeeds. Until then `mascope prod up`
and a reboot start the previous release, on a database the new one may already
have migrated.

To roll back manually: if a migration ran, first stop the app
(`mascope prod docker stop backend file_converter`) and restore the
pre-migration dump (`mascope prod db backup list`, then
`mascope prod db restore <dump> --yes`). The restore is refused while the app
runs, and first takes a safety dump of the migrated database, which needs free
disk; `--skip-backup` leaves it out ([Restoring](#restoring)). Then redeploy
the previous release with
`mascope prod update --version v<previous>`. A release older than v1.17.0 is
the exception: check its tag out and reinstall the CLI from it first, as
[Manual update](#manual-update) shows, then run that same command. Before
those two steps it is refused: the current checkout's compose file asks the
backend for `GET /ready`, a route releases before v1.17.0 do not have, so their
backend would never read healthy. A wheel install meets none of this: it
deploys only its own release. The timer will not apply the
failed release again: `--auto` records the failure and holds that release, and
`mascope prod doctor` reports it as failed. Each timer run exits 2 until you
act: `mascope prod update --snooze <days>` quiets it while you wait for a
fixed release, which the timer then applies as usual, and
`mascope prod update --confirm` retries the failed release at the next window.

**Two-factor codes stopped working for everyone** (typically after a rebuild or
a restore onto a fresh host). The seeds in the database no longer decrypt:
`mfa_encryption_key.txt` is missing, or is not the file the seeds were
encrypted under. Recovery codes still work. Put the original key file back and
restart the backend; if it is gone for good, each enrolled account signs in
with a recovery code (or is reset - see
[Two-factor authentication](#two-factor-authentication)) and enrols again.
