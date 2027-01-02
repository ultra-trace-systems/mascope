# Mascope systemd units

The systemd units that run a Mascope deployment. `mascope prod units install`
templates and installs all of them, filling in the deploy user, the runtime
home and the `mascope` binary that runs it; `tooling/ubuntu.sh install` calls
it. You normally don't touch them by hand. A wheel install gets the same files
bundled in the CLI (`tooling/cli/src/mascope_cli/data/systemd/`, kept
identical by `tooling/cli/tests/test_package_data.py`): change them here and
copy them there. For the full operations story see
[docs/maintaining.md](../../docs/maintaining.md).

| File | Installed as | Enabled by the install? | Purpose |
|---|---|---|---|
| `mascope.service` | `mascope.service` | yes | Bring the stack up on boot (`prod up --detach`) / down on stop. |
| `mascope-update.service` | `mascope-update.service` | no (oneshot, run by the timer) | One unattended update pass (`mascope-update.sh`). |
| `mascope-update.sh` | `/usr/local/lib/mascope/mascope-update.sh` | - | Runs `prod update --auto`; on a wheel install's exit 40, installs the CLI it names and runs `--auto` again. |
| `mascope-update.timer` | `mascope-update.timer` | **no - opt-in** | Fire the update service nightly. |
| `update.env.example` | `/etc/mascope/update.env` (chmod 600) | seeded once | Update window / grace / tracked repository. No credentials: release discovery uses the public GitHub API. |
| `mascope-disk-check.service` | `mascope-disk-check.service` | no (oneshot, run by the timer) | One disk-space check (`tooling/disk-check.sh`). |
| `mascope-disk-check.timer` | `mascope-disk-check.timer` | **yes - on by default** | Fire the disk check every 15 minutes. |
| (see `tooling/disk-check.env.example`) | `/etc/mascope/disk-check.env` (chmod 600) | seeded once | Disk thresholds + optional alert URL. |
| `mascope-assignment-prune.service` | `mascope-assignment-prune.service` | no (oneshot, run by the timer) | One retention pass over peak-assignment runs (`prod db script run prune_peak_assignment_runs`). |
| `mascope-assignment-prune.timer` | `mascope-assignment-prune.timer` | **yes - on by default** | Fire the retention pass nightly at 03:30. |
| `prune.env.example` | `/etc/mascope/prune.env` (chmod 600) | seeded once | Retention overrides (keep-per-sample, grace hours). |

`bench-baseline.service` and `bench-baseline.timer`, and
`bench-truth.service` and `bench-truth.timer`, are not a deployment's: they
are user units of the box the assignment bench runs on, which make develop's
baseline card every night and its truth card every week. `mascope prod units
install` leaves them out; `docs/dev/assignment_bench.md` ("Operations")
installs them.

The `.service` files template `@@USER@@`, `@@MASCOPE_BIN@@`,
`@@MASCOPE_PATH@@`, `@@DISK_CHECK@@` and `@@UPDATE_SCRIPT@@`; `MASCOPE_PATH`
and `LD_PRELOAD` come from `/etc/environment`, matching how `ubuntu.sh`
provisions the box. The install copies `mascope-update.sh` to
`/usr/local/lib/mascope`, and on a wheel install `disk-check.sh` too: a
rollback to an older CLI, another Python minor or a checkout of an older
release would otherwise take the file from under the unit. A checkout's disk
check runs its `tooling/disk-check.sh` in place, which every release has.
`remove` deletes the copies.

`@@MASCOPE_PATH@@` fills the `WorkingDirectory`, which is not cosmetic: systemd
otherwise starts a unit in `/`, and a deploy launched outside the checkout
cannot read which release tag is checked out - it would deploy the rolling
`latest` images instead. After changing any unit here, re-run
`mascope prod units install` (or `./tooling/ubuntu.sh install`) on the server;
a release update does not rewrite the installed units.

## Enabling auto-updates

Auto-updates are installed **disabled** so a fresh server stays quiet until you
opt in. No credentials are needed - release discovery uses the public GitHub API
over HTTPS. Just enable the timer, optionally adjusting the window/grace first:

```sh
sudoedit /etc/mascope/update.env          # optional: window / grace
sudo systemctl enable --now mascope-update.timer
```

`--auto` tracks the newest GitHub release tag (`vX.Y.Z`) automatically.

## What each `--auto` run does

