"""
Runtime configuration models and loaders.

Defines Pydantic models for Mascope runtime configuration, including
global settings, module-specific options, and infrastructure dependencies.
Handles loading and validation of .mascope.toml configuration files with
three-layer overlay system.
"""

from __future__ import annotations

import os
import re
import tomllib
import typing
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationInfo, field_validator


if typing.TYPE_CHECKING:
    from mascope_runtime import Runtime


# PYDANTIC MODELS

# Note: all relative paths like `./foo/bar` are resolved relative
# to the runtime environment active, which defaults to
#    $MASCOPE_PATH/runtime/env/default

type LogLevel = Literal[
    "trace", "debug", "info", "success", "warning", "error", "critical"
]

# A `%` that does not start an escape: fine for a browser's URL parser, fatal
# for decoding the address back out of a mailto: link.
_STRAY_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")

#: What a deployment id may be made of (`backend.deployment_id`). The id is
#: written into every export's provenance and compared by whatever reads those
#: exports, so it is kept to characters no file name, URL or CSV cell needs to
#: quote, and free of `:`, so that it can stand as the prefix of another
#: identifier without ambiguity. The backend's generated ids satisfy it too.
DEPLOYMENT_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

#: The file, at the root of an env's filestore, that keeps the id the backend
#: generated for its deployment (`mascope_backend.deployment`). The CLI's tools
#: that copy a filestore between deployments leave it behind under the name
#: `mascope_cli.runtime` gives it: the published CLI also runs against runtimes
#: that predate this name, so it keeps its own copy, which a CLI test pins equal.
DEPLOYMENT_FILE = "deployment.json"


def _link_problem(url: str) -> str | None:
    """
    Why ``url``, already known to carry an allowed scheme, is no usable link.

    The web app parses the value with the browser's URL parser and hides a link
    it cannot read, so anything that parser would refuse - no host, a broken
    port or IPv6 literal - has to be refused at load instead, where the setting
    can be named. Whitespace and stray ``%`` signs are refused too: a browser
    would repair some of them, but they are typos, not what anyone meant.

    :return: A short reason, or ``None`` when the link is usable.
    """
    if re.search(r"[\s\x00-\x1f\x7f]", url):
        return "it contains whitespace or a control character"
    if _STRAY_PERCENT.search(url):
        return "a % that is not followed by two hex digits"
    if url.lower().startswith("mailto:"):
        return None if url[len("mailto:") :].split("?")[0] else "no address"
    try:
        parts = urlsplit(url)
        parts.port  # raises on a port that is not a number in range
    except ValueError as error:
        return str(error)
    return None if parts.hostname else "no host"


class MetaConfig(BaseModel):
    """
    Global configuration options shared across all  modules.
    """

    log_level: LogLevel | None = None  # global log level to print to terminal at
    description: str = "Mascope configuration"  # Description for `mascope env list`
    api_port: int = 8090  # API port
    filestore: str = r"./filestore"  # filestore path
    # Peak-centric assignment (docs/dev/peak_assignment_paradigm.md). Off by
    # default: a deployment opts in, and targeted matching is unaffected either
    # way - it coexists rather than being replaced. The backend reads it via
    # `peak_assignment_enabled()` and the frontend via `runtime.meta`, so one
    # switch gates both sides. Off means the pre-assignment behaviour: no
    # assignment at sample ingest, no assignment views, and the API write routes
    # answering 403.
    peak_assignment: bool = False
    # Whether a newly processed sample is assigned as it arrives (the database
    # stage only). Subordinate to `peak_assignment`: with the feature off nothing
    # assigns at ingest whatever this says. Off, the feature stays available -
    # views, on-demand runs, imports - without the per-sample cost of assigning
    # everything the instrument acquires: one ledger row and one batch-peak
    # occurrence per detected peak, about 1 KB per peak, which the retention
    # pass never reclaims. Read by the backend via `peak_assignment_on_ingest()`.
    peak_assignment_on_ingest: bool = True
    # Ceiling on the detected-peak count of a sample assigned at ingest. A
    # denser sample is logged and left for an explicit run: at about 1 KB per
    # peak, one very dense acquisition is hundreds of megabytes of ledger
    # written unasked. 0 disables the ceiling. Read by the backend via
    # `peak_assignment_ingest_max_peaks()`.
    peak_assignment_ingest_max_peaks: int = Field(default=100_000, ge=0)
    # Which ledger an ingest-time assignment writes. "batch" (the default) folds
    # the sample into the batch peaks and writes no per-sample run: one member
    # row of some 200 bytes per detected peak, and the Sample view is served
    # from the batch ledger. "sample" writes a per-sample run as well and folds
    # it - about a kilobyte per detected peak, most of it placeholders for
    # peaks nothing assigned - which is what an explicit run on a sample
    # writes anyway. Read by the backend via `peak_assignment_ingest_ledger()`.
    peak_assignment_ingest_ledger: Literal["sample", "batch"] = "batch"
    # Size cap (in gigabytes) for a single resumable (tus) upload, advertised
    # to clients as Tus-Max-Size and enforced at upload creation. Applies per
    # upload: it does not limit how many files a client may transfer, only how
    # large each one may be. Lives here rather than in [backend] because both
    # sides need it - the backend enforces it, and the web uploader sizes its
    # own client-side restriction from it via `runtime.meta` (a cap only the
    # backend knew about meant a browser refusing files the server would have
    # accepted). Must be at least 1: a zero or negative cap rejects every
    # upload. A value still under [backend] is promoted by
    # `migrate_legacy_options()`.
    tus_max_upload_gb: int = Field(default=5, ge=1)
    # Legal and support links the web app shows on the sign-in screen and in
    # its About tab. Configuration rather than constants, because the
    # documents are published outside this repository and a deployment someone
    # else operates has its own privacy notice and support desk. Only the web
    # app reads them, via `runtime.meta` (src/lib/about.js, which repeats these
    # defaults for a runtime published by an older CLI). An empty string hides
    # the link; no terms of service are published yet, hence no default.
    privacy_notice_url: str = "https://ultratrace.eu/mascope/privacy"
    terms_url: str = ""
    support_url: str = "mailto:support@ultratrace.eu"

    @field_validator("privacy_notice_url", "terms_url", "support_url")
    @classmethod
    def _link_scheme(cls, value: str, info: ValidationInfo) -> str:
        """
        Refuse anything but a web URL (or, for support, a mail address).

        The value lands in an ``href`` on the sign-in screen, where a
        ``javascript:`` URL would run in the app's own origin, and a bare
        ``example.org/privacy`` would quietly resolve against the app instead
        of leaving it. A value with the right scheme that the browser still
        cannot parse, such as ``https://`` alone, would silently hide the link.
        Failing at load names the setting instead.
        """
        value = value.strip()
        if not value:
            return value
        schemes = ["https://", "http://"]
        if info.field_name == "support_url":
            schemes.append("mailto:")
        if not value.lower().startswith(tuple(schemes)):
            raise ValueError(
                f"{info.field_name} must start with {', '.join(schemes)} "
                f"or be empty to hide the link, not {value!r}"
            )
        problem = _link_problem(value)
        if problem:
            raise ValueError(
                f"{info.field_name} is not a usable link ({problem}): {value!r}"
            )
        return value


class DatabaseConfig(BaseModel):
    """
    PostgreSQL database configuration — connections, pool, engine and server tuning.

    NOTE: Connection pool settings are per-worker: total possible connections
    across all workers must stay under PostgreSQL max_connections (default 100).
    See postgres README.md for tuning parameter explanations.

    """

    # --- Connection ---
    host: str = "localhost"  # dev default, in prod the host is postgres container name
    port: int = 5432
    database: str = "mascope"  # Base name - actual will be mascope_{env}
    user: str = "mascope_user"  # password loaded via secret

    # --- Docker ---
    container_name: str = (
        "postgres"  # base name, actual will be mascope_{mode}_postgres
    )
    # Mount base names — must match compose bind mount targets
    backups_mount: str = "backups"
    transfer_mount: str = "transfer"
    # /dev/shm tmpfs size. NOT a postgres flag — applied via compose shm_size field.
    # Must be >= shared_buffers + ~2GB. Uses Docker format: m/g (not MB/GB).
    shm_size: str = "1g"

    # --- SQLAlchemy pool (per worker) ---
    pool_size: int = 3  # Base pool size - persistent connections kept open per worker
    max_overflow: int = (
        2  # Additional overflow connections allowed per worker under load
    )
    pool_timeout: int = (
        30  # Seconds to wait for available connection before raising timeout error
    )
    pool_pre_ping: bool = (
        True  # Health check connection before use (prevents stale connections)
    )
    expire_on_commit: bool = False  # Keep loaded objects accessible after commit

    # --- PostgreSQL: connections ---
    # Server-side connection cap. Must exceed
    # workers x (pool_size + max_overflow) + ~10 headroom for
    # superuser_reserved_connections (3), db_init, backups and psql sessions.
    max_connections: int = 100

    # --- PostgreSQL: memory ---
    shared_buffers: str = "512MB"  # primary data cache; 25% RAM on prod
    effective_cache_size: str = (
        "4GB"  # planner hint only, no allocation; 75% RAM on prod
    )
    work_mem: str = "32MB"  # per sort/hash-join op per connection
    maintenance_work_mem: str = "512MB"  # VACUUM, CREATE INDEX, pg_restore
    autovacuum_work_mem: str = "-1"  # -1 = inherit maintenance_work_mem
    wal_buffers: str = "16MB"  # WAL shared memory buffer; 16MB is practical ceiling

    # --- PostgreSQL: checkpoints and WAL ---
    min_wal_size: str = "512MB"  # minimum WAL retained on disk
    max_wal_size: str = "2GB"  # WAL ceiling before forced checkpoint
    checkpoint_completion_target: float = (
        0.9  # spread checkpoint writes over 90% of interval
    )
    wal_compression: str = "on"  # zlib WAL compression; lz4 requires build flag

    # --- PostgreSQL: planner ---
    effective_io_concurrency: int = (
        200  # concurrent I/O requests; 200 for SSD/NVMe, 1 for HDD
    )
    random_page_cost: float = (
        1.1  # relative cost of random vs sequential read; 1.1 for SSD
    )
    default_statistics_target: int = (
        100  # planner histogram depth; raise for skewed distributions
    )
    jit: str = "off"  # JIT compilation; off for mixed/short-query workloads

    # --- PostgreSQL: autovacuum ---
    autovacuum_max_workers: int = 3  # parallel autovacuum workers

    # --- Dumps (pg_dump) ---
    # Value for pg_dump --compress: a level ("0".."9") or method:level
    # ("zstd:1", "lz4"; PG16+ client). Empty = pg_dump's default (moderate
    # gzip). "0" (uncompressed) dumps considerably faster — the gzip stage is
    # the usual single-core bottleneck — and lets restic deduplicate
    # consecutive dumps in the off-site backup repository; dumps take more
    # local disk, so pair with a short local retention on large databases.
    dump_compression: str = ""

    @field_validator("shm_size")
    @classmethod
    def validate_shm_size_format(cls, v: str) -> str:
        """Reject PostgreSQL-format values (MB/GB) — Docker only accepts m/g."""
        if not re.fullmatch(r"\d+[bkmg]", v.lower()):
            raise ValueError(
                f"shm_size must use Docker format (e.g. '1g', '256m'), got '{v}'. "
                "See postgres README.md."
            )
        return v.lower()

    def get_postgres_container_name(self, mode: str) -> str:
        """
        Get mode-qualified postgres container name.

        :param mode: Runtime mode ('dev'/'prod')
        :return: e.g. 'mascope_dev_postgres', 'mascope_prod_postgres'
        """
        return f"mascope_{mode}_{self.container_name}"

    def get_postgres_database_name(self, env_name: str) -> str:
        """
        Get environment-specific database name.

        :param env_name: Runtime environment name (e.g., 'default', 'test-env')
        :return: Database name like 'mascope_default' or 'mascope_test_env'
        """
        # Sanitize env name for PostgreSQL (replace hyphens with underscores)
        safe_env = env_name.replace("-", "_").replace(" ", "_")
        return f"{self.database}_{safe_env}"

    def get_postgres_url(self, password: str, env_name: str) -> str:
        """
        Build PostgreSQL async URL (asyncpg driver).

        :param password: Database password
        :param env_name: Runtime environment name
        :return: PostgreSQL async connection URL
        """
        db_name = self.get_postgres_database_name(env_name)
        return f"postgresql+asyncpg://{self.user}:{password}@{self.host}:{self.port}/{db_name}"

    def get_postgres_url_sync(self, password: str, env_name: str) -> str:
        """
        Build PostgreSQL sync URL (psycopg2 driver) - used by Alembic.

        :param password: Database password
        :param env_name: Runtime environment name
        :return: PostgreSQL sync connection URL
        """
        db_name = self.get_postgres_database_name(env_name)
        return f"postgresql+psycopg2://{self.user}:{password}@{self.host}:{self.port}/{db_name}"

    def get_backups_dir(self, mode: str) -> Path:
        """
        Resolve the host-side backups directory for the given mode.

        Matches the compose bind mount:
            ${MASCOPE_PATH}/.runtime/database/backups/{mode}:/{backups_mount}

        :param mode: Runtime mode ('dev' or 'prod').
        :type mode: str
        :return: Absolute path to .runtime/database/backups/{mode}/.
        :rtype: Path
        """
        return (
            Path(os.environ["MASCOPE_PATH"])
            / ".runtime"
            / "database"
            / "backups"
            / mode
        )

    def get_transfer_dir(self, mascope_path: str | None = None) -> Path:
        """
        Resolve the host-side transfer directory.

        Shared between dev and prod postgres containers. Matches the compose
        bind mount:
            ${MASCOPE_PATH}/.runtime/database/transfer:/{transfer_mount}

        :param mascope_path: Override for `MASCOPE_PATH`. When `None`, reads
                            from the environment variable. Pass a remote
                            machine's path (queried via SSH) to construct
                            the equivalent path on that machine.
        :type mascope_path: str | None
        :return: Absolute path to `.runtime/database/transfer/`.
        :rtype: Path
        """
        base = mascope_path or os.environ["MASCOPE_PATH"]
        return Path(base) / ".runtime" / "database" / "transfer"

    def get_backups_mount(self) -> str:
        """
        Container mount point for the backups directory (e.g. '/backups').

        :rtype: str
        """
        return f"/{self.backups_mount}"

    def get_transfer_mount(self) -> str:
        """
        Container mount point for the transfer directory (e.g. '/transfer').

        :rtype: str
        """
        return f"/{self.transfer_mount}"