- **Up to date** - nothing.
- **Fast update** (new images, no migration) - applied inside the maintenance
  window (`MASCOPE_UPDATE_WINDOW`), then health-checked. A failed health check
  alerts and stops; it never rolls back automatically.
- **Migration update** (downtime) - recorded and reported (exit 30). Applied at
  the next window once the grace period elapses (`MASCOPE_UPDATE_GRACE_DAYS`,
  default 7) or an operator confirms it, unless snoozed.

Steer a pending migration update:

```sh
mascope prod update --check        # classify the pending update, apply nothing
mascope prod update --confirm      # apply at the next window (skip the grace wait)
mascope prod update --snooze 7     # postpone it 7 days
```

## The disk-space monitor

A full disk is the one failure that takes the stack down *and* can corrupt
Postgres on the way - so unlike auto-updates, the disk check is **enabled by
default**. Every 15 minutes (cheap, and deleting nothing)
`mascope-disk-check.timer` runs `tooling/disk-check.sh`, which measures the
`.runtime` filesystem, each env's filestore when it is a symlink to a volume
of its own, and docker's image store, and alerts when any of them drops below
**either** threshold:

- `MIN_FREE_GB` (default 10) - absolute floor, the "about to crash" signal;
- `MIN_FREE_PCT` (default 10) - percentage floor, the earlier warning (set `0`
  to disable on very large disks).

It also warns when a filesystem is **filling fast enough to reach that floor
within `MIN_DAYS_TO_FLOOR` days** (default 30; `0` disables). Each run appends
the free space to `$MASCOPE_PATH/.runtime/disk-check/history.tsv` (kept to 60
days, written under a lock so overlapping runs cannot lose a sample), fits
GiB/day over the last 7 and 30 days, and logs the rates and the projection on
every line:

```
[disk-check] FILLING: state (.runtime) (/) has 400.0 GiB / 40% free; rate +19.0 GiB/day (7d), +18.6 GiB/day (30d); 100.0 GiB floor in ~16 days, full in ~21 days (warns under 30 days)
```

Rates start after a day of history. `mascope prod doctor` reads the same
history file for its own projection.

With no configuration it only logs to the journal. Set `HEALTHCHECK_URL` in
`/etc/mascope/disk-check.env` to get paged when a filesystem is below the
floor, and `HEALTHCHECK_FILLING_URL` - a **second** check - to get paged for
the fill-rate warning, down while a filesystem is projected to reach the floor
or is below it. They are kept apart because healthchecks.io notifies on
a change of state: one check already down for the warning would say nothing
when the floor is actually crossed. Without the second check the warning is
journalled and recorded as a `/log` event on the first, which notifies no one.
The service treats exit 1 (a filesystem is low or filling) as expected, so
systemd does not pile a `failed` unit on top of an alert the operator is
already handling. Full operator docs:
[docs/maintaining.md](../../docs/maintaining.md) -> Disk space.

## The assignment-run retention pass

Peak assignment writes one ledger row per observed peak per run and never
supersedes old runs on its own, so `peak_assignment` grows without bound
wherever assignment is re-run. The retention timer is therefore **enabled by
default**: nightly it keeps the newest 2 completed runs per sample and drops
the rest, plus terminal failed runs past a 24 h grace (in-flight runs are
protected by a longer, floored grace). It deletes only superseded derived data
- assignments are recomputable by re-running assignment - and runs whether or
not the `peak_assignment` feature flag is on, since ledgers written before
opting out still age out; with an empty table the pass is one cheap query.
Tune the policy in `/etc/mascope/prune.env`, or disable with
`sudo systemctl disable --now mascope-assignment-prune.timer`. Full operator
docs: [docs/maintaining.md](../../docs/maintaining.md) -> Reclaiming
assignment runs.

## Inspecting

```sh
systemctl list-timers mascope-update.timer mascope-disk-check.timer mascope-assignment-prune.timer
journalctl -u mascope-update.service
journalctl -u mascope-disk-check.service         # disk check history
cat "$MASCOPE_PATH/.runtime/disk-check/history.tsv"  # free-space samples behind the fill rate
journalctl -u mascope-assignment-prune.service   # retention pass history
cat "$MASCOPE_PATH/.runtime/update/status.log"   # applied / pending history
cat "$MASCOPE_PATH/.runtime/update/state.json"   # the current pending update
```