class ModuleConfig(BaseModel):
    """
    Base class for module-specific configuration; every  module
    shares these configuration options.
    """

    name: str  # name of the module, e.g. 'backend'
    color: str | None = "white"  # color for logging tag
    tags: list[str] | None = []  # module groups to which the module should belong *
    log_path: str | None = "./logs"  # path where to print log files
    log_level: LogLevel | None = None  # module log level to print to terminal at
    run: str | None = None  # command to run the module, if any

    # * module groups allow you to easily run multiple modules.
    # For example, a common scenario is testing Orbitrap acquisition
    # workflows. For example, with the default `base.mascope.toml`
    # configuration, running `mascope dev run orbi` will spin up
    # the backend, frontend, file-converter and file-agent modules.


class RedisConfig(BaseModel):
    """
    Redis infrastructure configuration.
    """

    host: str = "localhost"
    port: int = 6379
    container_name: str = "redis"  # base name

    def get_redis_container_name(self, mode: str) -> str:
        """
        Get mode-qualified redis container name.

        :param mode: Runtime mode ('dev'/'prod')
        :return: e.g. 'mascope_dev_redis', 'mascope_prod_redis'
        """
        return f"mascope_{mode}_{self.container_name}"

    def get_redis_url(self) -> str:
        """Build Redis URL from host and port."""
        return f"redis://{self.host}:{self.port}"


class BackendConfig(ModuleConfig):
    """
    Backend module specific configuration options
    """

    container_name: str = "backend"  # base name
    database: DatabaseConfig = DatabaseConfig()
    filestreams: str = r"./filestreams"  # path to the file streams folder
    redis: RedisConfig = RedisConfig()
    workers: Literal["auto"] | int = "auto"  # uvicorn workers, auto -  half cpu cores
    # Free space (in gigabytes) that must remain on the tus spool's filesystem
    # once a resumable upload is admitted. `meta.tus_max_upload_gb` bounds one
    # transfer; it does not bound N concurrent ones, so admission also refuses
    # a creation that would eat into this reserve. Backend-only (the browser
    # never needs it), and the default matches MIN_FREE_GB in
    # tooling/disk-check.sh so uploads start being refused around the point the
    # disk monitor already alerts. A raw-file bundle zipped for download into
    # the same temp/ is held to it too, by its members' summed size. 0
    # disables the check.
    tus_min_free_disk_gb: int = Field(default=10, ge=0)
    # How many source data files (the `.raw` or `.h5` a sample file was
    # converted from) one account may start downloading in ten minutes, API
    # tokens included. Past it the raw download answers 429 with Retry-After.
    # The same number bounds the requests of POST /api/file/download and
    # /api/file/download/batch, one file or a zip of many each, in a count the
    # two share. 0 means no limit: nothing is counted.
    raw_download_limit: int = Field(default=60, ge=0)
    # Lowest role required to hold a second authentication factor, by name
    # ("guest" covers everyone, "admin" only admins and owners). Unset means no
    # account is required to enrol. Validated by the backend at startup, which
    # refuses to start on a name that is not a role - see
    # api/new/auth/mfa/policy.py. Typed loosely here because this library must
    # not depend on the backend's role table.
    mfa_required_min_role: Optional[str] = None
    # Refuse bearer tokens for the pairable agent services (file-agent,
    # instrument-agent, tof-agent, export-agent) unless the token is bound to
    # a registered device. Off by default: tokens issued before the device
    # registry keep working until the deployment has (re-)paired every agent
    # machine and turns this on. Pairing binds new tokens to a device
    # automatically.
    require_device_tokens: bool = False
    # What an m/z calibration below the quality bar does. "warn" (the
    # default) stores it verified with its reasons, so matching and peak
    # assignment run on it and the sample browser badge shows it amber;
    # "enforce" stores it unverified, which keeps the sample out of both until
    # it is recalibrated or an operator accepts the fit. Warn first, look at
    # which ionization modes the badge flags (usually a calibration collection
    # whose calibrants disagree), fix them, then enforce. Takes effect on
    # restart and applies to calibrations from then on; stored records keep
    # the verdict they were given.
    calibration_quality_gate: Literal["warn", "enforce"] = "warn"
    # Method bindings: what an acquisition method, seen running a chemistry
    # once, does for the files that follow it. "shadow" (the default) learns
    # a binding from every file that routes on a stronger rung - a person's
    # choice or its filename token - and routes nothing on what it learned;
    # "off" records nothing; "route" also binds a file NO TOKEN NAMES to the
    # chemistry its acquisition method has been seen running, instead of
    # parking it for someone to choose.
    #
    # "route" can only ever affect a file that parks today. It sits BELOW the
    # filename token, so a file a token names is bound exactly as before, and
    # a method seen running two chemistries is skipped. Switched on per site:
    # on the production fleet nearly all of what it gains is at the sites
    # whose file names carry no token at all. See
    # docs/dev/ingest_routing_and_splitting.md section 5.3.
    method_binding: Literal["off", "shadow", "route"] = "shadow"
    # Chemistry detection: what each MS1 polarity's spectrum names by its
    # reagent ions, read as a file is bound or parked. "audit" (the default)
    # stores the detector's call on the file beside the rung and mode that
    # bound it, and binds nothing: no file is routed, calibrated or matched
    # any differently. "off" stores nothing. It reads the polarity's peak list
    # once more per file, a fraction of a second.
    #
    # The audit is how the detector earns rung 5 of the binding ladder: its
    # calls are compared with the bindings on the corpus and on each server
    # before it may bind a file nothing else binds. See
    # docs/dev/ingest_routing_and_splitting.md section 5.4.
    chemistry_detection: Literal["off", "audit"] = "audit"
    # Composite scan streams: how a raw Orbitrap file is processed whose
    # acquisition method runs more than one experiment in a polarity, most
    # often several scan ranges of one chemistry. True (the default) detects
    # the peaks of each experiment over its own scans and stitches their
    # ranges into one spectrum per polarity: each m/z is read from the range
    # that owns it, averaged over that range's own scans, and each range is
    # calibrated and fitted an instrument function of its own
    # (docs/dev/ingest_routing_and_splitting.md, section 4.5). Such a file
    # gets one sample per polarity, which reads the stitched spectrum.
    #
    # False pools every MS1 scan of a polarity into one peak list, so each
    # ion is divided by the scans of all the experiments, those that never
    # measured it included. A deployment sets it false only to keep what it
    # acquires comparable with a pooled history: a batch that mixes pooled
    # and stitched files of one method shows a step where they meet.
    #
    # A file with one experiment in each polarity - nearly every file - is
    # processed exactly as before whichever way this is set, and so is one
    # whose streams in each polarity only run the same scan ranges at the
    # same microscans: an experiment run again, or a resolution changed part
    # way through. A file already converted keeps what was decided for it
    # then: rebuilding a store goes by that decision and never by this
    # setting. An explicit re-processing decides again, so this applies to
    # files converted from then on and to files re-processed from then on.
    #
    # Read where a decision is made, when the process starts: by the file
    # converter for a file's first conversion, and by the backend for a
    # re-processing.
    composite_scan_streams: bool = True
    # The axis fingerprint of a raw Orbitrap file: the m/z offset its mass
    # calibration stored in each frequency band of the Orbitrap axis, read
    # back from the stored profile (mascope_thermo.axis_fingerprint).
    # "ingest" (the default) computes it as each file is converted and stores
    # it in the file's .props, adding about a second to the conversion; "off"
    # stores {} in its place. It is a measurement for clients that correct
    # the axis themselves: nothing in Mascope's own processing reads it, and
    # no m/z is altered by it, so switching it off changes no result.
    #
    # Read by the file converter: a change takes effect when it restarts, for
    # the files converted from then on. Switching it back on does not compute
    # it for the files converted while it was off.
    axis_fingerprint: Literal["ingest", "off"] = "ingest"
    # Allowlist of per-record reference licences the peak-assignment database
    # stage (Stage A) may match against. The reference mirror carries a
    # licence per record from ingest through to results, and some sources
    # (HMDB) permit academic use only - this is what stops a commercial
    # deployment matching against them.
    #
    # MATCHED AS AN EXACT STRING, so a tag left out of the list is dropped
    # with nothing in a result to say why. All seven, with the sources carrying
    # each: public-domain (comptox, pubchem, the CompTox lists), CC-BY-4.0
    # (chebi, lipidmaps, Kang 2024), CC0 (coconut, cpdat), open (norman),
    # hmdb-attribution (hmdb), Apache-2.0 (peaky's registry), custom
    # (hand-authored rows with no licence of their own). Write the allowlist
    # by starting from that whole vocabulary and deleting what you decline,
    # e.g. to decline HMDB only:
    #     reference_licenses = ["public-domain", "CC-BY-4.0", "CC0", "open", "Apache-2.0", "custom"]
    # base.mascope.toml and docs/maintaining.md say the same, and `mascope
    # reference status` prints it from the adapter registry on a monorepo
    # checkout. The CompTox lists, cpdat, Kang 2024 and the registry load
    # universe-only: Stage A never matches them, and the gate decides which of
    # their records may name a formula in the name universe. A written-out list also freezes the vocabulary: a source added
    # by a later release brings a tag the list does not name, so re-check it
    # after an upgrade.
    #
    # UNSET IS THE DEFAULT AND MEANS NO GATING: every active source is matched,
    # exactly as before this setting existed. That is deliberate. Narrowing the
    # gate shrinks what Stage A can find without saying so anywhere in the UI,
    # so it must be an operator's explicit decision, never a default they
    # inherit on upgrade. `mascope reference status` reports the effective set,
    # and every run records it on `PeakAssignmentRun.config`.
    #
    # Backend-only: it bounds a server-side query, and putting it in [meta]
    # would ship it to the browser (where it is unused) and bake it into the
    # frontend image at build time. It is deliberately NOT a field on the
    # request's PeakAssignmentConfig either - a client must not be able to
    # widen it.
    reference_licenses: Optional[list[str]] = None
    # The name of this deployment in the provenance of what it exports - the
    # batch spreadsheet's Provenance sheet, GET /api/provenance and the frames
    # the SDK stamps from it. Unset (the default), the backend generates one on
    # its first start and keeps it with the data, in deployment.json at the
    # root of the env's filestore (mascope_backend.deployment), which the tools
    # that copy a filestore between deployments leave behind. Set it to name
    # the deployment yourself. It is part of the env's config, which `mascope
    # env sync` copies along, so envs synced from one another leave it unset.
    # 1-64 letters, digits, ".", "_" or "-", starting with a letter or digit.
    #
    # Backend-only: [meta] is published to the browser before anyone signs in,
    # and the id is not something an anonymous visitor needs.
    deployment_id: Optional[str] = None

    @field_validator("deployment_id")
    @classmethod
    def _clean_deployment_id(cls, value: str | None) -> str | None:
        """Strip the id, read a blank one as unset, and refuse a malformed one.

        Refused at load rather than carried into exports: an id with a space,
        a quote or a ``:`` in it would be written into every provenance record
        the deployment hands out, where nothing could correct it afterwards.
        """
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        if not DEPLOYMENT_ID_PATTERN.fullmatch(value):
            raise ValueError(
                "backend.deployment_id must be 1-64 letters, digits, '.', '_' "
                f"or '-', starting with a letter or digit, not {value!r}"
            )
        return value

    @field_validator("reference_licenses")
    @classmethod
    def _clean_reference_licenses(cls, value: list[str] | None) -> list[str] | None:
        """Normalize the allowlist, and refuse an empty one.

        Sorted and deduplicated so the set recorded on a run and folded into
        the reference-isotope cache key does not depend on the order the
        operator happened to type. An empty list is rejected rather than
        honoured: `reference_licenses = []` reads as "no restriction" but would
        gate out every record, silently emptying the known set - delete the
        line to disable gating.
        """
        if value is None:
            return None
        cleaned = sorted({entry.strip() for entry in value if entry.strip()})
        if not cleaned:
            raise ValueError(
                "backend.reference_licenses is empty, which would stop peak "
                "assignment matching against any reference record. Remove the "
                "line entirely to allow every licence."
            )
        return cleaned

    def get_worker_count(self) -> int:
        """
        Resolve worker count, calculating from CPU cores if set to "auto".

        Rule of thumb for Mascope (mixed I/O + CPU workload):
        - auto: half CPU cores
        - explicit integer: use as-is

        Returns:
            int: Number of workers to use
        """
        if self.workers == "auto":
            cpu_cores = os.cpu_count() or 1
            return max(1, cpu_cores // 2)
        return self.workers

    def get_backend_container_name(self, mode: str) -> str:
        """
        Get mode-qualified backend container name.

        :param mode: Runtime mode ('dev'/'prod')
        :return: e.g. 'mascope_dev_backend', 'mascope_prod_backend'
        """
        return f"mascope_{mode}_{self.container_name}"


class FileConverterConfig(ModuleConfig):
    """
    File converter module specific configuration options
    """

    container_name: str = "file_converter"  # base name
    server: str = r"backend"  # production host URL; the default works in our docker compose network
    source: str = r"./filestreams"  # folder to monitor for files to convert
    raw_threads: int = 2  # number of threads for converting Orbitrap files
    h5_threads: int = 2  # number of threads for converting Tof files
    interval: int = 3  # polling interval (s) when checking the file system

    def get_file_converter_container_name(self, mode: str) -> str:
        """
        Get mode-qualified file converter container name.

        :param mode: Runtime mode ('dev'/'prod')
        :return: e.g. 'mascope_dev_file_converter', 'mascope_prod_file_converter'
        """
        return f"mascope_{mode}_{self.container_name}"


class TofAgentConfig(ModuleConfig):
    """
    Tof Agent module specific configuration options
    """

    host: str  # URL of the backend
    access_token: str  # API access token
    filename_prefix: str | None = (
        None  # optional prefix prepended to filename on upload
    )
    filename_suffix: str | None = None  # optional suffix appended to filename on upload


class FileAgentConfig(ModuleConfig):
    """
    File Agent module specific configuration options
    """

    mask: str = "*.raw"  # file pattern to look for
    timeout: int = 10  # timeout (s) for a file transfer operation
    source: str  # folder to monitor in the instrument machine
    recursive: bool = False  # also watch subfolders of source
    # Verify the server's TLS certificate. On by default; a self-signed or
    # plain-HTTP dev deployment turns it off.
    verify_tls: bool = True
    # Full path of a PEM file of CA certificates to verify it against, and
    # nothing else. Empty means the public authorities.
    ca_bundle: str = ""
    # IANA timezone of this instrument PC, reported with each upload so the
    # converter can turn the instrument-local acquisition time into UTC.
    # Empty means auto-detect from the operating system. Set it explicitly when
    # detection picks the wrong zone: Windows names a group of zones rather
    # than a city, so a machine can resolve to a neighbouring city whose
    # historical DST rules differ.
    timezone: str = ""
    # Name of the instrument this machine watches, reported at pairing and
    # with each upload. Letters, digits and hyphens. Empty means unset: the
    # server then keeps reading the instrument from the file name.
    instrument: str = ""
    host: str  # URL of the backend
    access_token: str  # API access token
    filename_prefix: str | None = (
        None  # optional prefix prepended to filename on upload
    )
    filename_suffix: str | None = None  # optional suffix appended to filename on upload
    # The catch-up at start: files that arrived while the agent was stopped
    # are uploaded when at most this many days old, at most this many of
    # them. 0 for either turns it off.
    catch_up_days: float = 7
    catch_up_files: int = 1000


class DatetimeRange(BaseModel):
    min: str | None = None
    max: str | None = None


class SampleTableDefaults(BaseModel):
    columns: list[str] = ["sample_item_name", "index"]
    sort_field: str = "index"
    sort_order: Literal[1, -1] = 1


class FrontendConfig(ModuleConfig):
    """
    Frontend module specific configuration options
    """

    acquisition_filter: DatetimeRange | str | None = None
    container_name: str = "frontend"  # base name
    port: int = 5173  # Vite dev-server listen port (dev mode only)
    sample_table_defaults: SampleTableDefaults = SampleTableDefaults()

    def get_frontend_container_name(self, mode: str) -> str:
        """
        Get mode-qualified frontend container name.

        :param mode: Runtime mode ('dev'/'prod')
        :return: e.g. 'mascope_dev_frontend', 'mascope_prod_frontend'
        """
        return f"mascope_{mode}_{self.container_name}"


class CliConfig(ModuleConfig):
    """
    Cli module specific configuration options
    """

    pass


class ChemistryLibConfig(ModuleConfig):
    """
    Standard Library module specific configuration options
    """

    pass


class FileLibConfig(ModuleConfig):
    """
    Standard Library module specific configuration options
    """

    pass


class SignalLibConfig(ModuleConfig):
    """
    Standard Library module specific configuration options
    """

    pass


class MatchLibConfig(ModuleConfig):
    """
    Standard Library module specific configuration options
    """

    pass


class TofwerkLibConfig(ModuleConfig):
    """
    Hardware Library module specific configuration options
    """

    tofwerk_dll: Literal["Auto", "Linux", "Windows", "Darwin"] = "Auto"  # *
    # * Which TofWerk DLLs to use in the hardware library
    # Defaults to automatically resolving the platform.


class ThermoLibConfig(ModuleConfig):
    """
    Hardware Library module specific configuration options
    """

    pass


class SdkLibConfig(ModuleConfig):
    """
    API Library module specific configuration options
    """

    pass


class RuntimeConfig(BaseModel):
    """
    The  runtime configuration

    Includes the meta configuration, as well as all module
    configuration objects.
    """

    # global
    meta: MetaConfig
    # services
    backend: BackendConfig | None = None
    file_converter: FileConverterConfig | None = None
    tof_agent: TofAgentConfig | None = None
    file_agent: FileAgentConfig | None = None
    # clients
    frontend: FrontendConfig | None = None
    cli: CliConfig | None = None
    # libraries
    chemistry_lib: ChemistryLibConfig | None = None
    signal_lib: SignalLibConfig | None = None
    match_lib: MatchLibConfig | None = None
    file_lib: FileLibConfig | None = None
    tofwerk_lib: TofwerkLibConfig | None = None
    thermo_lib: ThermoLibConfig | None = None
    sdk_lib: SdkLibConfig | None = None


def migrate_legacy_options(raw: dict, logger=None) -> dict:
    """
    Lift settings that moved between config sections in an earlier release.

    An env toml written for an older Mascope keeps working: the value is moved
    into its new home before validation, with a warning naming the move. The
    models ignore unknown keys, so without this an operator's override would
    silently revert to the default - a deployment that raised
    `tus_max_upload_gb` for a large-file instrument would drop back to 5 GB on
    upgrade without saying so.

    A `[meta]` cap equal to the model's default does not count as set:
    base.mascope.toml writes every default out as a live line, so the merged
    `[meta]` always holds one, and only a value that differs from it was
    written by an operator. A legacy `[backend]` value then wins over that
    default, as it did before the base layer named it.

    :param raw: The merged but unvalidated config dictionary, modified in place
    :type raw: dict
    :param logger: Optional logger for the migration warnings
    :return: The same dictionary, with legacy settings moved
    :rtype: dict
    """
    backend = raw.get("backend")
    if isinstance(backend, dict) and "tus_max_upload_gb" in backend:
        legacy = backend.pop("tus_max_upload_gb")
        meta = raw.setdefault("meta", {})
        default = MetaConfig.model_fields["tus_max_upload_gb"].default
        if meta.get("tus_max_upload_gb", default) != default:
            if logger:
                logger.warning(
                    "Ignoring [backend] tus_max_upload_gb: the setting moved to "
                    "[meta], which already sets it. Remove the [backend] line."
                )
        else:
            meta["tus_max_upload_gb"] = legacy
            if logger:
                logger.warning(
                    "[backend] tus_max_upload_gb has moved to [meta]; using the "
                    f"legacy value ({legacy}). Move it to the [meta] section of "
                    "your env config toml - the web uploader reads it from there."
                )
    return raw


class RuntimeConfigLoader:
    """
    Helper class to facilitate loading the configuration of
    the runtime.

    During initialization, the class loads mascope.toml files,
    combines them, resolves paths and log levels and validates
    all fields using a Pydantic model.

    The resulting validated configuration is exposed with
    the `config` property.

    This class is to be used with the `load_config` below.
    """

    _runtime: Runtime
    _raw: dict
    _resolved: RuntimeConfig

    def __init__(self, runtime: Runtime):
        """
        Initializes the runtime configuration:

        1. Load config with 3-layer overlay:
            - base.mascope.toml - Shared defaults for all modes
            - {mode}.mascope.toml (runtime lib) - Mode-specific defaults
            - {mode}.mascope.toml (env dir, optional) - Env-specific overrides
        2. Move settings that changed section in an earlier release into
           their new home, so an older env toml keeps working (see
           `migrate_legacy_options`).
        3. Resolve relative paths into absolute paths, using the
           runtime environment path (except for package paths,
           which resolve relative to the Mascope root path).
        4. Resolve log level for each module, using CLI arguments,
           toml settings and defaults.
        5. Validate the resulting dictionary using the Pydantic
            model for the configuration.

        :param runtime: The parent runtime
        :type runtime: Runtime
        """
        self._runtime = runtime

        config = self._load_tomls()
        config = migrate_legacy_options(config, self.runtime.logger)
        config = self._resolve_paths(config)
        config = self._resolve_loglevels(config)
        config = self._resolve_env_ports(config)
        config = self._validate_options(config)
        self._resolved = config

    @property
    def runtime(self):
        """
        The main runtime context
        """
        return self._runtime

    @property
    def config(self):
        """
        The loaded and resolved config
        """
        return self._resolved

    def _deep_merge(self, base: dict, overlay: dict) -> dict:
        """
        Deep merge overlay into base, preserving nested dicts.

        :param base: Base dictionary
        :param overlay: Overlay dictionary to merge
        :return: Merged dictionary
        """
        result = base.copy()
        for key, value in overlay.items():
            if (
                key in result
                and isinstance(result[key], dict)
                and isinstance(value, dict)
            ):
                # Recursively merge nested dicts
                result[key] = self._deep_merge(result[key], value)
            else:
                # Override with overlay value
                result[key] = value
        return result

    def _load_tomls(self) -> dict:
        """
        Load configuration with three-layer overlay system:

        1. base.mascope.toml (runtime library, git tracked)
           - Shared defaults for all modes
        2. {mode}.mascope.toml (runtime library, git tracked)
           - Mode-specific defaults (dev vs prod)
           - Overrides base settings
        3. {mode}.mascope.toml (env directory, not tracked)
           - Environment-specific overrides
           - Optional, for special cases only

        :return: Raw config dictionary
        :rtype: dict
        """
        # Layer 1: Base defaults (git tracked)
        base_path = self.runtime.path("base.mascope.toml")

        # Layer 2: Mode defaults from runtime library (git tracked)
        mode_base_path = self.runtime.path(f"{self.runtime.mode}.mascope.toml")

        # Layer 3: Env-specific overrides (not tracked, optional)
        mode_env_path = self.runtime.env.path(f"./{self.runtime.mode}.mascope.toml")

        # Debug output
        self.runtime.logger.trace("Config loading:")
        self.runtime.logger.trace(f"  Runtime env.name: {self.runtime.env.name}")
        self.runtime.logger.trace(f"  Runtime mode: {self.runtime.mode}")
        self.runtime.logger.trace(f"  Layer 1 (base): {base_path}")
        self.runtime.logger.trace(f"  Layer 2 (mode): {mode_base_path}")
        self.runtime.logger.trace(f"  Layer 3 (env):  {mode_env_path}")

        raw_config = {}
        # Apply layers in order: base → mode (lib) → mode (env)
        for path in [base_path, mode_base_path, mode_env_path]:
            if os.path.exists(path):
                self.runtime.logger.trace(f"  ✅ Loading: {path}")
                with open(path, "rb") as f:
                    # apply overlay
                    overlay = tomllib.load(f)
                    for module, module_overlay in overlay.items():
                        module_key = module.replace("-", "_")
                        if module_key not in raw_config:
                            raw_config[module_key] = {}

                        base_config = {"name": module, **raw_config[module_key]}
                        raw_config[module_key] = self._deep_merge(
                            base_config, module_overlay
                        )
            else:
                self.runtime.logger.trace(f"  ❌ Not found: {path}")

        return raw_config

    def _resolve_paths(self, unresolved: dict) -> dict:
        """
        Iterates through an unresolved config or - when recursing -
        a subdict thereof. When encountering a path-like string value,
        it replaces relative paths with absolute paths. Resolution
        uses the runtime env path by default, except for package
        paths which are resolved relative to the runtime root path.

        :param unresolved: Raw config dictionary with unresolved paths
        :type unresolved: dict
        :return: Resolved config dictionary
        :rtype: dict
        """
        resolved = {}
        for key, value in unresolved.items():
            if isinstance(value, dict):
                # recurse for subconfigs
                resolved[key] = self._resolve_paths(value)
            elif isinstance(value, str):
                # resolve relative paths
                if value.startswith("./"):
                    # resolve against env
                    resolved_path = self.runtime.env.realpath(value)
                    resolved[key] = resolved_path

                    # Debug logging for important paths
                    if key in [
                        "filestore",
                        "database",
                        "log_path",
                        "source",
                    ]:
                        self.runtime.logger.trace(
                            f"Path resolved: {key}: '{value}' → '{resolved_path}'"
                        )

                else:
                    # keep non-relative paths as-is
                    resolved[key] = value
            else:
                resolved[key] = value
        return resolved

    def _resolve_loglevels(self, unresolved: dict, fallback: LogLevel = "info") -> dict:
        """
        Iterates through the root level of the unresolved config,
        resolving log levels based on various inputs.

        :param unresolved: Config dictionary with unresolved log levels
        :type unresolved: dict
        :param fallback: Fallback log level if none specified (default: "info")
        :type fallback: LogLevel
        :return: Resolved config dictionary
        :rtype: dict
        """

        resolved = {}
        meta = unresolved.get("meta")
        meta_log_level = meta.get("log_level") if meta else None
        cli_env_var = os.environ.get("MASCOPE_LOGLEVEL")
        cli_log_level = cli_env_var.lower() if cli_env_var else None
        for sub_key, sub_config in unresolved.items():
            # init subconfig
            resolved[sub_key] = unresolved[sub_key]
            # resolve log levels
            config_log_level = sub_config.get("log_level")
            resolved[sub_key]["log_level"] = (
                cli_log_level  # cli overrides all
                or config_log_level  # otherwise use module level
                or meta_log_level  # otherwise use the meta level
                or fallback  # and worst case fall back to info
            )
        return resolved

    def _resolve_env_ports(self, unresolved: dict) -> dict:
        """
        Apply per-process port overrides from the environment.

        ``MASCOPE_API_PORT`` overrides ``meta.api_port`` (the backend bind
        port, which the frontend and file-converter also target) and
        ``MASCOPE_FRONTEND_PORT`` overrides ``frontend.port`` (the Vite
        dev-server listen port). This mirrors the ``MASCOPE_ENV`` /
        ``MASCOPE_LOGLEVEL`` overrides: it lets several checkouts on one
        machine run their own stack on distinct ports without editing config
        files or clobbering shared state. Absent or non-integer values are
        ignored, falling back to the config defaults.

        :param unresolved: Config dictionary after log-level resolution.
        :type unresolved: dict
        :return: Config dictionary with env port overrides applied.
        :rtype: dict
        """
        overrides = (
            ("MASCOPE_API_PORT", "meta", "api_port"),
            ("MASCOPE_FRONTEND_PORT", "frontend", "port"),
        )
        for env_var, section, key in overrides:
            raw = os.environ.get(env_var)
            if not raw:
                continue
            try:
                port = int(raw)
            except ValueError:
                self.runtime.logger.warning(
                    f"Ignoring {env_var}={raw!r}: not a valid port number"
                )
                continue
            if section in unresolved and isinstance(unresolved[section], dict):
                unresolved[section][key] = port
        return unresolved

    def _validate_options(self, unvalidated: dict) -> RuntimeConfig:
        """
        Validates the resolved but unvalidated config dict using
        the Pydantic model.

        :param unvalidated: Resolved config dictionary without validation
        :type unvalidated: dict
        :return: Validated configuration model
        :rtype: RuntimeConfig
        """
        return RuntimeConfig(**unvalidated)


def load_config(runtime: Runtime) -> RuntimeConfig:
    """
    Init a runtime config loader using the runtime,
    and return the resolved and validated config.

    :param runtime: The runtime context
    :type runtime: Runtime
    :return: The runtime configuration
    :rtype: RuntimeConfig
    """
    loader = RuntimeConfigLoader(runtime)
    return loader.config
