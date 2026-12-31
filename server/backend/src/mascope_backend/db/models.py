"""
SQLAlchemy ORM models for the Mascope application.

This module defines all database models including user management, datasets,
samples, targets, and analysis matches.
"""

import hashlib
import math
from datetime import datetime as dt
from datetime import timezone
from functools import lru_cache
from numbers import Real
from typing import Optional

from fastapi_users.db import (
    SQLAlchemyBaseUserTable,
)
from sqlalchemy import (
    JSON,
    REAL,
    TIMESTAMP,
    BigInteger,
    Boolean,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    SmallInteger,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    Uuid,
    event,
    func,
    literal_column,
    or_,
    select,
    text,
    type_coerce,
    update,
)
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import (
    Mapped,
    declarative_base,
    mapped_column,
    relationship,
    validates,
)
from sqlalchemy.sql.schema import CheckConstraint

from mascope_backend.api.models.dataset.config import dataset_config
from mascope_backend.api.models.sample.batches.config import sample_batch_config
from mascope_backend.api.models.sample.items.config import sample_item_config
from mascope_backend.api.models.target.collections.config import (
    target_collection_config,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import CONTINUITY_GRADES
from mascope_backend.binding_rungs import BINDING_RUNGS
from mascope_backend.runtime import runtime


# Naming convention for all constraints and indexes.
# Provides predictable names in Alembic migrations (required for DROP/ALTER operations).
# Convention:
#   ix_ : indexes (auto-generated via index=True or Index())
#   uq_ : unique constraints
#   ck_ : check constraints  (ck_<table>_<constraint_name>)
#   fk_ : foreign keys
#   pk_ : primary keys
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class BaseMixin(object):
    """Mixin providing common utility methods for all models."""

    def to_dict(
        self,
    ):
        data = {c.name: getattr(self, c.name) for c in self.__table__.columns}
        return data


Base = declarative_base(
    cls=BaseMixin,
    metadata=MetaData(naming_convention=NAMING_CONVENTION),
)


def _instrument_link(**kwargs):
    """The ``instrument_id`` beside a free-text ``instrument`` column.

    Nullable, and SET NULL should an instrument row ever go: the string beside
    it still says which instrument it was. Filled wherever the string is
    written (``instruments.registry``), and by the migration that made it for
    every row that carried a name then.
    """
    return mapped_column(
        String(16),
        ForeignKey("instrument.instrument_id", ondelete="SET NULL"),
        nullable=True,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Workspace & membership
# ---------------------------------------------------------------------------


class Workspace(Base):
    """Workspace is the primary access-control and data-sharing boundary.

    Contains datasets. User access is managed via WorkspaceMember.
    """

    __tablename__ = "workspace"

    workspace_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    workspace_name: Mapped[str] = mapped_column(String(256))
    workspace_description: Mapped[Optional[str]] = mapped_column(Text)
    workspace_status: Mapped[str] = mapped_column(
        String(20), server_default=text("'active'")
    )
    is_system: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), nullable=False
    )

    workspace_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    workspace_utc_modified: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )

    __table_args__ = (
        Index(
            "ix_workspace_name_ci",
            func.lower(workspace_name),
            unique=True,
        ),
    )

    # Relationships
    datasets = relationship(
        "Dataset",
        back_populates="workspace",
        cascade="all, delete, delete-orphan",
    )
    members = relationship(
        "WorkspaceMember",
        back_populates="workspace",
        cascade="all, delete, delete-orphan",
    )
    target_collections = relationship(
        "TargetCollection",
        back_populates="workspace",
    )


class WorkspaceMember(Base):
    """Junction table granting a user access to a workspace with a specific role.

    workspace_role values: 'guest', 'editor', 'admin', 'owner'.
    """

    __tablename__ = "workspace_member"

    workspace_member_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("workspace.workspace_id", ondelete="CASCADE"),
        index=True,
    )
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("user.id", ondelete="CASCADE"),
        index=True,
    )
    workspace_role: Mapped[str] = mapped_column(
        String(20), server_default=text("'guest'")
    )
    granted_at: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True),
        default=lambda: dt.now(timezone.utc),
        nullable=False,
    )
    granted_by: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("user.id", ondelete="SET NULL"),
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_member_pair"),
    )

    # Relationships
    workspace = relationship("Workspace", back_populates="members")
    user = relationship(
        "User", foreign_keys=[user_id], back_populates="workspace_memberships"
    )
    granted_by_user = relationship("User", foreign_keys=[granted_by])


# ---------------------------------------------------------------------------
# Auth / Users / Roles
# ---------------------------------------------------------------------------


class User(SQLAlchemyBaseUserTable[int], Base):
    """User authentication and authorization model."""

    __tablename__ = "user"

    # User table fields required for FastAPI Users.
    # Kept unchanged for easier compatibility.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(
        String(length=320), unique=True, index=True, nullable=False
    )
    hashed_password: Mapped[str] = mapped_column(String(length=1024), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_superuser: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Custom fields
    username: Mapped[str] = mapped_column(
        String(length=100), unique=True, nullable=False
    )
    # Whether this account is a person or an instrument agent's machine identity
    # ("person" | "machine", see mascope_backend.accounts). A machine account
    # never signs in interactively, has no usable password, and is exempt from
    # the human-only password-change and MFA requirements; it is created by
    # pairing approval and vouched for by a sponsor recorded on its device.
    account_type: Mapped[str] = mapped_column(
        String(16), default="person", server_default=text("'person'"), nullable=False
    )
    role_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("role.role_id", ondelete="SET NULL"), nullable=True
    )
    registered_at: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc), nullable=False
    )
    # While True the account still authenticates, but every cookie-authenticated
    # route is closed to it until it stores a password that passes the current
    # policy. Armed by any password someone else writes (see UserManager._update)
    # and by the owner's deployment-wide sweep; cleared only by
    # UserManager.set_own_password. Deliberately absent from the user API write
    # schemas - see the field whitelists in api/new/users/schemas.py.
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    # Why the change is pending: "policy", "reset" or "new_account". Drives the
    # wording on the password screen. NULL when nothing is pending.
    password_change_reason: Mapped[Optional[str]] = mapped_column(
        String(32), nullable=True
    )
    # When this account's password was last written. NULL means it has not been
    # written since this column was introduced, which is also the selector for
    # "never set under the current policy".
    password_changed_at: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # Web sessions issued before this moment are refused. Stamped by an account
    # disable, the forced-password-change sweep and sign-out-everywhere; a
    # password change ends sessions through password_changed_at instead, and the
    # later of the two is the cutoff (see api/new/auth/sessions.py). NULL means
    # nothing has revoked this account's sessions.
    sessions_revoked_at: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )

    # TOTP seed, encrypted at rest with the deployment's MFA key (see
    # api/new/auth/mfa/secrets.py). NULL when the account has never begun
    # enrollment. Present but with mfa_enabled False means enrollment was
    # started and never confirmed, which must not gate a login.
    mfa_secret: Mapped[Optional[str]] = mapped_column(String(length=512), nullable=True)
    # Whether a confirmed second factor gates this account's interactive logins.
    mfa_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    mfa_confirmed_at: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # Counter of the last accepted TOTP code. Verification tolerates clock drift
    # by accepting a window of counters, which leaves a code usable for about 90
    # seconds - long enough to replay if it is observed. Accepting only counters
    # strictly greater than this one closes that window at first use.
    mfa_last_timestep: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)

    # Relationships
    role = relationship("Role", back_populates="user")
    access_token = relationship(
        "AccessToken", back_populates="user", cascade="all, delete, delete-orphan"
    )
    recovery_code = relationship(
        "UserRecoveryCode", back_populates="user", cascade="all, delete, delete-orphan"
    )
    workspace_memberships = relationship(
        "WorkspaceMember",
        back_populates="user",
        foreign_keys="WorkspaceMember.user_id",
        cascade="all, delete, delete-orphan",
    )

    @classmethod
    async def count_other_owners(cls, session, current_user_id: int) -> int:
        """
        Count number of owner users excluding specified user.

        :param session: SQLAlchemy session
        :param current_user_id: User ID to exclude from count
        :return: Count of other owner users
        """
        from mascope_backend.api.new.auth.config import auth_settings

        query = (
            select(func.count())
            .select_from(User)
            .where(
                User.role_id == auth_settings.ROLE_ACCESS_LEVELS["owner"],
                User.id != current_user_id,
            )
        )
        result = await session.execute(query)
        return result.scalar()


class Role(Base):
    """User role and permissions model."""

    __tablename__ = "role"

    role_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role_name: Mapped[str] = mapped_column(String(50), unique=True)
    permissions: Mapped[Optional[dict]] = mapped_column(JSON)

    # Relationships
    user = relationship("User", back_populates="role")


def hash_access_token(token: str) -> str:
    """
    The digest an access token is stored and looked up by.

    A plain SHA-256, as for recovery codes: the token is a random secret the
    server generates, so there is no brute-force margin a slow or keyed hash
    would buy, and a digest keeps the lookup an indexed equality.

    :param token: The token as its holder presents it.
    :type token: str
    :return: The hex digest, 64 characters.
    :rtype: str
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AccessToken(Base):
    """
    AccessToken model for storing access tokens linked to user accounts.
    Supports different services for authentication.

    Only a digest of the token is kept (:func:`hash_access_token`), so a copy
    of the table hands out no credential: the token itself is shown once, to
    whoever it is minted for, and every lookup hashes the presented value.
    """

    __tablename__ = "access_token"

    token_hash: Mapped[str] = mapped_column(String(length=64), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), nullable=False
    )
    service_name: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    # Optional label, e.g. the paired machine's hostname (set by device pairing)
    description: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    # The paired machine holding this token. NULL for personal tokens
    # (mascope_sdk) and for agent tokens issued before the device registry;
    # the require_device_tokens deployment flag refuses the latter.
    device_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("agent_device.device_id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True),
        index=True,
        nullable=False,
        default=lambda: dt.now(timezone.utc),
    )

    # Relationships
    user = relationship("User", back_populates="access_token")
    device = relationship("AgentDevice", back_populates="access_tokens")

    @classmethod
    async def clean_invalid_tokens(cls, session) -> int:
        """
        Clean up tokens with NULL/invalid service names that are not allowed in
        AccessTokenConfig.

        :param session: SQLAlchemy async session
        :type session: AsyncSession
        :return: Number of deleted tokens
        :rtype: int
        """
        from mascope_backend.api.new.auth.config import auth_settings

        allowed_services = auth_settings.access_token.ALLOWED_SERVICES

        # Find tokens with NULL service names or invalid service names
        stmt = select(cls).where(
            or_(cls.service_name.is_(None), cls.service_name.notin_(allowed_services))
        )

        result = await session.execute(stmt)
        invalid_tokens = result.scalars().all()

        if invalid_tokens:
            for token in invalid_tokens:
                await session.delete(token)
            await session.commit()

        # Return number of deleted tokens
        return len(invalid_tokens)


class UserRecoveryCode(Base):
    """
    Single-use codes that stand in for a TOTP code when the authenticator is
    lost.

    Stored as a plain SHA-256 digest rather than a password hash: these are
    high-entropy values the server generates, so there is no brute-force margin
    a slow KDF would buy, and a digest makes redemption an indexed lookup
    instead of a hash comparison against every unused row.

    Rows are kept after redemption (``used_at`` set) so a code cannot be
    re-issued into the same slot, and so an operator can see that recovery
    happened.
    """

    __tablename__ = "user_recovery_code"
    __table_args__ = (
        UniqueConstraint("user_id", "code_hash", name="uq_recovery_code_user_hash"),
        Index("ix_user_recovery_code_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), nullable=False
    )
    code_hash: Mapped[str] = mapped_column(String(length=64), nullable=False)
    created_at: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        default=lambda: dt.now(timezone.utc),
    )
    used_at: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )

    # Relationships
    user = relationship("User", back_populates="recovery_code")


class Notification(Base):
    """
    A message kept for one person until they have read it.

    A live notification reaches only the browsers open when it is sent. A row
    here is what a person finds when they next sign in: the outcome of an
    instrument's processing that needs someone, addressed to the people
    answerable for that instrument (``api/new/notifications/service.py``).

    One unread row stands for every file of one instrument that ends the same
    way before the row is read: ``count`` and the files in ``payload`` grow,
    and the message follows. Reading it closes the digest, and the next such
    file starts a new row - the partial unique index keeps it to one open row
    per (person, kind, instrument). The instrument is matched on
    ``instrument_key``, its trimmed lower case, as its workspace is, so case
    variants of one instrument share a digest. Every file a digest took is
    linked in ``notification_file``; ``resolved_utc`` is set once none of them
    is left in the state the row reports, and cleared if another arrives
    before the row is read. ``version`` goes up with every change, so a client
    can tell which of two copies of a row is newer.
    """

    __tablename__ = "notification"

    notification_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # What happened: a NotificationKind value (api/new/notifications/config.py).
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # How it reads: "info", "warning" or "error", as on a live notification.
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    # The instrument whose files it is about, when it is about any, as the
    # first of them spelled it; instrument_key is what rows are matched on.
    instrument: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    instrument_id: Mapped[Optional[str]] = _instrument_link()
    instrument_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    # How many events the row stands for.
    count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    # What a client needs to act on it, e.g. the latest files it names.
    payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        default=lambda: dt.now(timezone.utc),
    )
    updated_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        default=lambda: dt.now(timezone.utc),
    )
    read_utc: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    resolved_utc: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        # One open digest per person, kind and instrument. NULLS NOT DISTINCT
        # so a notification about no instrument is one digest too.
        Index(
            "uq_notification_open",
            "user_id",
            "kind",
            "instrument_key",
            unique=True,
            postgresql_where=text("read_utc IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        # The digests an instrument's outcome may settle, looked up after every
        # file that finishes.
        Index(
            "ix_notification_unresolved",
            "instrument_key",
            "kind",
            postgresql_where=text("resolved_utc IS NULL"),
        ),
    )


class NotificationFile(Base):
    """
    A file a digest took (``Notification``).

    The digest names only its latest files, for a person to read; this is
    every one of them. It tells a file that ends the same way again from a
    new one, and says when none of them is left in the state the digest
    reports. A deleted file leaves its digests with it.
    """

    __tablename__ = "notification_file"

    notification_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("notification.notification_id", ondelete="CASCADE"),
        primary_key=True,
    )
    sample_file_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_file.sample_file_id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )


class AgentDevice(Base):
    """
    A machine paired to hold an agent credential (e.g. the File Agent on an
    instrument PC).

    Each row is one paired machine: created when a pairing is approved, named
    after the hostname the agent reported (renameable), and sponsored by the
    approving user. The sponsor vouches for the machine; ``ON DELETE SET
    NULL`` keeps the device (and the attribution of everything it uploaded)
    when the sponsor's account is removed, mirroring
    ``workspace_member.granted_by``.

    Revocation deletes the device's access tokens and sets ``revoked_at``;
    the row itself is kept so uploads attributed to the device stay
    explainable. Deleting a device row cascades to its tokens (fail closed:
    a credential must never outlive its device record).
    """

    __tablename__ = "agent_device"

    device_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    service_name: Mapped[str] = mapped_column(String(50), nullable=False)
    # The instrument the agent reports it watches: from the pairing request,
    # or from the first upload carrying one when the device was paired before
    # the server knew the field. Reported, not verified, and not read by
    # routing, which still takes an upload's instrument from the file name.
    instrument: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    instrument_id: Mapped[Optional[str]] = _instrument_link()
    # The person who approved the pairing and vouches for this machine.
    sponsor_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # The machine account this device authenticates as (the subject of its
    # tokens). SET NULL rather than CASCADE: deleting the account must not
    # erase the device row, which is attribution history.
    machine_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        default=lambda: dt.now(timezone.utc),
    )
    # Updated on authenticated use, throttled in SQL so a busy agent costs one
    # write per throttle window, not one per request.
    last_seen_at: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # The agent release last seen on this device, from the X-Agent-Version
    # header, written together with last_seen_at; set at approval from the
    # pairing request. NULL while the agent reports none.
    last_seen_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    revoked_at: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )

    # Relationships. Two FKs point at user (sponsor, machine account), so each
    # names its own column.
    sponsor = relationship("User", foreign_keys=[sponsor_user_id])
    machine_user = relationship("User", foreign_keys=[machine_user_id])
    # passive_deletes=True: the DB's ON DELETE CASCADE removes the tokens.
    access_tokens = relationship(
        "AccessToken",
        back_populates="device",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )


class Dataset(Base):
    """Dataset container for organizing sample batches. Belongs to a Workspace."""

    __tablename__ = "dataset"

    dataset_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("workspace.workspace_id", ondelete="CASCADE"),
        index=True,
    )
    dataset_name: Mapped[str] = mapped_column(String(256))
    dataset_description: Mapped[Optional[str]] = mapped_column(Text)
    dataset_type: Mapped[str] = mapped_column(
        String(64),
        server_default=text(f"'{dataset_config.DEFAULT_DATASET_TYPE}'"),
    )
    locked: Mapped[int] = mapped_column(
        Integer,
        server_default=text(f"'{dataset_config.DEFAULT_LOCKED_STATUS}'"),
    )
    instrument: Mapped[Optional[str]] = mapped_column(String(64))
    instrument_id: Mapped[Optional[str]] = _instrument_link()
    icon: Mapped[Optional[dict]] = mapped_column(JSON)
    dataset_utc_created: Mapped[Optional[dt]] = mapped_column(TIMESTAMP(timezone=True))
    dataset_utc_modified: Mapped[Optional[dt]] = mapped_column(TIMESTAMP(timezone=True))

    # Descriptive metadata (FAIR F2, R1.1), all optional: nothing may refuse a
    # dataset for metadata its user does not have. `license` is the dataset's
    # own data licence as free text (an SPDX id such as CC-BY-4.0, or
    # "proprietary"), not the `reference_licenses` gate on mirrored sources.
    # The lists are JSON rather than child tables: small, always read with the
    # dataset, never queried relationally. Shapes, validated by the API models:
    #   authors:             [{"name", "orcid", "affiliation"}], in author order
    #   keywords:            [str]
    #   related_identifiers: [{"identifier", "relation", "identifier_type"}]
    #   funding:             [{"funder", "award"}]
    license: Mapped[Optional[str]] = mapped_column(String(64))
    authors: Mapped[Optional[list]] = mapped_column(JSON)
    keywords: Mapped[Optional[list]] = mapped_column(JSON)
    related_identifiers: Mapped[Optional[list]] = mapped_column(JSON)
    funding: Mapped[Optional[list]] = mapped_column(JSON)

    # The chemistry context the dataset's samples were drawn from: a shipped
    # context's name (`mascope_tools.composition.profiles.CHEMISTRY_CONTEXTS`),
    # which a peak assignment run on `auto` takes before its reagent profile's
    # default, below a batch's own (step 3.6 of the assignment quality plan).
    # NULL names none.
    chemistry_context: Mapped[Optional[str]] = mapped_column(String(64))

    # Relationships
    workspace = relationship("Workspace", back_populates="datasets")
    sample_batch = relationship(
        "SampleBatch",
        back_populates="dataset",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        # ACQUISITION datasets are auto-created per (workspace, instrument,
        # year) by a read-then-write get-or-create that can race under
        # concurrent ingest; constrain the natural key so the race fails
        # loudly (and is recovered in get_acquisition_dataset) instead of
        # inserting duplicates. Partial: the other dataset types are keyed on
        # (workspace, name) instead, by the complementary index below.
        Index(
            "uq_dataset_acquisition_natural_key",
            "workspace_id",
            "instrument",
            "dataset_name",
            unique=True,
            postgresql_where=text("dataset_type = 'ACQUISITION'"),
        ),
        # A dataset name is unique within its workspace, compared under the
        # canonical key `lower(btrim(dataset_name))` - two datasets differing
        # only in case or in surrounding padding read as one entry in the
        # workspace list, which is the bug. Backs the `_assert_name_available`
        # check in the dataset controller, whose read-then-write cannot close
        # the race on its own.
        #
        # That key is THE definition of "same name" and it is evaluated by
        # Postgres in all three places that need it: here, in
        # `_assert_name_available`, and in the migration that introduced the
        # index. Python's `str.lower()` is not the same function as Postgres
        # `lower()` (they disagree on 35 BMP codepoints, and Python alone
        # applies the Greek final-sigma rule), so a Python-side key would let
        # the check pass on a name the index then rejects - a 500 for input
        # the user cannot see anything wrong with.
        #
        # Partial, and it has to stay partial. ACQUISITION datasets are named
        # after the calendar year and auto-created per (workspace, instrument,
        # year) by get_acquisition_dataset, which recovers from a duplicate-key
        # insert only by re-finding an ACQUISITION row. Covering every type
        # here would let a user-created dataset named e.g. "2027" in an
        # instrument workspace turn that year's rollover into an
        # IntegrityError nothing can recover from, stopping auto-processing
        # for the instrument.
        Index(
            "uq_dataset_workspace_name_ci",
            "workspace_id",
            func.lower(func.btrim(dataset_name)),
            unique=True,
            postgresql_where=text("dataset_type <> 'ACQUISITION'"),
        ),
    )


class DatasetTombstone(Base):
    """What a deleted dataset was, kept after its data is gone (FAIR A2).

    One row per deleted dataset, keyed by its original id and written in the
    same transaction as the delete, by both paths that delete datasets: the
    dataset controller (``deleted_via='dataset'``) and workspace deletion,
    which removes its datasets by cascade (``deleted_via='workspace'``). A
    dataset restored from a dump and deleted again overwrites its earlier row.

    Every column is a snapshot as the dataset stood, and the table has no
    foreign keys and no relationships on purpose: a row has to outlive the
    dataset, its workspace and the user who deleted it. ``deleted_by`` is
    therefore the acting user's email as plain text, not a user id.

    Raw SQL and restored dumps bypass the controllers and so write no
    tombstone, as they bypass every other controller rule; a trigger would be
    the database-level answer and is not worth its weight here.
    """

    __tablename__ = "dataset_tombstone"

    dataset_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    workspace_id: Mapped[Optional[str]] = mapped_column(String(16))
    workspace_name: Mapped[Optional[str]] = mapped_column(String(256))
    dataset_name: Mapped[Optional[str]] = mapped_column(String(256))
    dataset_description: Mapped[Optional[str]] = mapped_column(Text)
    dataset_type: Mapped[Optional[str]] = mapped_column(String(64))
    instrument: Mapped[Optional[str]] = mapped_column(String(64))
    instrument_id: Mapped[Optional[str]] = _instrument_link()
    # The five descriptive fields of `Dataset` as one object:
    # {license, authors, keywords, related_identifiers, funding}.
    descriptive_metadata: Mapped[Optional[dict]] = mapped_column(JSON)
    n_sample_batches: Mapped[Optional[int]] = mapped_column(Integer)
    n_sample_items: Mapped[Optional[int]] = mapped_column(Integer)
    n_sample_files: Mapped[Optional[int]] = mapped_column(Integer)
    dataset_utc_created: Mapped[Optional[dt]] = mapped_column(TIMESTAMP(timezone=True))
    dataset_utc_modified: Mapped[Optional[dt]] = mapped_column(TIMESTAMP(timezone=True))
    deleted_utc: Mapped[dt] = mapped_column(TIMESTAMP(timezone=True))
    deleted_by: Mapped[Optional[str]] = mapped_column(Text)
    deleted_via: Mapped[str] = mapped_column(String(16))
    # build_provenance() at delete time: the build that deleted.
    provenance: Mapped[Optional[dict]] = mapped_column(JSON)

    __table_args__ = (
        CheckConstraint(
            "deleted_via IN ('dataset', 'workspace')", name="deleted_via_known"
        ),
    )


class SampleBatch(Base):
    """Sample batch grouping related samples for analysis."""

    __tablename__ = "sample_batch"

    sample_batch_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("dataset.dataset_id", ondelete="CASCADE"),
    )
    sample_batch_name: Mapped[str] = mapped_column(String(256))
    sample_batch_description: Mapped[Optional[str]] = mapped_column(Text)
    sample_batch_type: Mapped[str] = mapped_column(
        String(64),
        server_default=text(f"'{sample_batch_config.DEFAULT_SAMPLE_BATCH_TYPE}'"),
    )
    status: Mapped[str] = mapped_column(
        String(20),
        server_default=text(f"'{sample_batch_config.DEFAULT_SAMPLE_BATCH_STATUS}'"),
    )
    locked: Mapped[int] = mapped_column(
        Integer,
        server_default=text(f"'{sample_batch_config.DEFAULT_LOCKED_STATUS}'"),
    )
    polarity: Mapped[str] = mapped_column(
        String(4),
        server_default=text(f"'{sample_batch_config.ANALYSIS_POLARITY}'"),
    )
    sample_batch_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    sample_batch_utc_modified: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    # The recipe of a batch built from a filter: the filter it was built from
    # (which carries its grammar version), who built it, when it was last
    # refreshed, and the origin keys of the samples deleted from it, which a
    # refresh does not bring back (``docs/dev/sample_filters_and_metadata.md``,
    # section 4.3). NULL for a batch built by hand, which is a batch as it
    # has always been. Written by the routes that build and refresh a batch
    # from a filter; editing it changes what the next refresh adds and
    # removes nothing.
    #
    # none_as_null: a batch given None by name stores SQL NULL, not the JSON
    # value null, so "IS NULL" finds every batch without a recipe.
    source_filter: Mapped[Optional[dict]] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    # Whether the batch ledger seeds its anchors at the batch's target ions'
    # m/z: a peak that mints a new anchor, and that the sample's run assigned
    # to a target ion's monoisotopic line, mints it at the ion's m/z rather
    # than its own, where the peak lies inside that anchor's window
    # (``BatchPeak.seeded``). A target no sample's peak was assigned to mints
    # nothing. Off by default; turned on for a batch whose ledger exists, it
    # moves no anchor already there.
    seed_batch_peaks: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # The chemistry context the batch's samples were drawn from, as on its
    # dataset, and read before the dataset's: a chamber batch in a dataset of
    # ambient campaigns names its own. NULL names none.
    chemistry_context: Mapped[Optional[str]] = mapped_column(String(64))
    # The batch's assignment settings: the untargeted search's and the
    # series' settings every pass of the batch stages runs on
    # (``batch_stages.assign_batch``), validated as a peak assignment config
    # without its decoy block (``config.BatchAssignmentSettings``) and stored
    # as the fields that were set. NULL means the engine's defaults.
    # Edited through the batch's PATCH; a pass records what it ran on in its
    # own run, and the batch's assignment status compares their hash.
    assignment_settings: Mapped[Optional[dict]] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    # The version of the mode whose calibrant and diagnostic collections an
    # acquisition batch stands at: the one it was made for, then the one
    # ``align_batch_collections`` last brought it to. What lets the batch
    # tell a collection the mode never gave it, which a rematch attaches once
    # the mode gains one, from one a person took off, which stays off. NULL
    # on an analysis batch, on an acquisition batch the backfill could not
    # place, and once the version is deleted; such a batch is aligned by
    # replacing alone. Edit batch targets does not move it.
    collections_mode_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("ionization_mode.ionization_mode_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Relationships
    dataset = relationship("Dataset", back_populates="sample_batch")
    sample_items = relationship(
        "SampleItem",
        back_populates="sample_batch",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )
    target_collection = relationship(
        "TargetCollectionInSampleBatch",
        back_populates="sample_batch",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )
    batch_peak = relationship(
        "BatchPeak",
        back_populates="sample_batch",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        # Daily ACQUISITION batches are auto-created per (dataset, day,
        # ionization mode) by a read-then-write get-or-create that races under
        # concurrent ingest - three files of one watcher scan share a day and a
        # mode, so they resolve to one batch name. Constrain the natural key so
        # the race fails loudly and is recovered in
        # get_or_create_acquisition_batch instead of inserting duplicates that
        # split the day's samples across two batches.
        #
        # `polarity` is in the key because the name alone does not identify the
        # mode: it embeds `ionization_mode_name`, which carries no uniqueness,
        # so an admin who names the positive and negative variant alike renders
        # one name for both. Two
        # modes sharing a name AND a polarity still collapse onto one batch -
        # separating those needs the mode id on the batch.
        #
        # Partial: ANALYSIS batches are user-named and have no such invariant.
        Index(
            "uq_sample_batch_acquisition_natural_key",
            "dataset_id",
            "sample_batch_name",
            "polarity",
            unique=True,
            postgresql_where=text("sample_batch_type = 'ACQUISITION'"),
        ),
    )


@event.listens_for(SampleBatch, "after_insert")
@event.listens_for(SampleBatch, "after_update")
@event.listens_for(SampleBatch, "after_delete")
def update_dataset_on_sample_batch_change(mapper, connection, target):
    """Update Dataset timestamp when SampleBatch changes"""
    if target.dataset_id:
        stmt = (
            update(Dataset)
            .where(Dataset.dataset_id == target.dataset_id)
            .values(dataset_utc_modified=dt.now(timezone.utc))
        )
        connection.execute(stmt)
        runtime.logger.debug(
            f"Updated Dataset '{target.dataset_id}' timestamp due to SampleBatch change"
        )


@event.listens_for(SampleBatch, "before_update")
def update_modified_timestamp(mapper, connection, target):
    """Automatically update modification timestamp when SampleBatch is updated."""
    target.sample_batch_utc_modified = dt.now(timezone.utc)


def _instrument_type_from_name(context) -> str | None:
    """The instrument class by the old name rule, for a row created without one.

    The converter records the class it read the file with; this default only
    covers rows inserted through the ORM without it, which is test fixtures.
    A name the rule cannot read yields None and the NOT NULL refuses the row,
    which is the right outcome: nothing should be filing a class-less row.
    """
    from mascope_file.name import resolve_instrument_type  # noqa: PLC0415

    instrument = context.get_current_parameters().get("instrument") or ""
    return resolve_instrument_type(instrument, throw=False)


class Instrument(Base):
    """An instrument, as a row of its own that outlives its files.

    Until this table an instrument was ``SELECT DISTINCT sample_file.instrument``,
    the first segment of a file's name: delete the last file and the instrument
    was gone, with everything known about it. A row is made or touched when a
    file of it is registered (``api.new.instruments.registry``)
    and whenever another table records the name, and nothing deletes one.

    ``name`` is that same string, spelled exactly as the files spell it: one
    row per distinct string, as the instrument list (``GET /api/instruments``)
    groups them. The free-text ``instrument`` columns stay beside the
    ``instrument_id`` that links them here, and every read still goes through
    them; the link is what a later change reads instead.

    What the file says about the instrument fills the rest, where its reader
    reports it: the model from a Thermo file, nothing from a TofDaq one, which
    names its digitizer and not the instrument. The serial number and the
    software version come only from Thermo's own reader, and ``cv_term`` (the
    PSI-MS term for the model) from the controlled-vocabulary mapping; all are
    NULL until something fills them.
    """

    __tablename__ = "instrument"

    instrument_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    #: "orbi" or "tof", the class of the files it has registered. NULL for a
    #: name only a mode's scope, a paired device or a notification has given.
    instrument_type: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    vendor: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    serial_number: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    software_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    cv_term: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )
    #: When a file of it was last registered. NULL for a name no file has
    #: carried since the row was made.
    last_seen_utc: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )


#: The sample file's deferred columns, which ``SampleFile.to_dict`` leaves out
#: unless they were loaded. Named rather than read off the instance's unloaded
#: set: after a commit every column of a row is unloaded, and to_dict reads
#: those back as it always has.
_DEFERRED_FILE_COLUMNS = frozenset({"acquisition", "binding_evidence"})


def range_bounds(mz_range) -> tuple[float | None, float | None]:
    """The low and high end of a sample file's m/z range, as numbers.

    ``sample_file.range`` is stored as ``[low, high]``. Its first and last
    element are read, as the batch export and ``fix_tofwerk_range`` read
    them, so a row that still holds a whole mass axis (the TofWerk range bug)
    gives the ends of that axis. The migration that made ``mz_min`` and
    ``mz_max`` reads every row by the same rule in SQL.

    :param mz_range: The range as stored or about to be.
    :return: ``(low, high)``, or ``(None, None)`` where the range is not a
        list of at least two finite numbers.
    """
    if isinstance(mz_range, (list, tuple)) and len(mz_range) >= 2:
        low, high = mz_range[0], mz_range[-1]
        if all(
            isinstance(end, Real) and not isinstance(end, bool) and math.isfinite(end)
            for end in (low, high)
        ):
            return float(low), float(high)
    return None, None


def _record_path(record, path: str):
    """SQL for the text at ``path`` of a calibration record, NULL where the
    record holds none there.

    The path is written into the SQL, not sent as a parameter as a JSON
    subscript is: an expression index is used only by a statement whose
    expression is the index's, and a parameter is not that expression to the
    plan a prepared statement is given after a few runs.
    """
    return type_coerce(record.op("#>>")(literal_column(f"'{path}'")), String)


def record_collection_id(record):
    """SQL for the id of the collection a calibration record's fit was offered
    (``quality.collection.id``), NULL where it names none.

    :param record: The record's column, ``SampleFile.mz_calibration``.
    """
    return _record_path(record, "{quality,collection,id}")


def record_collection_sha(record):
    """SQL for the isotope hash of that collection version
    (``quality.collection.isotopes_sha256``), NULL where it names none.

    :param record: The record's column, ``SampleFile.mz_calibration``.
    """
    return _record_path(record, "{quality,collection,isotopes_sha256}")


def record_names_a_collection(record):
    """SQL for whether a calibration record names the collection its fit was
    offered: the predicate of the indexes over the collection.

    :param record: The record's column, ``SampleFile.mz_calibration``.
    """
    return record_collection_id(record).is_not(None)


class SampleFile(Base):
    """
    Represents raw acquisition files.

    Each sample file corresponds to a single data file in the filestore.
    Contains metadata about the instrument, calibration, and measurement parameters.

    Datetime columns:
      - datetime:     Instrument local time, stored as TIMESTAMP WITHOUT TIME ZONE.
                      Preserves the literal value recorded by the instrument.
      - datetime_utc: UTC equivalent, stored as TIMESTAMP WITH TIME ZONE.
                      Use this for all time-based calculations and comparisons.
    """

    __tablename__ = "sample_file"

    sample_file_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    instrument_function_id: Mapped[Optional[str]] = mapped_column(
        String(32),
        ForeignKey("instrument_function.instrument_function_id", ondelete="SET NULL"),
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(256), unique=True)
    instrument: Mapped[str] = mapped_column(String(64))
    instrument_id: Mapped[Optional[str]] = _instrument_link(index=True)
    method_file: Mapped[Optional[str]] = mapped_column(String(512))
    datetime: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=False),
        nullable=False,  # stored literal local time
    )
    datetime_utc: Mapped[dt] = mapped_column(TIMESTAMP(timezone=True))  # stored as UTC
    length: Mapped[float] = mapped_column(Float)
    range: Mapped[list] = mapped_column(JSON)
    # The two ends of ``range`` as numbers, so that the m/z range is compared
    # and indexed in SQL rather than cast out of JSON row by row
    # (``docs/dev/sample_filters_and_metadata.md``, section 6). Set from
    # ``range`` whenever it is assigned (``_range_bounds`` below): every
    # writer of the row goes through the ORM but ``fix_tofwerk_range``, which
    # writes the three in one statement. NULL where ``range`` holds no two
    # numbers.
    mz_min: Mapped[Optional[float]] = mapped_column(Float, nullable=True, index=True)
    mz_max: Mapped[Optional[float]] = mapped_column(Float, nullable=True, index=True)
    mz_calibration: Mapped[Optional[dict]] = mapped_column(JSON)
    polarity: Mapped[str] = mapped_column(String(4))
    # Attribution, recorded at creation. NULL on rows that predate these
    # columns; SET NULL keeps the file when the account or device goes away.
    uploaded_by_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    uploaded_by_device_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("agent_device.device_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # How datetime_utc was derived from the instrument-local datetime:
    # the IANA zone the upload reported - the agent's for the instrument PC,
    # else the browser's for a web upload (NULL when none was sent) - and
    # which source determined the applied offset: "file" (an offset embedded
    # in the raw file), "agent" (the zone the agent reported), "browser" (the
    # zone of the browser a web upload came from, a weaker hint, since that
    # machine may stand anywhere), or "guess" (the converter host's own
    # clock, the legacy fallback).
    acquisition_timezone: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True
    )
    utc_offset_source: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    # The instrument class, "orbi" or "tof", decided by the reader that
    # converted the file. Recorded rather than parsed from the name, so an
    # instrument's name need not say which class it is. The default is the
    # old name rule, for rows created without one - test fixtures, mostly;
    # the converter always records it.
    instrument_type: Mapped[str] = mapped_column(
        String(8), nullable=False, default=_instrument_type_from_name
    )
    # The file's name on the uploading machine, before the server filed it
    # under the instrument the agent reported. NULL when nothing renamed it.
    source_filename: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    # What the program that ran the acquisition said of it, as the uploading
    # agent sent it: which step of which run acquired the file, in which mode,
    # under which chemistry (schema mascope-acquisition/1,
    # docs/dev/acquisition_sidecar.md). NULL for a file that came with none.
    # Kept as it was sent, fields a later schema added included. Deferred:
    # it is up to 16 KB, and every listing and every event of a file carries
    # the row, so it is loaded only where it is asked for.
    #
    # none_as_null: a file registered with no record is given None by name,
    # which a plain JSON column stores as the JSON value null - so the row
    # would have a record that says nothing, and "IS NOT NULL" would count
    # every file as having one.
    acquisition: Mapped[Optional[dict]] = mapped_column(
        JSON(none_as_null=True), nullable=True, deferred=True
    )
    # The record's four identifiers, as columns of their own so that "every
    # file of this run" is one indexed query. UUIDs, minted by the control
    # program. An acquisition is one file, so its id is unique: a record
    # naming one another file already is is not stored.
    acquisition_id: Mapped[Optional[str]] = mapped_column(
        Uuid(as_uuid=False), nullable=True, unique=True
    )
    step_id: Mapped[Optional[str]] = mapped_column(
        Uuid(as_uuid=False), nullable=True, index=True
    )
    sequence_run_id: Mapped[Optional[str]] = mapped_column(
        Uuid(as_uuid=False), nullable=True, index=True
    )
    agent_id: Mapped[Optional[str]] = mapped_column(
        Uuid(as_uuid=False), nullable=True, index=True
    )
    # SHA-256 of the file as it was uploaded, lowercase hex, as the file's
    # registration gave it. The upload route gives the converter a hash only
    # where the uploader reported one and the bytes received had it, so on a
    # file that came through an upload a value here says the file the server
    # holds is the file that was sent. The registration itself is taken at
    # its word, as it is for the file's name and length.
    sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # When the converter registered the file, set by the database on insert.
    # NULL on rows registered before the column existed: their time is not
    # known, and nothing stands in for it - a file's samples are recreated
    # when it is re-processed, so their times do not say when it arrived.
    sample_file_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True, index=True, server_default=func.now()
    )
    # How far auto-processing got, written by each stage of the pipeline: a
    # ProcessingStatus value (api/controllers/sample/files/process/status.py),
    # a sentence or two saying what it means for this file, and when it was
    # written. NULL on rows processed before the status was recorded.
    processing_status: Mapped[Optional[str]] = mapped_column(
        String(24), nullable=True, index=True
    )
    processing_detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    processing_updated_utc: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # What the chemistry detector read off each MS1 polarity's spectrum, beside
    # the rung and mode that bound it, written by every run that binds or
    # parks the file (``process/detection.py``; the design note's section
    # 5.4). An audit: nothing routes on it. Keyed by polarity; NULL on a file
    # no run has read since the column existed, a blank, and a file of
    # fragmentation scans alone. Deferred like the acquisition record: it
    # holds every candidate's evidence, a kilobyte or two, and no listing
    # reads it.
    binding_evidence: Mapped[Optional[dict]] = mapped_column(
        JSON(none_as_null=True), nullable=True, deferred=True
    )

    # The Raw files list (`get_sample_files`): a look-back on acquisition time,
    # of every instrument or one, or on when processing was last recorded,
    # paged newest or oldest first. The controller orders by the time and
    # then the id, both in the sort's direction and with no NULLS LAST on this
    # NOT NULL column, so the two acquisition-time indexes give a page read
    # forwards or backwards instead of sorting every row the look-back keeps.
    # The order and these indexes change together.
    __table_args__ = (
        Index("ix_sample_file_datetime_utc", datetime_utc, sample_file_id),
        Index(
            "ix_sample_file_instrument_datetime_utc",
            instrument,
            datetime_utc,
            sample_file_id,
        ),
        Index("ix_sample_file_processing_updated_utc", processing_updated_utc),
        # The calibration trend's look back before its window
        # (`calibration_trend._before_the_window`), one index read per look:
        # whether an earlier file of the instrument was fitted with a version
        # of a collection, the latest one fitted with a collection, and
        # whether any names one. Only the records that name a collection are
        # indexed. The expressions are the trend's own, written once above.
        # Both hold the polarity every look filters on: without it, on a TOF
        # that runs both, a look for one polarity reads every entry of the
        # other's that matches the rest, to check the polarity on its row.
        Index(
            "ix_sample_file_instrument_polarity_collection_version",
            instrument,
            polarity,
            record_collection_id(mz_calibration.column),
            record_collection_sha(mz_calibration.column),
            datetime_utc,
            postgresql_where=record_names_a_collection(mz_calibration.column),
        ),
        Index(
            "ix_sample_file_instrument_polarity_collection",
            instrument,
            polarity,
            record_collection_id(mz_calibration.column),
            datetime_utc,
            postgresql_where=record_names_a_collection(mz_calibration.column),
        ),
    )

    @validates("range")
    def _range_bounds(self, _key, mz_range):
        """Keep ``mz_min`` and ``mz_max`` in step with the range assigned:
        at registration, through the file's update (the m/z calibration's
        among them), and by anything else that sets it on a row."""
        self.mz_min, self.mz_max = range_bounds(mz_range)
        return mz_range

    def to_dict(self):
        """The row's columns, without a deferred one unless it was loaded -
        the acquisition record and the binding evidence: asking for one here
        would fetch it for every row of a listing, which is what deferring it
        is there to avoid."""
        unloaded = sa_inspect(self).unloaded
        return {
            c.name: getattr(self, c.name)
            for c in self.__table__.columns
            if not (c.name in _DEFERRED_FILE_COLUMNS and c.name in unloaded)
        }

    # Relationships
    instrument_function = relationship(
        "InstrumentFunction", back_populates="sample_file"
    )
    uploaded_by_user = relationship("User", foreign_keys=[uploaded_by_user_id])
    uploaded_by_device = relationship(
        "AgentDevice", foreign_keys=[uploaded_by_device_id]
    )
    sample_items = relationship(
        "SampleItem", back_populates="sample_file", cascade="all, delete, delete-orphan"
    )


class AcquisitionStream(Base):
    """One scan stream of a sample file: the scans of one experiment of its
    acquisition method, or the composite its polarity's streams are stitched
    into.

    A raw Orbitrap file whose method runs more than one MS1 experiment in a
    polarity is processed per experiment, each with a peak list of its own,
    and where the experiments are m/z ranges of one chemistry they are
    stitched into one spectrum, the polarity's composite
    (``docs/dev/ingest_routing_and_splitting.md``, sections 4.4 and 4.5). A
    composite is a row like any stream, with no scans of its own: its
    segments point at it through ``composite_stream_id``, and it carries the
    map they were stitched by in ``stitch``. ``sample_item.stream_id`` points
    an item at the stream it reads, the composite where its polarity has one,
    so an item points at one stream whether or not that stream is stitched.

    Rows are written for every file whose census names its streams, one per
    stream; a file with one stream in a polarity gets that one row, and its
    item points at it, which means what the polarity has always meant. An
    item with no ``stream_id`` spans every MS1 scan of its polarity, by
    meaning and not by date: an item made before the table existed, one of a
    polarity pooled from several streams, and one of a file with no census
    all carry NULL, and a NULL is never filled in afterwards.

    **A stream carries a census and no map; a composite carries the map and
    no census.** A composite has no scans of its own, so ``signature_key``,
    ``acquisition_params``, ``scan_count``, ``blocks``, ``t_first`` and
    ``t_last`` are NULL on it, and its ``signature`` holds its polarity. The
    ``census_or_map`` check pins both shapes, so a reader tells the two apart
    by either; ``not_its_own_composite`` says what it says.

    **A rebuild updates a file's rows in place**, matched on (file, key): a
    stream keeps its id, and whatever points at it still does. A composite's
    key is fixed by its polarity (``composite <polarity>``), so it comes out
    the same on every run. A row the new census no longer gives is deleted -
    unless an item still reads it, which the database refuses: such a row is
    kept, and the file's processing detail names it and the item, until the
    item is gone.

    Two names for a stream, kept apart on purpose:

    - ``stream_key`` is the stream's name in ITS file, and is what selects
      its scans there - the reader's selection and the labels of the peak
      store both take it. The same experiment can be keyed differently in
      another file of its method (a run stopped before a repeated experiment
      came round names the first one by its signature alone), so the key is
      unique within a file and compared across files by nothing.
    - ``signature_key``, ``scan_segment`` and ``scan_event`` are the stream's
      identity, which reads the same in every file of one method: what it
      measured, and the experiment's segment and event number. Which of the
      three a comparison across files uses is the comparison's own choice.

    The rest is the stream's census at the time the row was written: taken
    from the file, never configured.
    """

    __tablename__ = "acquisition_stream"
    __table_args__ = (
        # Also the index that finds a file's streams and that the file's ON
        # DELETE CASCADE walks: sample_file_id leads it, so the column needs
        # none of its own.
        UniqueConstraint(
            "sample_file_id", "stream_key", name="uq_acquisition_stream_file_key"
        ),
        # What the two references on the pair point at: an item's and a
        # segment's. Both carry the file, so a pointer into another file
        # cannot be written.
        UniqueConstraint(
            "sample_file_id", "stream_id", name="uq_acquisition_stream_file_stream"
        ),
        ForeignKeyConstraint(
            ["sample_file_id", "composite_stream_id"],
            ["acquisition_stream.sample_file_id", "acquisition_stream.stream_id"],
        ),
        CheckConstraint(
            "(stitch IS NULL"
            " AND signature_key IS NOT NULL AND scan_count IS NOT NULL"
            " AND blocks IS NOT NULL AND t_first IS NOT NULL AND t_last IS NOT NULL)"
            " OR (stitch IS NOT NULL AND composite_stream_id IS NULL"
            " AND signature_key IS NULL AND acquisition_params IS NULL"
            " AND scan_count IS NULL AND blocks IS NULL"
            " AND t_first IS NULL AND t_last IS NULL)",
            name="census_or_map",
        ),
        CheckConstraint(
            "composite_stream_id IS NULL OR composite_stream_id <> stream_id",
            name="not_its_own_composite",
        ),
    )

    stream_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    # CASCADE: a stream is a description of part of its file and has no
    # meaning without it.
    sample_file_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_file.sample_file_id", ondelete="CASCADE"),
    )
    # As wide as method_binding.signature_class, which holds the signature
    # keys of a whole polarity joined together. A composite's key is
    # "composite <polarity>": it selects no scans, and names the row in its
    # file.
    stream_key: Mapped[str] = mapped_column(String(512))
    # The census of a stream, NULL on a composite (census_or_map):
    signature_key: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    # Counted from 1, as the method counts them. Both NULL where the file
    # records no experiment, which is an acquisition started with no method
    # loaded, and on a composite.
    scan_segment: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    scan_event: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # The parsed fields of the signature, as the census reports them, and
    # only those. A composite's holds its polarity and MS order, and
    # "composite": true.
    signature: Mapped[dict] = mapped_column(JSON)
    # The attributes of section 4.1 as the census samples them from the
    # stream's scans - the trailer values the sampled scans agree on, the
    # names of those that varied, and what was sampled (``acquisition_params``
    # of ``mascope_thermo.streams.scan_streams``). What the stitch rule and
    # the repeat guard read. NULL on a composite - SQL NULL, which the shape
    # check reads, and not the JSON text "null" the type would otherwise
    # store a None as.
    acquisition_params: Mapped[Optional[dict]] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
    scan_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Contiguous runs of the stream's scans: 1 for an experiment that runs
    # once, the number of repeats for one that alternates with another.
    blocks: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # First and last scan time [s] from the start of the acquisition.
    t_first: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    t_last: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # The composite this stream is a segment of (section 4.5). NULL on a
    # composite row itself, and on every stream of a file that has none.
    # The reference is on (sample_file_id, composite_stream_id), in
    # __table_args__, so a segment points at a composite of its own file.
    #
    # No ON DELETE action, as for sample_item.stream_id: a composite goes
    # only with its file or when the new census no longer gives it, its
    # segments unpointed first, and a segment left pointing at a composite
    # deleted on its own is a fault to refuse. Indexed for the question
    # asked of a composite, its segments.
    composite_stream_id: Mapped[Optional[str]] = mapped_column(
        String(16), nullable=True, index=True
    )
    # On a composite row: its own polarity's part of the stitch map the peak
    # store records (``mascope_signal.stitch``) - {"rule": the rule's
    # version, "runs": [[lower, upper, stream_key], ...] the m/z each segment
    # owns with the owner named by its key in this file, "source": whether
    # the rule or a layout drew them, "notes": what was left out}. The store
    # names an owner by its place among the store's streams, which no column
    # here holds; the key is what the row beside it carries. NULL on every
    # other row - SQL NULL, as for acquisition_params, since the shape check
    # reads it.
    stitch: Mapped[Optional[dict]] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )


class Ms2Group(Base):
    """One MS2 group of a sample file: the group inventory.

    A file's MS2 scans are grouped by polarity, parent peak and activation in
    its MS2 store (``mascope_signal.ms2_store``), and this table holds one row
    per group, so that which samples of a batch have MS2, of which
    precursors, at what energies, is one query rather than a read of every
    file (``docs/dev/ms2_analysis.md``, section 2.3).

    **Written when the store is**, from the store and over all of each
    group's scans (``Ms2Store.inventory``): when the file is registered after
    its conversion, and when re-processing writes its store again or removes
    it; the MS2 store backfill fills it for a file whose store was written
    before. A file's rows are replaced whole each time, and go with the file.

    **A sample's groups** are its file's in its polarity whose span meets
    its window (``api/new/ms2/inventory.py``): a row is the file's, and a
    sample reads the groups whose scans fall in its window, as it reads the
    store.

    The columns are the group's record in the MS2 summary, with what its
    scans' filters give alike and its located precursor.
    """

    __tablename__ = "ms2_group"

    # CASCADE: a group is a description of part of its file. The key leads
    # with the file, so it is also the index that finds a file's groups, a
    # sample's (by its polarity), and that the cascade walks.
    sample_file_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_file.sample_file_id", ondelete="CASCADE"),
        primary_key=True,
    )
    polarity: Mapped[str] = mapped_column(String(1), primary_key=True)
    # The group key's one string form (``ms2_store.group_key``): the parent
    # peak m/z with four decimals, "@", the activation; "137.0960@hcd25.00".
    precursor_key: Mapped[str] = mapped_column(String(256), primary_key=True)
    # The parent peak m/z the scans were grouped at, which the key spells.
    parent_peak_mz: Mapped[float] = mapped_column(Float)
    # As the scans' filters give it, "" when they name none.
    activation: Mapped[str] = mapped_column(String(256))
    # Parsed from the activation: "hcd", "cid@hcd" for a chained one; the
    # NCE, NULL where the activation has no one energy.
    activation_kind: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    nce: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # The HCD energies [V] the trailer gives, averaged over the scans, one
    # per step within a scan: the summary's "hcd_energy".
    hcd_energy: Mapped[list] = mapped_column(JSON)
    # Every isolation width the scans used, narrowest first, each with its
    # scan count: [{"isolation_width": 1.0, "scan_count": 12}].
    isolation_widths: Mapped[list] = mapped_column(JSON)
    scan_count: Mapped[int] = mapped_column(Integer)
    # The first and last scan's time [s] from the start of the acquisition.
    t_min: Mapped[float] = mapped_column(Float)
    t_max: Mapped[float] = mapped_column(Float)
    # The outer bounds of the scans' scan ranges [m/z].
    low_mass: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    high_mass: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # The precursor (``docs/dev/ms2_analysis.md``, section 2.5), on the
    # instrument's axis as the store holds it: located once per parent peak,
    # in the lowest-energy spectrum of its groups that holds a candidate, so
    # the same on every group of it - its m/z, its intensity there and that
    # spectrum's activation; NULL for one located in none, and for a row of a
    # store written before it was located.
    located_precursor_mz: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    located_precursor_intensity: Mapped[Optional[float]] = mapped_column(
        Float, nullable=True
    )
    located_precursor_activation: Mapped[Optional[str]] = mapped_column(
        String(256), nullable=True
    )
    # This group's own peak followed from the located precursor; NULL where
    # the precursor is spent.
    precursor_mz: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    precursor_intensity: Mapped[Optional[float]] = mapped_column(Float, nullable=True)


class SampleItem(Base):
    """
    Represents a processed sample derived from a sample file.

    Each sample_item is a time-windowed segment of a sample_file that has been
    analyzed and matched against target collections. Multiple sample_items can
    be created from a single sample_file.
    """

    __tablename__ = "sample_item"
    # The rung has to be one of the four, because the column is only ever
    # read by counting: a misspelling would be written and then disappear
    # from every count, which is the one way a column like this fails
    # silently. The item models validate it too, and this catches whatever
    # does not go through them. Adding a rung means a migration - the
    # schema-drift test does not compare check constraints.
    __table_args__ = (
        CheckConstraint(
            "bound_by IS NULL OR bound_by IN ("
            + ", ".join(f"'{rung}'" for rung in BINDING_RUNGS)
            + ")",
            name="bound_by_rung",
        ),
        # The stream an item reads is a stream of its own file: the
        # reference carries the file, and a NULL stream_id leaves the pair
        # unchecked, so an item made before streams is as it was.
        ForeignKeyConstraint(
            ["sample_file_id", "stream_id"],
            ["acquisition_stream.sample_file_id", "acquisition_stream.stream_id"],
        ),
        # The question a refresh asks: which parts does this batch already
        # hold. Partial, since only a copy carries a key, and most items are
        # the acquisition record's own.
        Index(
            "ix_sample_item_sample_batch_id_origin_key",
            "sample_batch_id",
            "origin_key",
            postgresql_where=text("origin_key IS NOT NULL"),
        ),
    )

    sample_item_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    sample_batch_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_batch.sample_batch_id", ondelete="CASCADE"),
        index=True,
    )
    sample_file_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_file.sample_file_id", ondelete="CASCADE"),
        index=True,
    )
    sample_item_name: Mapped[str] = mapped_column(String(256))
    sample_item_type: Mapped[str] = mapped_column(String(64))
    locked: Mapped[int] = mapped_column(
        Integer,
        server_default=text(f"'{sample_item_config.DEFAULT_LOCKED_STATUS}'"),
    )
    sample_item_attributes: Mapped[Optional[dict]] = mapped_column(JSON)
    filter_id: Mapped[Optional[str]] = mapped_column(String(6))
    tic: Mapped[Optional[float]] = mapped_column(Float)
    polarity: Mapped[Optional[str]] = mapped_column(String(1))
    ionization_mode_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey(
            "ionization_mode.ionization_mode_id",
            ondelete="SET NULL",
        ),
    )
    # Which rung of the binding ladder auto-processing used to give this item
    # the mode above - a ``binding_rungs.BINDING_RUNGS`` value
    # (``docs/dev/ingest_routing_and_splitting.md``, section 5.2).
    #
    # "Auto-processing" is the whole of it. Three ways to be NULL, and all of
    # them mean the same thing - this item was not routed:
    #
    # - auto-processing made it before the column existed;
    # - it was made some other way - built by hand, or imported into a batch,
    #   which resolves the mode by filename token and still records nothing,
    #   because what this answers is how a file was ROUTED and an import is
    #   not that;
    # - somebody changed its mode through the item API afterwards, which
    #   clears this (see ``update_sample_item``): whatever rung decided the
    #   old mode did not decide the one it has now.
    #
    # So a count by rung is a count of ingested files, which is the only
    # population the question is about.
    #
    # No NULL is ever filled in afterwards: a rung is a decision, and
    # re-deriving one for an item already processed is what section 9.1
    # forbids. A count therefore covers the files processed since the column
    # shipped, which is the window any question about routing is asked over
    # anyway.
    #
    # The rung outlives the mode. Deleting an ionization mode sets the column
    # above to NULL and leaves this one as it was, which is the honest record
    # - that rung did bind this item - so a count by rung includes items whose
    # mode no longer exists.
    #
    # A file re-processed under the modes its own items held carries their
    # rung forward rather than taking one for the re-processing, NULL
    # included: copying a mode forward is nobody's decision, so it must not
    # look like one.
    bound_by: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    # The binding that bound it, where ``bound_by`` is "method". Left as the
    # binding this item took even after that binding re-points, because the
    # pair of this and ``ionization_mode_id`` above is the audit trail: items
    # whose binding now names another mode are exactly what a re-point leaves
    # behind, and finding them is a query rather than a reconstruction.
    #
    # Indexed because that is the query - by binding, not by item - and
    # because without it deleting one binding would scan every item to set
    # this NULL.
    method_binding_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("method_binding.method_binding_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # The scan stream this item reads (``AcquisitionStream``): its polarity's
    # composite where the file holds one, else its polarity's one stream.
    # NULL means the item spans every MS1 scan of its polarity: what an item
    # meant before streams could be read apart. So a NULL is never filled in
    # afterwards - an item made under the polarity rule says what it said
    # (``docs/dev/ingest_routing_and_splitting.md``, sections 4.4 and 9.1).
    #
    # No ON DELETE action, deliberately. A stream row goes with its file, and
    # on a rebuild only where nothing reads it: the rows are updated in place
    # and a stream keeps its id, so an item keeps pointing at the same
    # stream, and a row the new census no longer gives is kept while an item
    # still reads it (AcquisitionStream). An item pointing at a stream being
    # deleted is therefore a fault to refuse, and SET NULL would instead turn
    # it, silently, into an item over the whole polarity.
    #
    # Indexed for the question asked the other way round - a stream's items -
    # and so that deleting a stream does not scan every item for references.
    # The reference itself is on (sample_file_id, stream_id), in
    # __table_args__.
    stream_id: Mapped[Optional[str]] = mapped_column(
        String(16), nullable=True, index=True
    )
    t0: Mapped[Optional[float]] = mapped_column(Float)
    t1: Mapped[Optional[float]] = mapped_column(Float)
    # Which part of the acquisition record a copy was made from: a digest of
    # the part's natural key (``api.controllers.sample.lib.origin_key``),
    # taken from the source when the copy is made and never edited, so a
    # refreshed batch can tell which of its recipe's samples it holds
    # (``docs/dev/sample_filters_and_metadata.md``, section 4.3). The natural
    # key rather than the source's id, because a file's acquisition samples
    # are made again when it is re-processed; a column of its own rather
    # than the copy's window, because the window is editable on a copy.
    #
    # NULL on every item the copy path did not make - the acquisition
    # record's own items, and items made by hand - and on copies made before
    # the column, until ``backfill_origin_keys`` is run.
    origin_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    sample_item_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    sample_item_utc_modified: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )

    # Relationships
    sample_batch = relationship("SampleBatch", back_populates="sample_items")
    sample_file = relationship("SampleFile", back_populates="sample_items")
    # passive_deletes=True: rely on the DB's ON DELETE CASCADE (defined on every
    # match_*.sample_item_id FK) instead of loading every child row into the ORM
    # to delete it. Essential for deleting samples/batches/datasets with large
    # match tables (match_isotope) without timing out.
    match_sample = relationship(
        "MatchSample",
        back_populates="sample_item",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )
    match_collection = relationship(
        "MatchCollection",
        back_populates="sample_item",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )
    match_compound = relationship(
        "MatchCompound",
        back_populates="sample_item",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )
    match_ion = relationship(
        "MatchIon",
        back_populates="sample_item",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )
    match_isotope = relationship(
        "MatchIsotope",
        back_populates="sample_item",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )
    match_rating = relationship(
        "MatchRating",
        back_populates="sample_item",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )
    peak_assignment_run = relationship(
        "PeakAssignmentRun",
        back_populates="sample_item",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )
    peak_assignment = relationship(
        "PeakAssignment",
        back_populates="sample_item",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )
    batch_peak_occurrence = relationship(
        "BatchPeakOccurrence",
        back_populates="sample_item",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )


@event.listens_for(SampleItem, "after_update")
def update_sample_batch_on_sample_item_change(mapper, connection, target):
    """Update SampleBatch timestamp when SampleItem changes."""
    if target.sample_batch_id:
        stmt = (
            update(SampleBatch)
            .where(SampleBatch.sample_batch_id == target.sample_batch_id)
            .values(sample_batch_utc_modified=dt.now(timezone.utc))
        )
        connection.execute(stmt)
        runtime.logger.debug(
            f"Updated SampleBatch '{target.sample_batch_id}' "
            "timestamp due to SampleItem change."
        )


class TargetCollection(Base):
    """Collection of target compounds for analysis."""

    __tablename__ = "target_collection"

    target_collection_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    target_collection_name: Mapped[str] = mapped_column(String(256))
    target_collection_description: Mapped[Optional[str]] = mapped_column(Text)
    target_collection_type: Mapped[str] = mapped_column(
        String(64),
        server_default=text(
            f"'{target_collection_config.DEFAULT_TARGET_COLLECTION_TYPE}'"
        ),
    )
    workspace_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("workspace.workspace_id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    # The reference source a list-backed collection was built from, and the
    # version it was built from: the source row's natural key, kept as text
    # rather than a foreign key so that ``reference sync --prune`` deleting
    # the version's row cannot lose the pin. Null for a collection someone
    # built; a collection is list-backed when the name is set. Only the
    # materialization of a source writes them, never the create and update
    # routes.
    reference_source_name: Mapped[Optional[str]] = mapped_column(
        String(64), index=True, nullable=True
    )
    reference_source_version: Mapped[Optional[str]] = mapped_column(
        String(128), nullable=True
    )

    # Relationships
    workspace = relationship("Workspace", back_populates="target_collections")
    sample_batch = relationship(
        "TargetCollectionInSampleBatch",
        back_populates="target_collection",
        cascade="all, delete, delete-orphan",
    )
    target_compound = relationship(
        "TargetCompoundInTargetCollection",
        back_populates="target_collection",
        cascade="all, delete, delete-orphan",
    )
    match_collection = relationship(
        "MatchCollection",
        back_populates="target_collection",
        cascade="all, delete, delete-orphan",
    )
    calibration_ionization_modes = relationship(
        "IonizationMode",
        foreign_keys="IonizationMode.calibration_collection_id",
        back_populates="calibration_collection",
    )
    diagnostic_ionization_modes = relationship(
        "IonizationMode",
        foreign_keys="IonizationMode.diagnostic_collection_id",
        back_populates="diagnostic_collection",
    )


class TargetCollectionInSampleBatch(Base):
    """Junction table linking target collections to sample batches."""

    __tablename__ = "target_collection_in_sample_batch"

    target_collection_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("target_collection.target_collection_id", ondelete="CASCADE"),
        primary_key=True,
    )
    sample_batch_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_batch.sample_batch_id", ondelete="CASCADE"),
        primary_key=True,
    )

    # Relationships
    target_collection = relationship("TargetCollection", back_populates="sample_batch")
    sample_batch = relationship("SampleBatch", back_populates="target_collection")


class TargetCompoundInTargetCollection(Base):
    """Junction table linking target compounds to target collections."""

    __tablename__ = "target_compound_in_target_collection"

    target_compound_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("target_compound.target_compound_id", ondelete="CASCADE"),
        primary_key=True,
    )
    target_collection_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("target_collection.target_collection_id", ondelete="CASCADE"),
        primary_key=True,
    )
    # An anchor a file need not hold: a compound of a calibration collection
    # that a site's background carries on some instruments and not on others
    # (the shipped Uronium, positive calibrants' siloxanes and caprolactam).
    # A TOF fit's kept-line share counts its lines only where the fit kept
    # them (``TofCalibrationHandler._fitted_on``), so a file without them is
    # held to the rest of the collection. Read by calibration alone; matching
    # reads every compound alike.
    optional_anchor: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    # Relationships
    target_collection = relationship(
        "TargetCollection", back_populates="target_compound"
    )
    target_compound = relationship("TargetCompound", back_populates="target_collection")


class TargetCompound(Base):
    """Target compound definition."""

    __tablename__ = "target_compound"

    # Mass-based compounds (a bare number instead of a composition) were retired
    # with the molmass fork - ions and isotopes are computed from the formula, so
    # a mass alone can never yield an isotope pattern. The Pydantic models
    # already refuse them, but only for requests arriving over HTTP: a db
    # script, hand-written SQL or a restored dump bypasses them entirely, so
    # the rule lives here too. Mirrors _NUMERIC_MASS in the request model; note
    # it is a regex and not a float() parse because "NaN" is sodium nitride, a
    # formula that must keep working. Added NOT VALID by migration
    # e2d4a91c7b06, so legacy rows survive an upgrade while no new one lands.
    # Bracket isotope notation is rejected alongside it: isotopes are always
    # generated from the formula, so pinning one on the compound asks for a
    # monoisotopic species where a full pattern gets computed anyway. Caret
    # isotopes ('^N') stay allowed - those name a labelled reagent, a different
    # substance, and are in active production use.
    __table_args__ = (
        CheckConstraint(
            r"target_compound_formula !~ "
            r"'^[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?$'",
            name="formula_not_a_mass",
        ),
        CheckConstraint(
            r"target_compound_formula !~ '\[[0-9]+[A-Za-z]|[A-Za-z]\[[0-9]+\]'",
            name="formula_no_bracket_isotope",
        ),
    )

    target_compound_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    target_compound_name: Mapped[Optional[str]] = mapped_column(Text)
    target_compound_formula: Mapped[str] = mapped_column(String(256))
    cas_number: Mapped[Optional[str]] = mapped_column(String(12))
    # Structure identity (FAIR I3), all optional. `inchikey` is the link to
    # reference chemistry - matched against `reference_compound.inchikey`, the
    # cross-source key, at query time. There is deliberately no FK to a
    # reference row: every ingest replaces those rows with new ids, and a
    # prune deletes the old ones.
    inchikey: Mapped[Optional[str]] = mapped_column(String(27), index=True)
    inchi: Mapped[Optional[str]] = mapped_column(Text)
    smiles: Mapped[Optional[str]] = mapped_column(Text)

    # Relationships
    target_collection = relationship(
        "TargetCompoundInTargetCollection",
        back_populates="target_compound",
        cascade="all, delete, delete-orphan",
    )
    target_ion = relationship(
        "TargetIon",
        back_populates="target_compound",
        cascade="all, delete, delete-orphan",
    )
    match_compound = relationship(
        "MatchCompound",
        back_populates="target_compound",
        cascade="all, delete, delete-orphan",
    )


class TargetIon(Base):
    """Target ion derived from target compound and ionization mechanism."""

    __tablename__ = "target_ion"

    target_ion_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    target_compound_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("target_compound.target_compound_id", ondelete="CASCADE"),
    )
    ionization_mechanism_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("ionization_mechanism.ionization_mechanism_id", ondelete="CASCADE"),
        index=True,
    )
    target_ion_formula: Mapped[str] = mapped_column(String(256))
    filter_params: Mapped[Optional[dict]] = mapped_column(JSON)

    # Relationships
    target_compound = relationship("TargetCompound", back_populates="target_ion")
    ionization_mechanism = relationship(
        "IonizationMechanism", back_populates="target_ion"
    )
    target_isotope = relationship(
        "TargetIsotope",
        back_populates="target_ion",
        cascade="all, delete, delete-orphan",
    )
    match_ion = relationship(
        "MatchIon",
        back_populates="target_ion",
        cascade="all, delete, delete-orphan",
    )
    match_rating = relationship(
        "MatchRating",
        back_populates="target_ion",
        cascade="all, delete, delete-orphan",
    )


class StandardMechanism(TypeDecorator):
    """``IonizationMechanism.ionization_mechanism``: read in the standard adduct
    notation, whichever notation the row holds.

    A mechanism is stored as ``[M-H]-``, the spelling the write validator
    answers, but a row written before that holds the legacy ``-H+`` until a
    migration rewrites it. Every reader goes through the column type, so the
    listing, the engine's channel tables, the match records and the exports see
    one spelling for one mechanism either way; text that reads as neither
    notation is read as it is, so a row the write rules refuse is still
    reported for what it is.

    Writes and comparisons pass through unconverted: the validator has already
    answered the standard spelling, and a lookup by spelling has to reach the
    row as it is stored, which is what ``mechanism_spellings`` is for.
    """

    impl = String
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is None:
            return value
        return _read_mechanism(value)


@lru_cache(maxsize=1024)
def _read_mechanism(value: str) -> str:
    """A stored mechanism in the standard notation, once per spelling.

    Every row of a query that selects the column comes through here, the
    target-isotope and match-record listings once per isotope or ion, and a
    deployment holds a few dozen spellings at most.
    """
    # Imported here: the composition package pulls in the finder's
    # dependencies, which nothing else that loads the models needs.
    from mascope_tools.composition.mechanism_notation import mechanism_key

    return mechanism_key(value)


def _adduct_row(value: str | None):
    """A mechanism's structured row, or None where it reads as neither
    notation."""
    from mascope_tools.composition.mechanism_notation import (
        MechanismNotationError,
        to_row,
    )

    if value is None:
        return None
    try:
        return to_row(value)
    except MechanismNotationError:
        return None


class IonizationMechanism(Base):
    """Ionization mechanism table.

    A mechanism is its notation string, ``[M+H]+``, and beside it the same
    mechanism as a structured row (``mascope_tools.composition.
    mechanism_notation.AdductRow``): whether a species is added or removed,
    its formula and charge, how many molecules the ion holds, the neutral it
    loses. The string decides: setting it writes the row's columns from it
    (:meth:`_write_row`), so the two cannot disagree. What follows from the
    row - the ion's polarity and charge, its mass shift, the display form and
    the legacy spelling - is derived rather than stored. Only ``name`` is
    stored and not derived: what people call the mechanism.

    The row's columns are NULL only on a row whose string reads as neither
    notation; the migration that added them refuses to run on such a row,
    and the write validator never stores one.
    """

    __tablename__ = "ionization_mechanism"

    ionization_mechanism_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    ionization_mechanism_polarity: Mapped[str] = mapped_column(String(1))
    ionization_mechanism: Mapped[str] = mapped_column(
        StandardMechanism(256), unique=True
    )
    # "add" or "remove": what the mechanism does with its species.
    operation: Mapped[Optional[str]] = mapped_column(String(6), nullable=True)
    # The species added or removed, a formula ("H", "(CH4N2O)H", "(H)2" for
    # the two protons of [M+2H]2+); empty for the electron of [M]+.
    species: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    # The charge the species carries, all of it: +1 for a proton, -1 for
    # bromide or the electron, +2 for [M+2H]2+.
    species_charge: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # How many molecules the ion holds: 2 for [2M+H]+.
    multimer_n: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # The neutral the ion loses, a formula: "H2O" for [M+H-H2O]+.
    neutral_loss: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    # What people call the mechanism, "protonation"; not derived.
    name: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)

    @validates("ionization_mechanism")
    def _write_row(self, key, value):
        """Write the row's columns from the mechanism as it is set."""
        row = _adduct_row(value)
        self.operation = row.operation if row else None
        self.species = row.species if row else None
        self.species_charge = row.species_charge if row else None
        self.multimer_n = row.multimer_n if row else 1
        self.neutral_loss = row.neutral_loss if row else None
        return value

    @property
    def adduct_row(self):
        """The mechanism as a structured row, read from its columns; None for
        a row whose string reads as neither notation."""
        from mascope_tools.composition.mechanism_notation import AdductRow

        if self.operation is None or self.species_charge is None:
            return None
        return AdductRow(
            operation=self.operation,
            species=self.species or "",
            species_charge=self.species_charge,
            multimer_n=self.multimer_n or 1,
            neutral_loss=self.neutral_loss,
            name=self.name,
        )

    @property
    def ion_charge(self) -> int | None:
        """The charge of the ion the mechanism makes, derived from the row."""
        row = self.adduct_row
        return row.ion_charge if row else None

    @property
    def mass_shift(self) -> float | None:
        """What the mechanism adds to its molecules' mass, in Da, derived
        from the row (``mascope_tools.composition.utils.mass_shift``)."""
        from mascope_tools.composition.utils import mass_shift

        row = self.adduct_row
        if row is None:
            return None
        try:
            return mass_shift(row)
        except Exception:  # noqa: BLE001 - a row older rules let through has no mass
            return None

    @property
    def legacy_notation(self) -> str | None:
        """The mechanism in the legacy notation, derived from the row; None
        for what that notation cannot say."""
        row = self.adduct_row
        return row.legacy if row else None

    # Relationships
    target_ion = relationship(
        "TargetIon",
        back_populates="ionization_mechanism",
        cascade="all, delete, delete-orphan",
    )


class IonizationMode(Base):
    """Ionization mode configuration: one version of an ionization setup.

    A row is one version, and is not edited in what a run computes from it:
    an edit of the polarity, the mechanisms or the collections inserts the
    next version and marks this one inactive (``api.new.ionization.modes.
    versions``). The name, the token and the instrument scope change no
    result and are edited on the active row in place. A sample item keeps the
    version it was bound under until it is re-processed.
    """

    __tablename__ = "ionization_mode"

    ionization_mode_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    ionization_mode_name: Mapped[str] = mapped_column(String(256))
    ionization_mode_token: Mapped[Optional[str]] = mapped_column(String(256))
    # The instrument this mode belongs to, or NULL for every instrument. A
    # filter on the automatic rungs, not on a person's choice: it decides which
    # modes a file name's tokens are matched against, so the same token can
    # mean one chemistry on one instrument and another elsewhere, and a mode
    # that is only ever run on one instrument stops competing for every other
    # instrument's file names. Where a scoped and an unscoped mode match one
    # polarity and the scoped token covers the shared one, the instrument's own
    # wins; a name carrying two different tokens stays ambiguous.
    instrument: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    instrument_id: Mapped[Optional[str]] = _instrument_link()
    ionization_mode_polarity: Mapped[str] = mapped_column(String(1))
    ionization_mechanism_ids: Mapped[list[str]] = mapped_column(JSON)
    # The chemistry this row stands for, the same string on every server, for
    # the modes Mascope ships (mascope_backend.ionization_catalogue). NULL on a
    # mode the deployment made, which is every mode it names itself. A row that
    # has one owns its name, polarity and mechanisms: only its target
    # collections are the deployment's to set.
    system_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    #: 1 for the setup as made, one more for each edit that changed what a
    #: run computes from it.
    version: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    #: False once a later version has replaced this one. Only active rows are
    #: offered, routed to or edited; an inactive one is kept for what was
    #: bound under it.
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    #: The isotopic purity of the setup's labelled reagent, the heaviest
    #: isotope's fraction (``custom_elements.label_purity``): what a run reads a
    #: labelled ion's envelope at. The library's own default (0.98, ``^N``'s
    #: ``default_purity``; the models do not import the composition package),
    #: so a setup that never set it searches as every run did before.
    label_purity: Mapped[float] = mapped_column(
        Float, default=0.98, server_default=text("0.98")
    )
    #: The version this one replaced, NULL on a first version.
    supersedes_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("ionization_mode.ionization_mode_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    calibration_collection_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("target_collection.target_collection_id", ondelete="SET NULL"),
    )
    diagnostic_collection_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("target_collection.target_collection_id", ondelete="SET NULL"),
    )

    # Relationships
    calibration_collection = relationship(
        "TargetCollection",
        foreign_keys=[calibration_collection_id],
        back_populates="calibration_ionization_modes",
    )
    diagnostic_collection = relationship(
        "TargetCollection",
        foreign_keys=[diagnostic_collection_id],
        back_populates="diagnostic_ionization_modes",
    )

    # Declared after the columns so the indexes can name `instrument` itself,
    # which an expression index needs.
    __table_args__ = (
        # A token is unique among the modes that could match the same file,
        # which is not the same as unique outright. An instrument runs several
        # chemistries and two instruments name theirs in their own way, so a
        # site has to be able to spell "nitrate" the same in the file names of
        # two instruments and mean a different mode by it (#1463). Measured on
        # the production fleet: 13 of 16 instruments on one server have run
        # more than one chemistry, one of them 55.
        #
        # Two partial indexes rather than one on (token, instrument), because
        # Postgres counts NULLs as distinct: a plain composite would let two
        # unscoped modes share a token, which is the ambiguity this whole rule
        # exists to prevent.
        #
        # Among the active versions only: a superseded version keeps the
        # token it had, and its successor usually has the same one.
        Index(
            "uq_ionization_mode_token_global",
            "ionization_mode_token",
            unique=True,
            postgresql_where=text("instrument IS NULL AND is_active"),
        ),
        # Folded, like every other comparison of an instrument name
        # (`method_keys.instrument_key`): `ORBI-1` and `orbi-1` are one
        # instrument, so two modes scoped to those spellings must not both
        # claim a token.
        Index(
            "uq_ionization_mode_token_per_instrument",
            "ionization_mode_token",
            func.lower(instrument),
            unique=True,
            postgresql_where=text("instrument IS NOT NULL AND is_active"),
        ),
        # A chemistry Mascope ships is one setup on a server: every version of
        # it carries the key, and one of them is active.
        Index(
            "uq_ionization_mode_system_key",
            "system_key",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )


class MethodBinding(Base):
    """What chemistry an acquisition method has been seen to run.

    One row per (instrument, method key, signature class): the identity
    ``mascope_backend.method_keys`` builds, digested into ``binding_key`` so
    that the uniqueness is a single short index rather than one over three
    wide columns. The readable columns beside it are what a person reads.

    The row is learned from files that routed on a stronger rung - a
    declaration, a person's choice, or the filename token - and is what lets a
    later file of the same method route without a token
    (``docs/dev/ingest_routing_and_splitting.md``, section 5.3).

    ``chemistry_keys`` is the history the routing decision rests on: the
    distinct chemistries this key has been seen with. A key routes only while
    that list holds exactly one, so a method used with two reagent bottles
    stops routing rather than picking whichever was seen last.
    """

    __tablename__ = "method_binding"
    __table_args__ = (UniqueConstraint("binding_key", name="uq_method_binding_key"),)

    method_binding_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    # Digest of the three columns below; see method_keys.binding_digest.
    binding_key: Mapped[str] = mapped_column(String(64))
    instrument: Mapped[str] = mapped_column(String(64))
    instrument_id: Mapped[Optional[str]] = _instrument_link()
    # "" when the instrument reported no method name, or one that never
    # varies. Such a binding keys on the signature class alone and yields to
    # the filename token.
    method_key: Mapped[str] = mapped_column(String(256))
    signature_class: Mapped[str] = mapped_column(String(512))
    # The mode a file of this method binds to. SET NULL rather than CASCADE:
    # the history in chemistry_keys is still worth keeping when a mode is
    # deleted, and a row with no mode routes nothing.
    ionization_mode_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("ionization_mode.ionization_mode_id", ondelete="SET NULL"),
        index=True,
    )
    #: Distinct chemistry keys seen, in the order first seen. More than one
    #: means the key separates nothing and rung 2 is skipped for it.
    chemistry_keys: Mapped[list[str]] = mapped_column(JSON, default=list)
    #: "learned" while the key has been seen with one chemistry, "ambiguous"
    #: once it has been seen with a second. A person confirming a binding
    #: adds a third value, with the column that records who; neither exists
    #: until there is a way to confirm one.
    state: Mapped[str] = mapped_column(String(16))
    #: The rung that last taught this binding - "declared", "explicit" or
    #: "token" - or "history" for a row the backfill script read out of
    #: already-routed files, where the rung each of them took is not recorded.
    source: Mapped[str] = mapped_column(String(16))
    first_seen: Mapped[dt] = mapped_column(TIMESTAMP(timezone=True))
    last_seen: Mapped[dt] = mapped_column(TIMESTAMP(timezone=True))
    #: Observations that taught this binding, one per (file, polarity). NOT a
    #: count of distinct files: a file re-processed weeks later, or re-bound
    #: by a person, is counted again. A file repeating what it already said -
    #: which is what the pipeline's retries do - is not, via the two columns
    #: below. A rung that wants distinct files must count them from the
    #: ACQUISITION sample items, as the backfill script does.
    n_streams: Mapped[int] = mapped_column(Integer, default=0)
    #: The file, and the chemistry, of the last observation folded in. A
    #: repeat of both is ignored; the same file with another chemistry is a
    #: person re-binding it, and counts. Only a CONSECUTIVE repeat - another
    #: file of this key in between defeats the comparison - so what keeps the
    #: pipeline's retries from counting four times is a set shared by the
    #: attempts of one run, not this.
    #:
    #: Deliberately NOT a foreign key. It is a marker, not a reference:
    #: nothing joins it, and a value left behind by a deleted file answers
    #: the only question asked of it - "did this file already say this?" -
    #: exactly as a NULL would. A foreign key would also make every
    #: observation take a lock on a sample_file row, on the ingest path.
    last_sample_file_id: Mapped[Optional[str]] = mapped_column(
        String(16), nullable=True
    )
    last_chemistry_key: Mapped[Optional[str]] = mapped_column(
        String(512), nullable=True
    )
    #: Times an observation contradicted the chemistry this row holds. The
    #: row is never repointed by one: it goes ambiguous instead, and a key
    #: that keeps disagreeing is a method run with more than one reagent.
    #: NOT incremented by the two columns below. A later observation naming
    #: another mode row of the SAME chemistry is not a disagreement - it is
    #: a site that could not edit a mode in use and made a second row for
    #: it - and counting it here would make a report of unreliable keys list
    #: every site that has ever renamed a mode.
    n_disagreements: Mapped[int] = mapped_column(Integer, default=0)
    #: The mode row the newest observations name, while that is not the one
    #: above, and how many of them in a row have named it. The binding
    #: re-points once they reach ``bindings.REPOINT_AFTER``, and the run is
    #: cleared by any observation that names the current row instead - so it
    #: is the last N, not N spread over a year.
    #:
    #: Why a run rather than a straight move: a binding that followed its
    #: newest observation outright would let one corrected file drag a whole
    #: method's routing with it (section 5.3, "Why three"). NULL and 0 mean
    #: every recent observation agrees with the row, which is the ordinary
    #: state.
    candidate_mode_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("ionization_mode.ionization_mode_id", ondelete="SET NULL"),
        index=True,
    )
    n_candidate_streams: Mapped[int] = mapped_column(Integer, default=0)

    # Relationships
    # Both foreign_keys spelled out: two columns of this table point at
    # ionization_mode now, so neither relationship can be inferred.
    ionization_mode = relationship("IonizationMode", foreign_keys=[ionization_mode_id])
    candidate_mode = relationship("IonizationMode", foreign_keys=[candidate_mode_id])


class TargetIsotope(Base):
    """Target isotope table."""

    __tablename__ = "target_isotope"

    target_isotope_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    target_ion_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey(
            "target_ion.target_ion_id",
            ondelete="CASCADE",
        ),
        index=True,
    )
    target_isotope_formula: Mapped[str] = mapped_column(
        String(4096)
    )  # lower length limit #1360 https://github.com/ultra-trace-systems/mascope/issues/1360
    mz: Mapped[float] = mapped_column(Float)
    relative_abundance: Mapped[float] = mapped_column(Float)
    resolution: Mapped[str] = mapped_column(String(8))

    # Relationships
    target_ion = relationship("TargetIon", back_populates="target_isotope")
    match_isotope = relationship(
        "MatchIsotope",
        back_populates="target_isotope",
        cascade="all, delete, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint(
            "relative_abundance >= 0 AND relative_abundance <= 1",
            name="relative_abundance_range",
        ),
    )


class MatchSample(Base):
    """Sample-level match result."""

    __tablename__ = "match_sample"

    match_sample_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    sample_item_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_item.sample_item_id", ondelete="CASCADE"),
        index=True,
    )
    match_score: Mapped[float] = mapped_column(Float)
    match_category: Mapped[int] = mapped_column(Integer)
    sample_peak_intensity_sum: Mapped[float] = mapped_column(Float)
    match_sample_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    match_sample_utc_modified: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )

    # Relationships
    sample_item = relationship("SampleItem", back_populates="match_sample")

    __table_args__ = (
        CheckConstraint("match_score BETWEEN 0 AND 1", name="match_score_range"),
        CheckConstraint("match_category BETWEEN 0 AND 2", name="match_category_range"),
        # One aggregate row per sample; concurrent aggregations must never
        # duplicate it (create_match_samples reads with one_or_none)
        UniqueConstraint("sample_item_id", name="uq_match_sample_sample_item"),
    )


class MatchCollection(Base):
    """Collection-level match result."""

    __tablename__ = "match_collection"

    match_collection_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    sample_item_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_item.sample_item_id", ondelete="CASCADE"),
        index=True,
    )
    target_collection_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("target_collection.target_collection_id", ondelete="CASCADE"),
        index=True,
    )
    match_score: Mapped[float] = mapped_column(Float)
    match_category: Mapped[int] = mapped_column(Integer)
    sample_peak_intensity_sum: Mapped[float] = mapped_column(Float)
    match_collection_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    match_collection_utc_modified: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )

    # Relationships
    sample_item = relationship("SampleItem", back_populates="match_collection")
    target_collection = relationship(
        "TargetCollection", back_populates="match_collection"
    )

    # Indexes
    __table_args__ = (
        CheckConstraint("match_score BETWEEN 0 AND 1", name="match_score_range"),
        CheckConstraint("match_category BETWEEN 0 AND 2", name="match_category_range"),
        # Natural key of the aggregate; guards concurrent upserts
        UniqueConstraint(
            "sample_item_id",
            "target_collection_id",
            name="uq_match_collection_sample_item_target_collection",
        ),
    )


class MatchCompound(Base):
    """Compound-level match result."""

    __tablename__ = "match_compound"

    match_compound_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    sample_item_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_item.sample_item_id", ondelete="CASCADE"),
        index=True,
    )
    target_compound_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("target_compound.target_compound_id", ondelete="CASCADE"),
        index=True,
    )
    match_score: Mapped[float] = mapped_column(Float)
    match_category: Mapped[int] = mapped_column(Integer)
    sample_peak_intensity_sum: Mapped[float] = mapped_column(Float)
    match_compound_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    match_compound_utc_modified: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )

    # Relationships
    sample_item = relationship("SampleItem", back_populates="match_compound")
    target_compound = relationship("TargetCompound", back_populates="match_compound")

    # Indexes
    __table_args__ = (
        CheckConstraint("match_score BETWEEN 0 AND 1", name="match_score_range"),
        CheckConstraint("match_category BETWEEN 0 AND 2", name="match_category_range"),
        # Natural key of the aggregate; guards concurrent upserts
        UniqueConstraint(
            "sample_item_id",
            "target_compound_id",
            name="uq_match_compound_sample_item_target_compound",
        ),
    )


class MatchIon(Base):
    """Ion-level match result."""

    __tablename__ = "match_ion"

    match_ion_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    sample_item_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_item.sample_item_id", ondelete="CASCADE"),
        index=True,
    )
    target_ion_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("target_ion.target_ion_id", ondelete="CASCADE"),
        index=True,
    )
    match_score: Mapped[float] = mapped_column(Float)
    match_category: Mapped[int] = mapped_column(Integer)
    sample_peak_intensity_sum: Mapped[float] = mapped_column(Float)
    match_ion_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    match_ion_utc_modified: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )

    # Relationships
    sample_item = relationship("SampleItem", back_populates="match_ion")
    target_ion = relationship("TargetIon", back_populates="match_ion")

    __table_args__ = (
        CheckConstraint("match_score BETWEEN 0 AND 1", name="match_score_range"),
        CheckConstraint("match_category BETWEEN 0 AND 2", name="match_category_range"),
        # Ordered (backward) scan for best-score-per-ion aggregation
        # (batch match records)
        Index(
            "ix_match_ion_target_ion_id_match_score",
            "target_ion_id",
            "match_score",
        ),
        # Natural key of the aggregate; guards concurrent upserts
        UniqueConstraint(
            "sample_item_id",
            "target_ion_id",
            name="uq_match_ion_sample_item_target_ion",
        ),
    )


class MatchRating(Base):
    """User rating for match quality."""

    __tablename__ = "match_rating"

    match_rating_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    sample_item_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_item.sample_item_id", ondelete="CASCADE"),
        index=True,
    )
    target_ion_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("target_ion.target_ion_id", ondelete="CASCADE"),
        index=True,
    )
    match_rating_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    rating: Mapped[int] = mapped_column(Integer)
    checklist: Mapped[Optional[dict]] = mapped_column(JSON)
    environment: Mapped[Optional[dict]] = mapped_column(JSON)

    # Relationships
    sample_item = relationship("SampleItem", back_populates="match_rating")
    target_ion = relationship("TargetIon", back_populates="match_rating")

    __table_args__ = (CheckConstraint("rating BETWEEN 0 AND 2", name="rating_range"),)


class MatchIsotope(Base):
    """Isotope-level match result."""

    __tablename__ = "match_isotope"

    match_isotope_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    target_isotope_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("target_isotope.target_isotope_id", ondelete="CASCADE"),
        index=True,
    )
    sample_item_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_item.sample_item_id", ondelete="CASCADE"),
        index=True,
    )
    sample_peak_id: Mapped[str] = mapped_column(
        String(20),
        index=True,
    )
    sample_peak_mz: Mapped[float] = mapped_column(Float)
    sample_peak_intensity: Mapped[float] = mapped_column(Float)
    sample_peak_intensity_relative: Mapped[float] = mapped_column(Float)
    sample_peak_tof: Mapped[float] = mapped_column(Float)
    match_abundance_error: Mapped[float] = mapped_column(Float)
    match_mz_error: Mapped[float] = mapped_column(Float)
    match_score: Mapped[float] = mapped_column(Float)
    # Per-peak signal-to-noise of the matched sample peak, when the sample file
    # carries noise data. NULL means "no SNR for this row" (files without noise
    # data, sentinel rows, and every row stored before the column existed); the
    # v2 fit score then falls back to its no-SNR mode for that row.
    signal_to_noise: Mapped[Optional[float]] = mapped_column(Float)
    # Scans an Orbitrap line's ratio to its anchor was read over: those where
    # the line and its anchor are both present. NULL where the ratio is the
    # mean over mean (TOF files, a line without its anchor's series, and every
    # row stored before the column existed).
    ratio_scan_count: Mapped[Optional[int]] = mapped_column(Integer)
    # The matched peak's scan presence counts, as its peak store keeps them:
    # how many of the scans averaged into an Orbitrap peak hold it, and how
    # many those are. The v2 fit score reads a dim line at its mean per scan
    # from them. NULL where the store keeps no counts (TOF files, stores
    # detected before them), for a line without a peak, and on every row
    # stored before the columns existed; such a row scores as without them.
    n_scans: Mapped[Optional[int]] = mapped_column(Integer)
    n_scans_total: Mapped[Optional[int]] = mapped_column(Integer)
    match_isotope_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    match_isotope_utc_modified: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )

    # Relationships
    sample_item = relationship("SampleItem", back_populates="match_isotope")
    target_isotope = relationship("TargetIsotope", back_populates="match_isotope")

    __table_args__ = (
        CheckConstraint("match_score BETWEEN 0 AND 1", name="match_score_range"),
        # One row per evaluated isotope per sample; guards concurrent computes
        UniqueConstraint(
            "sample_item_id",
            "target_isotope_id",
            name="uq_match_isotope_sample_item_target_isotope",
        ),
    )


class PeakAssignmentRun(Base):
    """One peak-centric assignment run over a sample.

    Stores the producing engine and the full configuration (search ranges,
    heuristics, ppm tolerances, stage toggles) so runs are reproducible and
    comparable. PeakAssignment rows belong to exactly one run.

    status values: 'pending', 'running', 'importing', 'completed', 'failed',
    'cancelled'. 'cancelled' is terminal like 'failed' - the read model serves
    only 'completed' runs, and retention reclaims both after the failed grace -
    but kept distinct so an interrupted run is not reported as an engine error.
    'importing' is the non-terminal state an externally computed run assembles
    under while its rows arrive over several requests: unlike 'running' no
    server task owns it, which is why the startup reaper leaves it alone and
    retention holds it under its own grace instead.

    A run is either computed in-app or imported, and ``engine`` is what says
    which. It is never NULL - existing rows were backfilled to the in-app
    identity - so every consumer can compare it without handling a sentinel.
    """

    __tablename__ = "peak_assignment_run"

    peak_assignment_run_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    sample_item_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_item.sample_item_id", ondelete="CASCADE"),
        index=True,
    )
    # Which engine produced this run: the in-app engine ('mascope', reserved
    # from client payloads) or an external one that imported its ledger.
    engine: Mapped[str] = mapped_column(String(64), server_default=text("'mascope'"))
    engine_version: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'pending'"))
    config: Mapped[Optional[dict]] = mapped_column(JSON)
    # The assigned/candidate evidence (fit x plausibility) thresholds this run
    # tiered with. Its own column, not a key in the opaque config, because every
    # row's tier is validated against it. NULL for runs predating the column; an in-app run
    # stamps the thresholds from its config.
    tier_bands: Mapped[Optional[dict]] = mapped_column(JSON)
    # The producing engine's calibration state, disclosed at import time. An
    # import bypasses the server-side m/z verification gate because it
    # calibrates client-side, so this is what a reader judges its mass accuracy
    # by. NULL for in-app runs, whose calibration state is the sample's own.
    calibration: Mapped[Optional[dict]] = mapped_column(JSON)
    # The confidence calibration this run's P(correct) values were read off:
    # the instrument class, whether the curve is provisional, and what it was
    # fit from. One value per run - the engine loads one curve per run - so it
    # lives here rather than repeated in every database-sourced row's
    # provenance, where it cost 90 bytes a row for nothing a reader could not
    # get from the run. SQL NULL when the run was not calibrated (no curve for
    # the instrument) and for imported runs, whose rows carry no P(correct).
    # The detail read folds it back into each row's provenance as
    # `calibrated` / `calibration`, so the row shape the inspector and the SDK
    # see is unchanged.
    confidence_calibration: Mapped[Optional[dict]] = mapped_column(
        JSON(none_as_null=True)
    )
    # The mass-error width an imported run's engine disclosed it scored at:
    # ``sigma_ppm``, ``sigma_source``, ``mu_ppm``, ``mu_source``. An in-app
    # run keeps the same numbers in its config's ``measurement_model`` record,
    # which the runs listing reads instead; an import's config is opaque, so
    # its disclosure needs a place of its own. NULL for in-app runs and for
    # imports that disclosed none.
    scoring_width: Mapped[Optional[dict]] = mapped_column(JSON(none_as_null=True))
    # The importing client's own id for the logical import. What makes the
    # request that *creates* a run idempotent: the row-offset check covers every
    # later chunk, but the first one has no run id yet to be idempotent about,
    # so a retried create would otherwise mint a second run. NULL for in-app
    # runs and for imports that supplied none.
    import_key: Mapped[Optional[str]] = mapped_column(String(64))
    # The arm a decoy run ran (``PeakAssignmentDecoy.arm``: ``mz_shift_ppm=+9``,
    # ``mz_shift_da=+0.35``, ``swap_adducts``), NULL for every other run. A
    # decoy is the in-app engine's own run with its chemistry made wrong on
    # purpose, so the engine column cannot tell it from the sample's result,
    # and every reader that takes a sample's latest run filters on this: the
    # batch fold, the ledger read, the sample status, the recalibration pool.
    decoy: Mapped[Optional[str]] = mapped_column(String(64))
    error: Mapped[Optional[str]] = mapped_column(Text)
    peak_assignment_run_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    peak_assignment_run_utc_completed: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )

    # Relationships
    sample_item = relationship("SampleItem", back_populates="peak_assignment_run")
    peak_assignment = relationship(
        "PeakAssignment",
        back_populates="peak_assignment_run",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        # Admission asks "does this sample have a non-terminal run" before every
        # import and every in-app assign, which is exactly this lookup.
        Index(
            "ix_peak_assignment_run_sample_item_id_status",
            "sample_item_id",
            "status",
        ),
        # One run per client-supplied import id, so a retried create resolves to
        # the run it already made instead of a second one. Postgres treats NULLs
        # here as distinct, so the runs that carry no key are unconstrained.
        UniqueConstraint(
            "sample_item_id",
            "import_key",
            name="uq_peak_assignment_run_sample_item_id_import_key",
        ),
    )


# The keys of a formula-only alternative - the untargeted finder's shortlist
# entry - and the source it names. Exactly these three keys, nothing more: a
# scored contender carries a fit and an adduct, a displaced winner a mechanism,
# and an imported entry whatever its engine chose to say, and every one of
# those stays a dict.
_FORMULA_ONLY_KEYS = frozenset({"assigned_formula", "plausibility", "source"})
_FORMULA_ONLY_SOURCE = "untargeted"


def _is_plausibility(value) -> bool:
    """Whether a value is a chemical plausibility: a JSON number, or null.

    ``bool`` is excluded although it is an ``int`` in Python, so that a stored
    ``true`` never reads back as a plausibility of 1.
    """
    return value is None or (
        isinstance(value, (int, float)) and not isinstance(value, bool)
    )


def pack_alternative(entry):
    """Store a formula-only alternative as ``[formula, plausibility]``.

    Stage B's ``other_candidates`` shortlist reaches a row as entries carrying
    a formula, a chemical plausibility and ``"source": "untargeted"`` - 99 % of
    every stored entry, at about 70 bytes each for 16 bytes of payload.
    Positionally they are a fifth of that. Anything else is stored as the dict
    it is.

    The value types are checked, not just the keys, so that the packed form is
    exactly the domain :func:`unpack_alternative` claims: a two-element list of
    a string and a number-or-null. Without that the two are not inverses, and
    an entry could come back out of the column as something it never was.

    :param entry: One element of a row's ``alternatives`` list.
    :return: The two-element list, or ``entry`` itself when it is not the
        finder's shape.
    """
    if (
        isinstance(entry, dict)
        and set(entry) == _FORMULA_ONLY_KEYS
        and entry["source"] == _FORMULA_ONLY_SOURCE
        and isinstance(entry["assigned_formula"], str)
        and _is_plausibility(entry["plausibility"])
    ):
        return [entry["assigned_formula"], entry["plausibility"]]
    return entry


def unpack_alternative(entry):
    """The stored form back to the dict every reader expects.

    Claims exactly what :func:`pack_alternative` produces and nothing else.
    ``alternatives`` is unvalidated JSON on an imported row - "whatever the
    publishing client sent" - so a stored entry can be a list this column never
    wrote; anything but a string paired with a number or null is left alone
    rather than read as chemistry the client did not state. An entry that *is*
    that pair is indistinguishable from a packed one and is expanded, which
    costs nothing: it round-trips back to the same two elements on the next
    write.

    :param entry: One stored element of a row's ``alternatives`` list.
    :return: The formula-only dict for a packed entry; anything else as it is.
    """
    if (
        isinstance(entry, list)
        and len(entry) == 2
        and isinstance(entry[0], str)
        and _is_plausibility(entry[1])
    ):
        return {
            "assigned_formula": entry[0],
            "plausibility": entry[1],
            "source": _FORMULA_ONLY_SOURCE,
        }
    return entry


class CompactAlternatives(TypeDecorator):
    """``PeakAssignment.alternatives``: a JSON list whose formula-only entries are
    stored positionally and expanded on read.

    Every writer (the engine's bulk insert, an import's, curation's attribute
    writes) and every reader goes through the column type, so the rest of the
    code keeps seeing dicts. The read side accepts both forms, since a row
    written before the packing holds dicts until a migration rewrites it.

    A ``TypeDecorator`` inherits the *behaviour* of its impl but not these
    three flags, so each is restated. Left at the values ``TypeEngine`` supplies
    they are all silently wrong for a JSON column:

    - ``should_evaluate_none``: :class:`~sqlalchemy.types.JSON` declares it as a
      property over ``none_as_null``, which the plain class attribute on
      ``TypeEngine`` shadows. At the inherited ``False`` a ``None`` is not "a
      value this type handles" but an absent one, so the ORM omits the column
      from the INSERT entirely - storing SQL NULL where every other blob on the
      row stores the JSON literal ``null``, and, because a bulk insert batches
      only rows that name the same columns, splitting the ledger's single
      ``executemany`` into one statement per run of rows that agree.
    - ``hashable``: ``JSON`` sets it ``False`` because its values are lists and
      dicts. At the inherited ``True``, uniquing a result that selects this
      column raises a bare ``TypeError: unhashable type`` instead of the error
      that names the column and the type.
    - ``coerce_compared_value``: without it an indexed comparison
      (``alternatives[0] == x``) coerces the right-hand side to *this* type
      rather than the string an index key is, JSON-encoding it and casting it
      ``::JSON`` - for which Postgres has no equality operator, so the query
      fails at execution rather than at review.
    """

    impl = JSON
    cache_ok = True
    should_evaluate_none = True
    hashable = False

    def coerce_compared_value(self, op, value):
        return self.impl.coerce_compared_value(op, value)

    def process_bind_param(self, value, dialect):
        if not isinstance(value, list):
            return value
        return [pack_alternative(entry) for entry in value]

    def process_result_value(self, value, dialect):
        if not isinstance(value, list):
            return value
        return [unpack_alternative(entry) for entry in value]


class SampleMeasurementModel(Base):
    """The measurement model a run-less pass fitted on a sample: the ingest
    fold and the batch ledger's rebuild, which assign a sample without a run to
    record it on.

    One row per sample, the last such pass's. ``config`` holds what a run keeps
    in its own config: the model under ``measurement_model`` and the line-share
    tolerance under ``envelope_tolerance``, so a reader outside a run reads it
    as it reads a run's (``model_readers.recorded_measurement``), where the sample
    has no completed in-app run of its own: a run's record comes first.
    """

    __tablename__ = "sample_measurement_model"

    sample_item_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_item.sample_item_id", ondelete="CASCADE"),
        primary_key=True,
    )
    engine_version: Mapped[str] = mapped_column(String(64))
    config: Mapped[dict] = mapped_column(JSON)
    sample_measurement_model_utc_recorded: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )


class PeakAssignment(Base):
    """Per-peak assignment result for one observed sample peak in a run.

    The unit of result is the observed peak (identified by sample_item_id +
    sample_peak_id, with mz/intensity/tof denormalized as in MatchIsotope).
    The assignment may reference a known target (target_compound_id /
    target_ion_id set, source='database') or a discovered composition
    (source='untargeted'); a person's override is source='manual', and a peak
    the reagent or artifact pre-pass claimed is source='reagent' or
    'artifact'. Every peak of the sample gets exactly one row per
    run - the single-owner-per-peak invariant is enforced by the unique
    constraint on (peak_assignment_run_id, sample_peak_id).

    role values: 'M0', 'iso_child', 'reagent', 'artifact', 'unassigned'.
    source values: 'database', 'untargeted', 'manual', 'reagent', 'artifact'
    (NULL when nothing explained the peak).
    tier values: 'assigned', 'candidate', 'below_assignability', 'unassigned'.
    """

    __tablename__ = "peak_assignment"

    peak_assignment_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    # No index of its own: the (run, peak) unique constraint below leads with
    # this column, so every lookup by run - the ledger read, the batch fold,
    # the run-delete cascade - already has one. A second index here cost
    # 1.5 MB per 200k rows for nothing.
    peak_assignment_run_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey(
            "peak_assignment_run.peak_assignment_run_id",
            ondelete="CASCADE",
        ),
    )
    sample_item_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_item.sample_item_id", ondelete="CASCADE"),
        index=True,
    )
    # Not indexed on its own either. Nothing queries the ledger by a bare peak
    # id - verification identity, occurrence and import lookups filter other
    # tables or go through the run-scoped constraint - and an index over a
    # 20-char random string on every row was the third-largest structure on
    # the table.
    sample_peak_id: Mapped[str] = mapped_column(String(20))
    sample_peak_mz: Mapped[float] = mapped_column(Float)
    sample_peak_intensity: Mapped[float] = mapped_column(Float)
    sample_peak_tof: Mapped[Optional[float]] = mapped_column(Float)
    role: Mapped[str] = mapped_column(String(16), server_default=text("'unassigned'"))
    assigned_formula: Mapped[Optional[str]] = mapped_column(String(256))
    ion_formula: Mapped[Optional[str]] = mapped_column(String(4096))
    # Indexed only where set - see the partial indexes in __table_args__.
    ionization_mechanism_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey(
            "ionization_mechanism.ionization_mechanism_id",
            ondelete="SET NULL",
        ),
    )
    isotope_label: Mapped[Optional[str]] = mapped_column(String(64))
    # Full isotopologue formula of the matched isotope (e.g. "[15N]CH5BrNO+"),
    # from which the UI renders the compact substitution label ("[15N]").
    # NULL for untargeted isotopologues without a predicted formula and for
    # unassigned peaks. Mirrors target_isotope.target_isotope_formula.
    isotope_formula: Mapped[Optional[str]] = mapped_column(String(256))
    source: Mapped[Optional[str]] = mapped_column(String(16))
    # The fit score (mascope_tools score_pattern_v2): how well the observed data
    # fit this assignment's predicted pattern. [0, 1], 1.0 = perfect; NULL for an
    # unassigned peak. Named `fit_score` (not match/probability) deliberately -- it
    # is a measurement, not an identification confidence. See fit_score.md.
    fit_score: Mapped[Optional[float]] = mapped_column(Float)
    # Signed m/z error in ppm, (observed - predicted)/predicted * 1e6, in BOTH
    # stages (targeted match_mz_error and the untargeted finder's composition /
    # isotope m/z error share this convention). Consumers recover the predicted
    # m/z as observed_mz / (1 + mz_error_ppm/1e6) - keep it signed.
    mz_error_ppm: Mapped[Optional[float]] = mapped_column(Float)
    # Signed relative abundance error, observed/predicted - 1, in BOTH stages
    # (targeted match_abundance_error and the untargeted finder's intensity
    # error share this convention). Consumers recover the predicted relative
    # abundance as observed_rel / (1 + abundance_error) - keep it signed.
    abundance_error: Mapped[Optional[float]] = mapped_column(Float)
    tier: Mapped[str] = mapped_column(String(24), server_default=text("'unassigned'"))
    # The tier the ENGINE that produced this row concluded, when that is a
    # different judgement from `tier`. `tier` is always this server's banding of
    # the row's evidence against the run's declared thresholds - an import is
    # refused if it disagrees - which is what makes tiers comparable between
    # engines but leaves an engine that tiers some other way (peaky arbitrates
    # on window uniqueness, corroboration and mass degeneracy, any of which can
    # demote a peak below what its evidence earns) with nowhere to say so.
    # Exempt from the coherence check and read by NO roll-up: consensus and
    # TIER_RANK stay on `tier`, so a foreign notion of confidence can never
    # outrank a Mascope-derived one. NULL means the engine stated no tier here,
    # which is the in-app case (its tier IS `tier`) and the usual case for the
    # rows an external engine leaves untiered.
    engine_tier: Mapped[Optional[str]] = mapped_column(String(24))
    # The identification level the ENGINE that produced this row stated, on
    # the reference engine's scale (``schemas_vocabulary.SharedScaleLevel``:
    # Mascope's levels, 2c and 4c, and the buckets ``reagent`` and ``NA``),
    # beside ``engine_tier`` and under its rules: an import's own statement,
    # stored as supplied (checked only against the scale), read by no roll-up
    # and following its formula through a hand edit as ``engine_tier`` does.
    # ``level`` below stays the in-app engine's: NULL on an imported row, whose
    # level is this one. NULL where the engine stated none, which is every
    # in-app row. Sixteen characters: a bucket is a word (revision
    # 9b3e5f1a7c20).
    engine_level: Mapped[Optional[str]] = mapped_column(String(16))
    # The row's identification level on peaky's scale (``4a``, ``4c``, ...;
    # ``level_scale.LEVEL_ORDER``) or one of its buckets (``reagent``, ``NA``),
    # as the in-app engine stated it by peaky's rules (MAS-1634): a column
    # beside the tier so the ledger filters on it and the batch ledger counts
    # its members' levels without reading provenance, where the level's
    # evidence, lift, facts and competitors are
    # (``provenance.identification_level``). NULL on a row that commits no
    # formula, on an imported row, on a row of a sample with no calibrated
    # window, and on a row from before the level. Moves no tier and is read by
    # no roll-up. Sixteen characters: a bucket is a word (revision
    # 6a1d3e9b5c72).
    level: Mapped[Optional[str]] = mapped_column(String(16))
    # The three below are indexed only where set - see __table_args__.
    target_compound_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("target_compound.target_compound_id", ondelete="SET NULL"),
    )
    target_ion_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("target_ion.target_ion_id", ondelete="SET NULL"),
    )
    owner_peak_assignment_id: Mapped[Optional[str]] = mapped_column(
        String(32),
        ForeignKey("peak_assignment.peak_assignment_id", ondelete="SET NULL"),
    )
    # The owner reference as an imported row expressed it: the owning row's
    # sample_peak_id, which identifies it uniquely within a run. A client cannot
    # supply owner_peak_assignment_id - the server mints those - and an import
    # arrives over several requests, so the reference is staged here and
    # resolved into owner_peak_assignment_id when the import finalizes. NULL for
    # in-app runs, which build the owner link directly.
    owner_sample_peak_id: Mapped[Optional[str]] = mapped_column(String(20))
    # Packed on the way in, expanded on the way out - see CompactAlternatives.
    alternatives: Mapped[Optional[list]] = mapped_column(CompactAlternatives)
    provenance: Mapped[Optional[dict]] = mapped_column(JSON)

    # Relationships
    peak_assignment_run = relationship(
        "PeakAssignmentRun", back_populates="peak_assignment"
    )
    sample_item = relationship("SampleItem", back_populates="peak_assignment")

    __table_args__ = (
        UniqueConstraint(
            "peak_assignment_run_id",
            "sample_peak_id",
            name="uq_peak_assignment_run_id_sample_peak_id",
        ),
        CheckConstraint(
            "fit_score IS NULL OR fit_score BETWEEN 0 AND 1",
            name="fit_score_range",
        ),
        # The four nullable references, indexed only where they are set. They
        # exist for the foreign keys' SET NULL actions and the family/target
        # lookups, none of which ever asks for a NULL - while most of a
        # ledger's rows carry one (every unassigned peak, every peak that is
        # not an isotopologue), so indexing the NULLs too made each index two
        # to six times the size for entries no query can use. A strict
        # `col = $1` implies `col IS NOT NULL`, so the planner - and the
        # referential-action queries - still reach these.
        Index(
            "ix_peak_assignment_ionization_mechanism_id",
            "ionization_mechanism_id",
            postgresql_where=text("ionization_mechanism_id IS NOT NULL"),
        ),
        Index(
            "ix_peak_assignment_target_compound_id",
            "target_compound_id",
            postgresql_where=text("target_compound_id IS NOT NULL"),
        ),
        Index(
            "ix_peak_assignment_target_ion_id",
            "target_ion_id",
            postgresql_where=text("target_ion_id IS NOT NULL"),
        ),
        Index(
            "ix_peak_assignment_owner_peak_assignment_id",
            "owner_peak_assignment_id",
            postgresql_where=text("owner_peak_assignment_id IS NOT NULL"),
        ),
    )


class BatchPeak(Base):
    """A cross-sample "batch peak": a frozen m/z anchor that gives an assigned
    species one stable identity across a sample batch, so the batch overview can
    draw one trace per species (the peak-centric replacement for the target-ion
    identity of the legacy targeted overview).

    Identity is m/z, not formula: every observed peak in the batch -- assigned or
    not -- folds into exactly one batch peak, so unassigned m/z still get a
    batch-level trend. The anchor ``mz`` is FROZEN at creation and its membership
    tolerance (resolution-adaptive, stored as ``mz_tol_ppm``) never widens, so
    ``batch_peak_id`` stays a stable identity under incremental sample arrival.
    Formula and tier are an EVIDENCE-WEIGHTED CONSENSUS of the member peaks'
    per-sample ``PeakAssignment`` rows (never a fresh assignment of a synthetic
    consensus spectrum, which cannot be scored honestly).

    Batch peaks are partitioned per ionization mode and per instrument type (the
    m/z axis differs between modes, and the intensity unit between instrument
    types: heights on an Orbitrap, areas on a TOF). The instrument type is the one
    ``intensity_variable`` names, stamped when the anchor is minted. Design:
    ``docs/dev/peak_assignment_batch_primary.md`` (section 12 for the anchor model).

    consensus_tier values mirror ``PeakAssignment.tier``:
    'assigned' | 'candidate' | 'below_assignability' | 'unassigned'.
    """

    __tablename__ = "batch_peak"

    batch_peak_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    sample_batch_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_batch.sample_batch_id", ondelete="CASCADE"),
        index=True,
    )
    ionization_mode_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("ionization_mode.ionization_mode_id", ondelete="SET NULL"),
        index=True,
    )
    # Frozen anchor centre (m/z) and the resolution-adaptive half-window (ppm)
    # captured when the anchor was created. Membership never re-widens, so a
    # later sample's peak cannot silently redraw this bin.
    mz: Mapped[float] = mapped_column(Float)
    mz_tol_ppm: Mapped[float] = mapped_column(Float)
    intensity_variable: Mapped[Optional[str]] = mapped_column(String(32))
    # True for an anchor minted at a target ion's monoisotopic m/z rather than
    # at the m/z of the peak that minted it: a line the sample's run assigned
    # to that ion, folded where the batch seeds (``SampleBatch.seed_batch_peaks``).
    # Frozen like the m/z.
    seeded: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # Evidence-weighted consensus over DETECTED members (see batch_peaks engine).
    consensus_formula: Mapped[Optional[str]] = mapped_column(String(256))
    consensus_ion_formula: Mapped[Optional[str]] = mapped_column(String(4096))
    ionization_mechanism_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("ionization_mechanism.ionization_mechanism_id", ondelete="SET NULL"),
        index=True,
    )
    consensus_tier: Mapped[str] = mapped_column(
        String(24), server_default=text("'unassigned'")
    )
    # The role that accounts for the anchor: ``reagent`` or ``artifact`` where
    # more of its members were claimed for one than were assigned a formula
    # (see ``compute_consensus``), NULL otherwise. The tier stays
    # ``unassigned``, as the per-sample row's does: no compound was assigned,
    # and the role says what the peak is instead.
    consensus_role: Mapped[Optional[str]] = mapped_column(String(16))
    best_fit_score: Mapped[Optional[float]] = mapped_column(Float)
    # Fraction of DETECTED members whose assignment agrees with consensus_formula.
    support_fraction: Mapped[Optional[float]] = mapped_column(Float)
    # Prevalence: number of samples in which this batch peak is observed. Kept
    # SEPARATE from confidence -- an absent sample is a gap in the trace, never
    # evidence against the formula.
    n_present: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    # 1 when the top consensus candidates are within a tie tolerance, or the
    # member disagreement looks like a co-eluting blend.
    is_ambiguous: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    # Brightest member: the largest occurrence intensity, in the unit
    # ``intensity_variable`` names. A member aggregate materialized here for the
    # same reason ``n_present`` is -- the ledger reads batch peaks alone and
    # never joins the occurrence table.
    max_intensity: Mapped[Optional[float]] = mapped_column(Float)
    # The batch peak this one is an isotopologue of, derived from the
    # members' per-sample ``PeakAssignment`` family links (see
    # ``resolve_isotopologue_of``). NULL for an M0 anchor, for an unassigned one,
    # and whenever the members do not agree that this is an isotopologue. One hop
    # only: a chain is left for the reader to flatten.
    isotopologue_of: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("batch_peak.batch_peak_id", ondelete="SET NULL"),
        index=True,
    )
    # The anchor's registry of the assignment identities its members have
    # carried: ``[{formula, ion_formula, ionization_mechanism_id}, ...]`` in the
    # order they were first seen. A member names its own identity by index
    # (``BatchPeakOccurrence.candidate``), so the list is APPEND-ONLY - an entry
    # is never removed or reordered while a member may point at it. NULL on an
    # anchor written before the registry existed and never re-folded since.
    candidates: Mapped[Optional[list]] = mapped_column(JSON)
    alternatives: Mapped[Optional[list]] = mapped_column(JSON)
    provenance: Mapped[Optional[dict]] = mapped_column(JSON)
    # The importing engine's own verdict on the identity the consensus names:
    # its tier, in the tier vocabulary, and its words about it. Written by a
    # batch import alone (``batch_import.write_engine_verdicts``), cleared when
    # the consensus identity moves (``_apply_consensus``) and by a rebuild.
    # Read by no roll-up and no fold: ``consensus_tier`` stays the tier.
    # ``engine_level`` is its identification level on the reference engine's
    # scale (``schemas_vocabulary.SharedScaleLevel``, a bucket word included),
    # and ``engine_evidence`` and ``engine_lift`` the engine's two lines about
    # it, written and cleared with the two.
    engine_tier: Mapped[Optional[str]] = mapped_column(String(24))
    engine_claim: Mapped[Optional[str]] = mapped_column(String(1024))
    engine_level: Mapped[Optional[str]] = mapped_column(String(16))
    engine_evidence: Mapped[Optional[str]] = mapped_column(String(1024))
    engine_lift: Mapped[Optional[str]] = mapped_column(String(1024))
    # The ratio-stability grade of the anchor's pairs - its isotope lines and
    # the neutral's other channels - as the batch's continuity pass left it
    # (``continuity.py``): one of ``batch_peaks.CONTINUITY_GRADES``, NULL for
    # an anchor in no pair or a batch that is not time-ordered. The detail
    # holds the pairs, each with its ratio's spread and drift and the
    # co-variation reading of step 4.2 where one was read, and what the pass
    # graded (formula, mechanism, prevalence), against which a reader marks a
    # grade the ledger has moved past (``batch_peaks.continuity_stale``).
    # Written by the pass alone, which leaves ``batch_peak_utc_modified`` as it
    # was: that stamp is the fold's. Display-only: no tier reads either.
    continuity_grade: Mapped[Optional[str]] = mapped_column(String(16))
    continuity: Mapped[Optional[dict]] = mapped_column(JSON)
    batch_peak_utc_created: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )
    batch_peak_utc_modified: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True)
    )

    # Relationships
    sample_batch = relationship("SampleBatch", back_populates="batch_peak")
    batch_peak_occurrence = relationship(
        "BatchPeakOccurrence",
        back_populates="batch_peak",
        # Two foreign keys point here from the occurrence (membership and the
        # family link); this relationship is the membership.
        foreign_keys="[BatchPeakOccurrence.batch_peak_id]",
        cascade="all, delete, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        # Range-scan support for the fold-in hot path: scope to a batch + mode,
        # then binary-search the anchor m/z axis.
        Index(
            "ix_batch_peak_sample_batch_id_mz",
            "sample_batch_id",
            "ionization_mode_id",
            "mz",
        ),
        CheckConstraint(
            "best_fit_score IS NULL OR best_fit_score BETWEEN 0 AND 1",
            name="best_fit_score_range",
        ),
        # Read by counting and filtering, so a misspelt grade would be written
        # and then vanish from every count. Adding a grade means a migration.
        CheckConstraint(
            "continuity_grade IS NULL OR continuity_grade IN ("
            + ", ".join(f"'{grade}'" for grade in CONTINUITY_GRADES)
            + ")",
            name="continuity_grade_valid",
        ),
    )


class BatchPeakOccurrence(Base):
    """One observed sample peak folded into a batch peak -- the sparse per-sample
    matrix behind the batch overview (batch peak x sample -> intensity/tier).

    Membership is captured append-only at fold-in time. ``sample_peak_id`` equals
    ``PeakAssignment.sample_peak_id``, so a member's per-sample assignment joins
    for free (``peak_assignment_id`` records the specific row folded in). Keyed
    on (batch_peak_id, sample_item_id) - a member's identity, and the only key
    the row needs: a batch peak has at most one member per sample, one y-value
    per trace per sample, and nothing addresses an occurrence any other way.

    A member carries everything the consensus reads - formula, tier, fit,
    intensity, P(correct), its per-sample role, the anchor its owner folded into
    when it is an isotopologue, and an index into its anchor's candidate
    registry for the ion formula and mechanism - so the batch ledger stands
    without the ledger rows it was folded from. ``peak_assignment_id`` is a
    back-reference for a reader that wants the row, not something the batch
    level depends on: a run pruned or deleted afterwards leaves it NULL and
    changes no consensus. Design: ``docs/dev/peak_assignment_batch_primary.md``.
    """

    __tablename__ = "batch_peak_occurrence"

    # A composite key rather than a surrogate: a 32-char random id cost a
    # primary-key index the size of the unique constraint it duplicated plus
    # 33 bytes on every row, and nothing ever read it. Leading with the anchor,
    # the key also serves the series fan-out (batch_peak_id -> points), which
    # used to need an index of its own.
    batch_peak_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("batch_peak.batch_peak_id", ondelete="CASCADE"),
        primary_key=True,
    )
    sample_item_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_item.sample_item_id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    sample_peak_id: Mapped[str] = mapped_column(String(20))
    # The ledger row this member was folded from, when one exists: a member
    # folded at ingest without a run links to none, so the index is partial.
    peak_assignment_id: Mapped[Optional[str]] = mapped_column(
        String(32),
        ForeignKey("peak_assignment.peak_assignment_id", ondelete="SET NULL"),
    )
    # The member's own fields, in the smallest type that holds each: the row is
    # written once per detected peak per sample, so its bytes are the batch
    # ledger's cost. The peak's m/z is stored as its offset from the anchor's
    # frozen m/z in ppm (``batch_peaks.mz_from_delta`` recovers it), the
    # intensity (the chart y-value), fit and probability in single precision,
    # and the tier and role as codes (``batch_peaks.TIER_CODES`` - the tier's
    # rank - and ``ROLE_CODES``). The formula is not copied: ``candidate``
    # names it in the anchor's registry.
    mz_delta_ppm: Mapped[Optional[float]] = mapped_column(REAL)
    intensity: Mapped[Optional[float]] = mapped_column(REAL)
    tier: Mapped[Optional[int]] = mapped_column(SmallInteger)
    fit_score: Mapped[Optional[float]] = mapped_column(REAL)
    # Which entry of the anchor's ``candidates`` this member's assignment is;
    # NULL for an unassigned member.
    candidate: Mapped[Optional[int]] = mapped_column(SmallInteger)
    # The target compound this member's own sample matched its reading to,
    # where the fold brought it from the target library: two isomeric
    # compounds share a registry entry, which keeps the first one only. NULL
    # on a member no target matched, on one a batch stage rewrote
    # (``batch_peaks.mark_member``), and on one folded before the column.
    # Shown, never read by a tier. SET NULL with the compound, indexed only
    # where set: most members name none.
    target_compound_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("target_compound.target_compound_id", ondelete="SET NULL"),
    )
    # Whether ``target_compound_id`` is what the member's own sample matched,
    # None included: true on every member a fold writes, with or without a
    # target (MAS-1218). False on a member folded before the flag and on one
    # a batch stage, a pin or an import re-pointed, which takes it off with
    # the target; the readers answer those off the registry entry instead
    # (``fold_view.member_target_id``, ``listing.consensus_target_id``).
    target_read: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    # The member's per-sample role and, for an isotopologue, the anchor its
    # owning peak folded into in the same sample. NULL when the owner is unknown
    # or folded nowhere, in which case the member abstains from the family vote;
    # SET NULL when the owner anchor goes.
    role: Mapped[Optional[int]] = mapped_column(SmallInteger)
    owner_batch_peak_id: Mapped[Optional[str]] = mapped_column(
        String(16),
        ForeignKey("batch_peak.batch_peak_id", ondelete="SET NULL"),
    )
    # The member's calibrated probability, as its assignment's provenance
    # recorded it; NULL when uncalibrated.
    p_correct: Mapped[Optional[float]] = mapped_column(REAL)
    # The batch's mark on a member a batch stage rewrote: the stage, the
    # version it wrote at, and what the member read before (``before``, the
    # member's own fields, with an earlier stage's mark nested inside). NULL
    # on a member that reads its sample's own run or fold. It lives on the
    # member, so it outlives the batch peak's record of the decision: a later
    # stage tells the batch's claim from the sample's own by it, and a
    # withdrawn decision puts back what the member read
    # (``batch_stages.batch_mark``). A fold replaces the member, mark and all.
    batch_written: Mapped[Optional[dict]] = mapped_column(JSON)
    # The identification level the batch stated of this member's reading, on a
    # member no run's row stands behind (MAS-1353): its code, what stated it
    # (the fold or a pass, as a code) and its two lines, which an isotope line
    # leaves to its main peak. A rewrite of the member takes them off. Read
    # through ``member_levels`` alone, shown as the batch's; no tier, vote or
    # consensus reads them.
    level: Mapped[Optional[int]] = mapped_column(SmallInteger)
    level_by: Mapped[Optional[int]] = mapped_column(SmallInteger)
    level_evidence: Mapped[Optional[str]] = mapped_column(Text)
    level_lift: Mapped[Optional[str]] = mapped_column(Text)
    # The engine that read this member, as the run it was folded from names
    # itself (``PeakAssignmentRun.engine``): the in-app engine's name for an
    # in-app run and for a fold with no run, an importing engine's for a run
    # it published, and a batch import's for a member that import re-pointed
    # (MAS-1438). A batch stage that rewrites the member puts the in-app
    # engine's name here, and a withdrawn claim puts back the one before
    # (``batch_marks.mark_member``). It outlives the run, which retention may
    # delete. NULL only on a member written before the column and neither
    # backfilled nor rewritten since. Served as a
    # count per engine on the batch peak's ledger row (``member_engines``);
    # no tier, vote or consensus reads it.
    engine: Mapped[Optional[str]] = mapped_column(String(64))
    # Why the ledger row the member was folded from reads no formula
    # (MAS-1651): the reason's code (``unexplained.REASON_CODES``). NULL where
    # that row read a formula or a role, or records no reason. It is the
    # folded row's: a batch stage that gives the member a reading later (the
    # batch search, propagation, the water ladder, a line claim) leaves it as
    # the fold wrote it, so a reader checks the member's own reading first.
    # The consensus of an anchor that reads nothing states its batch reason
    # from these (``unexplained.batch_record``).
    unexplained: Mapped[Optional[int]] = mapped_column(SmallInteger)

    # Relationships. Two foreign keys point at batch_peak (membership and the
    # family link), so the membership relationship names its own.
    batch_peak = relationship(
        "BatchPeak",
        back_populates="batch_peak_occurrence",
        foreign_keys="[BatchPeakOccurrence.batch_peak_id]",
    )
    sample_item = relationship("SampleItem", back_populates="batch_peak_occurrence")

    __table_args__ = (
        # Partial, as the ledger's nullable references are: most members are
        # not isotopologues, and the SET NULL action is served by `= $1`, which
        # implies IS NOT NULL.
        Index(
            "ix_batch_peak_occurrence_owner_batch_peak_id",
            "owner_batch_peak_id",
            postgresql_where=text("owner_batch_peak_id IS NOT NULL"),
        ),
        Index(
            "ix_batch_peak_occurrence_peak_assignment_id",
            "peak_assignment_id",
            postgresql_where=text("peak_assignment_id IS NOT NULL"),
        ),
        Index(
            "ix_batch_peak_occurrence_target_compound_id",
            "target_compound_id",
            postgresql_where=text("target_compound_id IS NOT NULL"),
        ),
    )


class AttributeTemplate(Base):
    """Attribute template for additional sample metadata."""

    __tablename__ = "attribute_template"

    attribute_template_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    type: Mapped[Optional[str]] = mapped_column(String(64))
    template: Mapped[Optional[dict]] = mapped_column(JSON)


#: The types a metadata registry field may have. ``enum`` takes one of its
#: allowed values, ``tags`` any number of them.
METADATA_FIELD_TYPES = ("text", "number", "datetime", "enum", "tags")


class MetadataField(Base):
    """A typed field of the acquisition metadata registry.

    One registry per deployment of Mascope, not per workspace: a filter across
    instruments needs "site" to be one field (``docs/dev/
    sample_filters_and_metadata.md``, section 4.4). ``key`` is the stable name
    values are stored under, and never changes once made; ``label`` is what a
    person reads. ``allowed_values`` is the list an ``enum`` field picks from
    and a ``tags`` field draws on; an empty list on a ``tags`` field leaves its
    values open, as the shipped ``environment`` field has them until the
    environment registry fills it.

    ``system`` marks a field Mascope ships: its key, type and allowed values
    are Mascope's, and it is neither deleted nor retired. A field in use is
    retired (``retired_utc``) rather than deleted, so the values written under
    it keep their meaning; a retired field is left out of the forms that offer
    fields.
    """

    __tablename__ = "metadata_field"

    metadata_field_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(16))
    unit: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    allowed_values: Mapped[Optional[list]] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    system: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    created_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )
    modified_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )
    retired_utc: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "type IN (" + ", ".join(f"'{t}'" for t in METADATA_FIELD_TYPES) + ")",
            name="type_known",
        ),
        CheckConstraint(
            "allowed_values IS NULL OR type IN ('enum', 'tags')",
            name="allowed_values_for_a_choice",
        ),
    )


class AttributeTemplateField(Base):
    """A registry field an attribute template shows, in the order it shows them.

    An attribute template is a named selection of registry fields to show in a
    form, beside the free-form labels (``AttributeTemplate.template``) that
    stay batch annotations. The field's foreign key restricts deletion: a field
    a template selects is in use, and is retired instead.
    """

    __tablename__ = "attribute_template_field"

    attribute_template_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey(
            "attribute_template.attribute_template_id",
            ondelete="CASCADE",
            # The convention's name passes Postgres' 63 characters.
            name="fk_attribute_template_field_attribute_template",
        ),
        primary_key=True,
    )
    metadata_field_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("metadata_field.metadata_field_id", ondelete="RESTRICT"),
        primary_key=True,
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer)


class Environment(Base):
    """What a sample was drawn from, as a value of the ``environment`` field.

    One row of the environment registry (``docs/dev/
    sample_filters_and_metadata.md``, section 4.6): people tag samples with
    environments, list curators declare regimes in the list headers, and this
    row joins the two. ``key`` is the value a sample is tagged with, the
    shipped ``environment`` field's allowed values are the registry's keys,
    and it never changes once made. ``chemistry_context`` names the shipped
    chemistry context a sample of the environment is read under, or none.
    ``regimes`` are the regimes it reads the lists of, from the vocabulary
    the lists declare theirs in (``mascope_reference.peaklist.REGIMES``).

    ``system`` marks an environment Mascope ships (the starting set, seeded at
    every start): it may be edited and retired, not deleted. A retired one
    (``retired_utc``) keeps its key among the field's allowed values, so the
    values written under it keep their meaning, and is left out of the forms
    that offer environments.
    """

    __tablename__ = "environment"

    environment_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(128))
    chemistry_context: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    regimes: Mapped[list] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb"), nullable=False
    )
    system: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    created_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )
    modified_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )
    retired_utc: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )


class AcquisitionMetadata(Base):
    """The acquisition metadata written on one raw file, or on one part of it.

    What was physically measured - site, environment, inlet, campaign - keyed
    to the file and not to a sample row (decision 8 of ``docs/dev/
    sample_filters_and_metadata.md``, section 4.4): it survives re-processing,
    which recreates the file's acquisition samples; a file acquired in two
    polarities is one measurement; and writing it leaves the locked
    acquisition samples alone. Every sample of the file, in every batch,
    reads it through, live (decision 9).

    ``part_key`` names one part of the file, once recipes cut time windows
    (the ingest design's phase 6); the empty key is the whole file, and is
    the only one anything writes until then. ``values`` maps a registry
    field's key to its value. A JSON null is a value: it clears what a less
    specific source gives the field, where a key left out inherits it
    (``api.new.metadata.acquisition_service.effective_values``).
    """

    __tablename__ = "acquisition_metadata"

    acquisition_metadata_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    sample_file_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_file.sample_file_id", ondelete="CASCADE"),
    )
    part_key: Mapped[str] = mapped_column(
        String(128), default="", server_default=text("''"), nullable=False
    )
    values: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"), nullable=False
    )
    created_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )
    modified_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )
    # Who wrote the row last. SET NULL keeps the values when the account goes.
    modified_by_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("sample_file_id", "part_key"),
        Index(
            "ix_acquisition_metadata_values",
            "values",
            postgresql_using="gin",
        ),
    )


class InstrumentFunction(Base):
    """Instrument function parameters."""

    __tablename__ = "instrument_function"

    instrument_function_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    instrument: Mapped[str] = mapped_column(String(64))
    instrument_id: Mapped[Optional[str]] = _instrument_link()
    method_file: Mapped[str] = mapped_column(String(512))
    datetime_utc: Mapped[dt] = mapped_column(TIMESTAMP(timezone=True))
    peakshape: Mapped[Optional[dict]] = mapped_column(JSON)
    resolution_function: Mapped[Optional[dict]] = mapped_column(JSON)
    # The file this row's peak width and shape were taken from, when they
    # were not fitted on its own file's spectrum: a TOF file whose own fit
    # failed or came out too far from its neighbour's
    # (``api.new.instrument_configs.borrow``). The row is a copy, so deleting
    # the lender's row leaves it whole. NULL for a row fitted on its own
    # file, the only kind that is ever lent on. none_as_null: a body that
    # names it None stores SQL NULL, which "IS NULL" finds.
    borrowed_from: Mapped[Optional[dict]] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )

    # Relationships
    sample_file = relationship("SampleFile", back_populates="instrument_function")


# ---------------------------------------------------------------------------
# Reference chemistry databases (public-database integration)
# ---------------------------------------------------------------------------


class ReferenceSource(Base):
    """One ingested public-database source at one version.

    Records provenance for the mirrored reference compounds: which source, which
    release, under what license, and how many records. A source can have several
    rows over time (versioned loads for reproducibility); ``is_active`` marks the
    one that queries read, and re-ingesting a source flips the previous load
    inactive.

    It also records how the source's compounds may be matched, written when the
    source is loaded (``mascope_reference.scope``): a database mirror at the
    atmospheric window, a list someone authored unbounded.

    ``kind`` says what the load holds: compounds (``reference_compound``),
    compounds only the name universe reads (``reference_compound`` too, never
    matched, listed or targeted), or the MS/MS spectra of a spectral library
    (``reference_spectrum``), whose window columns mean nothing. One name holds
    loads of one kind.
    """

    __tablename__ = "reference_source"

    reference_source_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True
    )
    name: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[str] = mapped_column(String(128))
    license: Mapped[str] = mapped_column(String(64))
    record_count: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    ingested_at: Mapped[dt] = mapped_column(TIMESTAMP(timezone=True))
    # The formulas the source may contribute: an object of elements, max_carbon
    # and max_mass, where a null field is unbounded on that axis. A row that
    # names none is bounded at the atmospheric window a database mirror loads
    # at; only a load that says so writes an unbounded one.
    known_window: Mapped[dict] = mapped_column(
        JSON,
        server_default=text(
            """'{"elements": ["C", "H", "N", "O", "S"], "max_carbon": 40, "max_mass": 700.0}'"""
        ),
    )
    # Whether the source's odd-electron formulas may be matched.
    allow_radicals: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # The polarity the compounds are detected in: positive or negative, NULL for
    # both.
    polarity: Mapped[Optional[str]] = mapped_column(String(8))
    # What the load holds: "compound", "universe" or "spectrum"
    # (mascope_reference.schema).
    kind: Mapped[str] = mapped_column(
        String(16), default="compound", server_default=text("'compound'")
    )
    # The publications the source comes from, written at load: a list of
    # objects with a citation and its doi or isbn, empty for a load that cites
    # none. NULL for a row loaded before rows recorded them - none_as_null, so
    # a row given None reads as that rather than as the JSON value null.
    citations: Mapped[Optional[list]] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
    # Which samples read the source, as a list's header says, written at load
    # (mascope_reference.selection): the regimes its applies_to_contexts names,
    # and whether it is always active. NULL where the header says neither - a
    # list that declares no regimes, every database mirror - and on a row
    # loaded before rows recorded them; none_as_null, as for citations.
    applies_to_contexts: Mapped[Optional[list]] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
    always_active: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)

    # Relationships
    reference_compound = relationship(
        "ReferenceCompound",
        back_populates="reference_source",
        cascade="all, delete",
        passive_deletes=True,
    )
    reference_spectrum = relationship(
        "ReferenceSpectrum",
        back_populates="reference_source",
        cascade="all, delete",
        passive_deletes=True,
    )


class ReferenceCompound(Base):
    """One compound as it appears in one source version.

    Landing table for annotation lookups: ``formula`` (canonical Hill order) and
    ``monoisotopic_mass`` are computed on ingest and indexed so annotation is an
    indexed lookup rather than a scan. ``inchikey`` is the cross-source dedup key.
    One row per (compound, source) preserves provenance and the per-record
    ``license`` (load-bearing for mixed-license sources and commercial use).
    """

    __tablename__ = "reference_compound"

    reference_compound_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True
    )
    reference_source_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("reference_source.reference_source_id", ondelete="CASCADE"),
        index=True,
    )
    formula: Mapped[str] = mapped_column(String(512), index=True)
    monoisotopic_mass: Mapped[Optional[float]] = mapped_column(Float, index=True)
    # Intrinsic charge of the stored species; NULL/0 means neutral. Recorded so
    # permanently charged species (choline, quaternary ammoniums) can be
    # represented, but deliberately NOT matched: Stage A pairs neutral formulas
    # with ionization mechanisms, so charged rows are excluded from
    # iter_known_compositions until intrinsic-charge analytes are supported
    # (issue #1726). Nothing writes it yet - ingest still rejects
    # charge-suffixed formulas.
    charge: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    inchikey: Mapped[Optional[str]] = mapped_column(String(27), index=True)
    name: Mapped[Optional[str]] = mapped_column(Text)
    smiles: Mapped[Optional[str]] = mapped_column(Text)
    inchi: Mapped[Optional[str]] = mapped_column(Text)
    source_native_id: Mapped[str] = mapped_column(String(128))
    xrefs: Mapped[Optional[dict]] = mapped_column(JSON)
    license: Mapped[str] = mapped_column(String(64))

    # Relationships
    reference_source = relationship(
        "ReferenceSource", back_populates="reference_compound"
    )


class ReferenceSpectrum(Base):
    """One MS/MS spectrum of a spectral library (MassBank, MoNA, GNPS) as one
    source version holds it.

    What a spectral-similarity scorer reads a sample's MS2 spectrum against
    (``mascope_reference.spectral_query``): looked up by the compound's
    ``inchikey`` or by ``precursor_mz``, both indexed, and filtered on the
    per-record ``license``, since libraries mix licences, non-commercial ones
    among them. ``formula`` is the compound's canonical neutral formula, NULL
    where the library gives none Mascope can read. The energy is a number with
    its kind (``nce`` or ``ev``) where the library names one value and its unit,
    and ``collision_energy_text`` keeps it as written either way. ``peaks`` is
    the centroid list, ``[[mz, intensity], ...]`` in ascending m/z.
    """

    __tablename__ = "reference_spectrum"

    reference_spectrum_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True
    )
    reference_source_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("reference_source.reference_source_id", ondelete="CASCADE"),
        index=True,
    )
    source_native_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[Optional[str]] = mapped_column(Text)
    formula: Mapped[Optional[str]] = mapped_column(String(512), index=True)
    inchikey: Mapped[Optional[str]] = mapped_column(String(27), index=True)
    smiles: Mapped[Optional[str]] = mapped_column(Text)
    inchi: Mapped[Optional[str]] = mapped_column(Text)
    precursor_mz: Mapped[float] = mapped_column(Float, index=True)
    adduct: Mapped[Optional[str]] = mapped_column(String(64))
    polarity: Mapped[Optional[str]] = mapped_column(String(8))
    collision_energy: Mapped[Optional[float]] = mapped_column(Float)
    collision_energy_kind: Mapped[Optional[str]] = mapped_column(String(8))
    collision_energy_text: Mapped[Optional[str]] = mapped_column(String(128))
    peaks: Mapped[list] = mapped_column(JSON)
    license: Mapped[str] = mapped_column(String(64))

    # Relationships
    reference_source = relationship(
        "ReferenceSource", back_populates="reference_spectrum"
    )


class AssignmentCalibration(Base):
    """Stored score -> P(correct) calibration per instrument (the D6 calibration store).

    Moves the assignment-confidence calibration out of the in-code registry so a curve can be
    (re)fit per deployment -- e.g. a user runs known standards + near-mass decoys on their
    instrument -- without a code change. Holds the Platt parameters ``a``/``b`` plus the
    per-adduct corroboration log likelihood ratios (keyed by adduct notation, e.g.
    ``{"[M+Br]-": 1.63}``) and the provenance mirrored from :class:`mascope_tools.composition.calibration.Calibration`.

    Keyed by ``(instrument, score_version)`` because a curve is only valid for the fit-score
    version it was fit against; ``is_active`` marks the row the loader reads (refitting flips the
    previous one inactive). When the table has no active row the loader falls back to the in-code
    provisional curve, so this is additive and safe to ship empty. ``instrument`` is the
    instrument class ("orbi", "tof"), not an instrument's name, so it links no ``instrument`` row.
    """

    __tablename__ = "assignment_calibration"

    assignment_calibration_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True
    )
    instrument: Mapped[str] = mapped_column(String(32), index=True)
    score_version: Mapped[int] = mapped_column(Integer, index=True)
    a: Mapped[float] = mapped_column(Float)
    b: Mapped[float] = mapped_column(Float)
    n_pos: Mapped[int] = mapped_column(Integer, default=0)
    n_neg: Mapped[int] = mapped_column(Integer, default=0)
    ece: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    source: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    provisional: Mapped[bool] = mapped_column(Boolean, default=True)
    corroboration_weights: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    #: The ionization setups the curve's labels were scored under, each
    #: ``{"ionization_mode_id": ..., "version": ...}``: the reagent chemistry
    #: the key above cannot say. Recorded, not keyed on - a run under another
    #: setup still reads this curve, with a warning
    #: (``calibration_store.load_calibration``). NULL where none is known.
    ionization_setups: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    #: The ``{evidence level: weight}`` map the curve's labels were weighed by
    #: in the fit (``mascope_tools...calibration.EVIDENCE_LEVEL_WEIGHTS``).
    #: NULL for a curve fit on unweighted labels, every curve stored before
    #: the weights existed among them.
    label_weights: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    #: The reagent profile every label of the curve was scored under (the
    #: profile name a run resolves, ``config.resolved_profile.profile``).
    #: Recorded, not keyed on, like ``ionization_setups``: a run under another
    #: profile still reads this curve, with a warning. NULL where the labels
    #: span several profiles, or the curve predates the record.
    reagent_profile: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    fit_utc: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    created_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )

    __table_args__ = (
        Index(
            "ix_assignment_calibration_active",
            "instrument",
            "score_version",
            "is_active",
        ),
    )


class BatchPeakRun(Base):
    """One batch-level operation that rewrote a batch's ledger - a rebuild, an
    untargeted search with its parameters, an import - or, implicitly, the folds
    that built it. The batch counterpart of :class:`PeakAssignmentRun`.

    Exactly one run per batch is ``is_current``: the one whose state the live
    anchors and members hold. When a new run starts, the current run's state is
    captured into :class:`BatchPeakRunAnchor` and the new run becomes current on
    completion; a failed run never does. Older runs beyond the batch's keep are
    pruned with their snapshots when a run completes (``batch_runs.py``).
    """

    __tablename__ = "batch_peak_run"

    batch_peak_run_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    sample_batch_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_batch.sample_batch_id", ondelete="CASCADE"),
        index=True,
    )
    action: Mapped[str] = mapped_column(String(32))
    engine: Mapped[str] = mapped_column(String(64), server_default=text("'mascope'"))
    engine_version: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'running'"))
    is_current: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    config: Mapped[Optional[dict]] = mapped_column(JSON)
    summary: Mapped[Optional[dict]] = mapped_column(JSON)
    error: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("user.id", ondelete="SET NULL"), nullable=True, index=True
    )
    batch_peak_run_utc_created: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )
    batch_peak_run_utc_completed: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    #: When this run's ledger state was captured - set as the next run started.
    snapshot_utc: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    #: When the live ledger was last written while this run was current - a
    #: fold, a curation, a search's or an import's rows (``touch_ledger``).
    #: The stamp a client compares to see a ledger edit that makes no run.
    ledger_utc_modified: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    #: When a person asked the running pass to stop (the cancel route): the
    #: flag the pass reads between its stages, and between the search's
    #: samples. On the run, in the database, because the request can reach
    #: another backend process than the one running the pass.
    cancel_requested_utc: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "action IN ('fold', 'rebuild', 'search_untargeted', 'import', "
            "'detect_series', 'read_co_variation', 'stamp_isotopologues', "
            "'strip_isotopologues', 'read_batch_checks', 'decide_known_species', "
            "'measure_water_ladders', 'assign')",
            name="action_valid",
        ),
        CheckConstraint(
            "status IN ('running', 'completed', 'failed', 'cancelled')",
            name="status_valid",
        ),
        Index("ix_batch_peak_run_batch_current", "sample_batch_id", "is_current"),
    )


class BatchPeakStage(Base):
    """Where one batch stage stands on one batch: how many times it has
    decided, and whether the ledger has moved under its decisions since.

    The batch stages (``batch_stages.py``) run in one fixed order, each reading
    what the stages before it wrote. A row is written the first time a stage
    runs on a batch; a stage with no row has never run there.

    - ``version`` counts the stage's runs on the batch. Every record a run
      writes carries the version it was written at (``version`` in the
      record), so a reader can tell a decision from an older one.
    - ``state`` is ``current`` while nothing the stage reads has moved since
      its last run finished, ``running`` while a run of it is under way, and
      ``stale`` once something has moved: a fold (a sample's new run, an
      ingest, a rebuild), a stage before it that ran again, its own run
      stopping partway, or a consensus recompute that left one of its records
      behind its batch peak's reading. ``stale_reason`` says which, and
      ``utc_stale`` when.
    """

    __tablename__ = "batch_peak_stage"

    sample_batch_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_batch.sample_batch_id", ondelete="CASCADE"),
        primary_key=True,
    )
    stage: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    state: Mapped[str] = mapped_column(String(16), server_default=text("'current'"))
    stale_reason: Mapped[Optional[str]] = mapped_column(String(32))
    #: When the stage's latest run started, and when its latest run that
    #: finished did; a run that stopped partway sets only the first.
    utc_started: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    utc_ran: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    utc_stale: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    #: The batch run the stage's latest run recorded itself as, if any. No
    #: foreign key: runs are pruned, and the stage's standing outlives them.
    batch_peak_run_id: Mapped[Optional[str]] = mapped_column(String(16))
    #: The samples the stage's latest finished run could not read, each as
    #: ``{"sample_item_id", "peaks_read"}``: whether its peak list read as the
    #: run ended. A stage that skipped samples is current all the same; one of
    #: them whose peak list did not read then and reads now makes it stale
    #: (``batch_skipped``). Null where the run read every sample.
    skipped_samples: Mapped[Optional[list]] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint("state IN ('current', 'running', 'stale')", name="state_valid"),
    )


class BatchPeakRunAnchor(Base):
    """One anchor of a batch run's snapshot: its consensus as the run left it,
    the registry it resolved its members with, and the members themselves as
    parallel arrays (``batch_runs.MEMBER_FIELDS``) - columnar, because a
    snapshot is written once and read whole, and the arrays cost a small
    fraction of a row per member. ``batch_peak_id`` carries no foreign key: the
    anchor may be deleted by a later re-fold, and the snapshot is exactly what
    should outlive that.
    """

    __tablename__ = "batch_peak_run_anchor"

    batch_peak_run_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("batch_peak_run.batch_peak_run_id", ondelete="CASCADE"),
        primary_key=True,
    )
    batch_peak_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    mz: Mapped[float] = mapped_column(Float)
    ionization_mode_id: Mapped[Optional[str]] = mapped_column(String(16))
    consensus_formula: Mapped[Optional[str]] = mapped_column(String(256))
    consensus_ion_formula: Mapped[Optional[str]] = mapped_column(String(4096))
    ionization_mechanism_id: Mapped[Optional[str]] = mapped_column(String(16))
    consensus_tier: Mapped[str] = mapped_column(String(24))
    consensus_role: Mapped[Optional[str]] = mapped_column(String(16))
    best_fit_score: Mapped[Optional[float]] = mapped_column(Float)
    support_fraction: Mapped[Optional[float]] = mapped_column(Float)
    n_present: Mapped[int] = mapped_column(Integer)
    is_ambiguous: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    intensity_variable: Mapped[Optional[str]] = mapped_column(String(32))
    max_intensity: Mapped[Optional[float]] = mapped_column(Float)
    isotopologue_of: Mapped[Optional[str]] = mapped_column(String(16))
    curated: Mapped[int] = mapped_column(Integer, server_default=text("'0'"))
    engine_tier: Mapped[Optional[str]] = mapped_column(String(24))
    engine_claim: Mapped[Optional[str]] = mapped_column(String(1024))
    engine_level: Mapped[Optional[str]] = mapped_column(String(16))
    engine_evidence: Mapped[Optional[str]] = mapped_column(String(1024))
    engine_lift: Mapped[Optional[str]] = mapped_column(String(1024))
    # The homologous series the anchor was in as the run left it
    # (``batch_peaks.series_record_of``), NULL for none.
    series: Mapped[Optional[dict]] = mapped_column(JSON)
    # The batch's co-variation reading of the anchor's channels as the run
    # left it (``batch_peaks.standing_co_variation_record``), NULL for none.
    co_variation: Mapped[Optional[dict]] = mapped_column(JSON)
    # The anchor's ratio-stability grade and its detail as the run left them
    # (``BatchPeak.continuity_grade``, ``BatchPeak.continuity``), NULL for none.
    continuity_grade: Mapped[Optional[str]] = mapped_column(String(16))
    continuity: Mapped[Optional[dict]] = mapped_column(JSON)
    # The batch's isotopologue stamping as the run left it: on a parent the
    # diagnostic isotopologues predicted for its reading
    # (``batch_peaks.standing_diagnostic_isotopologues_record``), on a stamped
    # line the parent it is an isotopologue of, its per-sample stamps left out
    # (``batch_peaks.stamped_isotopologue_of_summary``); NULL for none.
    diagnostic_isotopologues: Mapped[Optional[dict]] = mapped_column(JSON)
    stamped_isotopologue_of: Mapped[Optional[dict]] = mapped_column(JSON)
    # The batch's merged-isotopologue reading as the run left it: on a stripped
    # row the parent whose line it is, what it read before, its per-member
    # states left out (``batch_peaks.merged_isotopologue_of_summary``); on a
    # parent the lines it took from the ledger's rows
    # (``batch_peaks.standing_merged_isotopologues_record``); NULL for none.
    merged_isotopologue_of: Mapped[Optional[dict]] = mapped_column(JSON)
    merged_isotopologues: Mapped[Optional[dict]] = mapped_column(JSON)
    # The batch's isotope checks as the run left them: the facts the batch
    # states of the anchor's reading, those whose sources still stood
    # (``batch_peaks.standing_batch_checks_record``); NULL for none.
    batch_checks: Mapped[Optional[dict]] = mapped_column(JSON)
    # The batch's known-species decision as the run left it: the species, the
    # verdict and its evidence, what the claim wrote and kept, its per-member
    # states left out (``batch_peaks.known_species_summary``); NULL for none.
    known_species: Mapped[Optional[dict]] = mapped_column(JSON)
    # The probable blend the anchor's consensus read as the run left it
    # (``batch_blend.blend_record_of``); NULL for none.
    blend: Mapped[Optional[dict]] = mapped_column(JSON)
    # The batch search's admission of the anchor on its peak's persistence as
    # the run left it (``batch_peaks.persistence_record_of``), and what the
    # batch's own rules said of its reading (``batch_peaks.tier_reasons_of``);
    # NULL for none.
    persistence: Mapped[Optional[dict]] = mapped_column(JSON)
    tier_reasons: Mapped[Optional[list]] = mapped_column(JSON)
    # Whether the anchor was minted at a target ion's m/z
    # (``BatchPeak.seeded``).
    seeded: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # The flat-series reading of the anchor's trace as the run left it
    # (``batch_peaks.standing_flat_series_record``), an origin flag; NULL for
    # none.
    flat_series: Mapped[Optional[dict]] = mapped_column(JSON)
    # The rung of a reagent ion's water ladder the anchor sits at, as the
    # run left it: the rung, its reading per acquisition segment, what the
    # claim wrote and kept, its per-member states left out
    # (``batch_peaks.water_ladder_summary``); NULL for none.
    water_ladder: Mapped[Optional[dict]] = mapped_column(JSON)
    candidates: Mapped[Optional[list]] = mapped_column(JSON)
    # The formulas the vote ranked after the consensus as the run left them,
    # at most three, each ``{formula, evidence_share, n}``
    # (``BatchPeak.alternatives``); NULL where the anchor stored none, and on
    # a snapshot taken before they were kept.
    alternatives: Mapped[Optional[list]] = mapped_column(JSON)
    members: Mapped[Optional[dict]] = mapped_column(JSON)


def _claim_checks() -> tuple:
    """The CHECKs an identification claim keeps, on both verification tables.

    A claim is a confirmed verdict that names a structure
    (``docs/dev/identification_claims.md`` sections 5.1 and 5.2): a level 1 to
    3 is a statement about a structure, so it names one - all but a class
    claim (3b), which names a class in ``claimed_name`` and no InChIKey; the
    letter beside the level is one the scale has for its number; only a
    confirmation names a structure; and the name is an InChIKey's shape, as a
    target compound's is. The rule that a reference-standard, MS/MS or
    orthogonal confirmation states a level is the request layer's alone:
    verdicts recorded before the claim columns existed carry those evidence
    levels with none.
    """
    return (
        CheckConstraint("level IS NULL OR level BETWEEN 1 AND 5", name="level_valid"),
        CheckConstraint(
            "level_letter IS NULL "
            "OR (level IN (2, 3, 4) AND level_letter IN ('a', 'b', 'c')) "
            "OR (level = 3 AND level_letter = 'd') "
            "OR (level = 5 AND level_letter IN ('a', 'b'))",
            name="level_letter_valid",
        ),
        CheckConstraint(
            "level IS NULL OR level > 3 OR claimed_inchikey IS NOT NULL "
            "OR (level = 3 AND level_letter = 'b')",
            name="structure_level_names_structure",
        ),
        CheckConstraint(
            "claimed_inchikey IS NULL OR verdict = 'confirmed'",
            name="claim_is_confirmed",
        ),
        CheckConstraint(
            "claimed_inchikey IS NULL OR claimed_inchikey ~ '^[A-Z]{14}-[A-Z]{10}-[A-Z]$'",
            name="claimed_inchikey_shape",
        ),
    )


def _window_checks() -> tuple:
    """The CHECKs a batch-peak claim's time window keeps: both ends or none, the
    first not after the last, and only on a level-1 claim, the one level a
    window scopes (``docs/dev/identification_claims.md`` section 5.4)."""
    return (
        CheckConstraint(
            "(window_start_utc IS NULL) = (window_end_utc IS NULL)",
            name="window_complete",
        ),
        CheckConstraint(
            "window_start_utc IS NULL OR window_start_utc <= window_end_utc",
            name="window_ordered",
        ),
        CheckConstraint(
            "window_start_utc IS NULL OR level = 1", name="window_scopes_level_one"
        ),
    )


class BatchPeakVerification(Base):
    """A user's verdict on a batch peak's species claim - one per anchor, batch-wide.

    The anchor-scoped counterpart of :class:`AssignmentVerification`
    (``docs/dev/peak_assignment_batch_primary.md`` section 6.3): judging the consensus formula of
    one batch peak covers every sample in the batch whose peak folded into that anchor and
    that carries no verdict of its own. Append-only with the current row marked, exactly as
    the per-sample table: one live row per ``(batch_peak_id, assigned_formula,
    ionization_mechanism_id)`` (``superseded_utc IS NULL``, NULLS NOT DISTINCT), stamped in
    the same transaction that records its successor; a retract is a stamp with no successor.

    Keyed to the anchor id **without a foreign key**: a re-fold that leaves an anchor
    memberless deletes it, and anchor ids are minted once and never reused, so a dangling id
    can never re-attach to a different species and the verdict outlives the machine lifecycle
    of the anchor it judged. The claim is pinned: if the consensus later flips from F to G
    the verdict stays live about F and reads as stale, because a machine recompute never
    supersedes a human label. ``context`` snapshots the consensus the human saw.

    **Structurally outside the calibration label pool.** The pool selects from
    ``assignment_verification`` alone. An anchor has no honest score to pair with a label
    (``best_fit_score`` and the consensus probability are maxima over the members backing the
    claim), and fanning one verdict out over ``n_present`` samples would flood the pool with
    correlated labels - so this is a separate table on purpose, and a refactor that unified
    the two would reopen exactly that.
    """

    __tablename__ = "batch_peak_verification"

    batch_peak_verification_id: Mapped[str] = mapped_column(
        String(32), primary_key=True
    )
    sample_batch_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_batch.sample_batch_id", ondelete="CASCADE"),
        index=True,
    )
    # No ForeignKey, deliberately - see the docstring.
    batch_peak_id: Mapped[str] = mapped_column(String(16), index=True)
    assigned_formula: Mapped[str] = mapped_column(String(256))
    ionization_mechanism_id: Mapped[Optional[str]] = mapped_column(String(16))
    verdict: Mapped[str] = mapped_column(String(16))
    evidence_level: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text)
    context: Mapped[Optional[dict]] = mapped_column(JSON)
    # The identification claim (``docs/dev/identification_claims.md`` section
    # 5): the structure a confirmation names (a class's name alone at 3b), and
    # the level it states, its number and the scale's letter beside it, fixed
    # when it is made with the mapping's version in ``context``. Null on a
    # verdict that names no structure; ``level`` null where the verdict states
    # no level of its own and a reader takes the engine's; ``level_letter``
    # null at level 1 and on a claim made under version 1 of the mapping.
    claimed_inchikey: Mapped[Optional[str]] = mapped_column(String(27), index=True)
    claimed_name: Mapped[Optional[str]] = mapped_column(Text)
    level: Mapped[Optional[int]] = mapped_column(SmallInteger)
    level_letter: Mapped[Optional[str]] = mapped_column(String(1))
    # A level-1 claim's scope (step 5.8f): the first and last acquisition time
    # its standard covers. A member acquired outside it names no structure and
    # reads the engine's level; the verdict still reaches it. Null on every
    # other claim.
    window_start_utc: Mapped[Optional[dt]] = mapped_column(TIMESTAMP(timezone=True))
    window_end_utc: Mapped[Optional[dt]] = mapped_column(TIMESTAMP(timezone=True))
    verified_by: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("user.id", ondelete="SET NULL"), nullable=True, index=True
    )
    verified_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )
    superseded_utc: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "verdict IN ('confirmed', 'rejected', 'unsure')", name="verdict_valid"
        ),
        CheckConstraint(
            "evidence_level IS NULL OR evidence_level IN "
            "('reference_standard', 'msms', 'orthogonal', 'pattern', 'visual')",
            name="evidence_level_valid",
        ),
        *_claim_checks(),
        *_window_checks(),
        # One live verdict per claim at an anchor; NULLS NOT DISTINCT so a null
        # mechanism is one claim, not infinitely many - as on the per-sample table.
        Index(
            "uq_batch_peak_verification_current",
            "batch_peak_id",
            "assigned_formula",
            "ionization_mechanism_id",
            unique=True,
            postgresql_where=text("superseded_utc IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
    )


class AssignmentVerification(Base):
    """A user's verdict on a peak-centric assignment (verification-calibration loop, V1).

    Human-in-the-loop confirmation/rejection of an identification: the honest source of the
    labelled golden set that later refits the confidence calibration
    (``docs/dev/verification_calibration_loop.md``). Append-only -- every verdict is kept for
    audit, and the score snapshot on an earlier one stays a valid calibration pair -- but the
    **current** verdict is marked rather than re-derived: exactly one row per identity has
    ``superseded_utc IS NULL``, and recording a new verdict stamps the one it replaces in the same
    transaction. The partial unique index below enforces that invariant in the database, so a
    reader filters ``superseded_utc IS NULL`` instead of taking a max by ``verified_utc``, and no
    consumer can silently count a retracted verdict.

    Keyed to the **stable identity** of what was judged -- ``sample_item_id`` + ``sample_peak_id``
    (an observed-peak id, stable across assignment runs) + ``assigned_formula`` +
    ``ionization_mechanism_id`` -- so a label survives re-runs that churn run-scoped rows. The
    run-scoped ``peak_assignment_id`` / ``peak_assignment_run_id`` are provenance (the row deletes to
    NULL on a re-run). ``fit_score`` / ``evidence`` / ``p_correct`` are **snapshotted at verification
    time**: the calibration pair must be pinned to the score the user actually judged.

    ``evidence_level`` records *why* the user is confident (the guardrail against a
    confirmation-bias loop): a reference-standard confirmation is weighted far above a visual guess.

    The calibration label pool selects from this table **alone**. A batch-level verdict on a
    batch peak lives in :class:`BatchPeakVerification` and never lands here - not even as one
    fabricated per-sample row per member sample - so one judgment fanned out over a batch
    cannot flood the pool with correlated labels. Keep the two tables apart.
    """

    __tablename__ = "assignment_verification"

    assignment_verification_id: Mapped[str] = mapped_column(
        String(32), primary_key=True
    )
    sample_item_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("sample_item.sample_item_id", ondelete="CASCADE"),
        index=True,
    )
    # Provenance link to the judged assignment row; SET NULL so the label outlives a re-run.
    peak_assignment_id: Mapped[Optional[str]] = mapped_column(
        String(32),
        ForeignKey("peak_assignment.peak_assignment_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    peak_assignment_run_id: Mapped[Optional[str]] = mapped_column(
        String(16), nullable=True
    )
    # Stable identity (survives re-runs): observed peak + judged formula/adduct.
    sample_peak_id: Mapped[str] = mapped_column(String(20), index=True)
    assigned_formula: Mapped[Optional[str]] = mapped_column(String(256))
    ionization_mechanism_id: Mapped[Optional[str]] = mapped_column(String(16))
    verdict: Mapped[str] = mapped_column(String(16))
    evidence_level: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    # Score snapshot at verification time (p_correct null when uncalibrated).
    fit_score: Mapped[Optional[float]] = mapped_column(Float)
    evidence: Mapped[Optional[float]] = mapped_column(Float)
    p_correct: Mapped[Optional[float]] = mapped_column(Float)
    note: Mapped[Optional[str]] = mapped_column(Text)
    context: Mapped[Optional[dict]] = mapped_column(JSON)
    # The identification claim (``docs/dev/identification_claims.md`` section
    # 5): the structure a confirmation names (a class's name alone at 3b), and
    # the level it states, its number and the scale's letter beside it, fixed
    # when it is made with the mapping's version in ``context``. Null on a
    # verdict that names no structure; ``level`` null where the verdict states
    # no level of its own and a reader takes the engine's; ``level_letter``
    # null at level 1 and on a claim made under version 1 of the mapping.
    claimed_inchikey: Mapped[Optional[str]] = mapped_column(String(27), index=True)
    claimed_name: Mapped[Optional[str]] = mapped_column(Text)
    level: Mapped[Optional[int]] = mapped_column(SmallInteger)
    level_letter: Mapped[Optional[str]] = mapped_column(String(1))
    verified_by: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("user.id", ondelete="SET NULL"), nullable=True, index=True
    )
    verified_utc: Mapped[dt] = mapped_column(
        TIMESTAMP(timezone=True), default=lambda: dt.now(timezone.utc)
    )
    # NULL on the one live verdict per identity; on a replaced verdict, the moment it was
    # replaced (the successor's verified_utc). Never cleared -- a superseded row is history.
    superseded_utc: Mapped[Optional[dt]] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "verdict IN ('confirmed', 'rejected', 'unsure')", name="verdict_valid"
        ),
        CheckConstraint(
            "evidence_level IS NULL OR evidence_level IN "
            "('reference_standard', 'msms', 'orthogonal', 'pattern', 'visual')",
            name="evidence_level_valid",
        ),
        *_claim_checks(),
        Index(
            "ix_assignment_verification_identity",
            "sample_item_id",
            "sample_peak_id",
        ),
        # One live verdict per stable identity. NULLS NOT DISTINCT because both
        # assigned_formula and ionization_mechanism_id are nullable, and under the default
        # NULLS DISTINCT two live verdicts on a formula-less peak would both be accepted --
        # exactly the case this index exists to reject. Partial, so superseded history is
        # unconstrained and a peak can accumulate any number of past verdicts.
        Index(
            "uq_assignment_verification_current",
            "sample_item_id",
            "sample_peak_id",
            "assigned_formula",
            "ionization_mechanism_id",
            unique=True,
            postgresql_where=text("superseded_utc IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
    )


__all__ = [
    "Base",
    "CompactAlternatives",
    "pack_alternative",
    "unpack_alternative",
    "Workspace",
    "WorkspaceMember",
    "User",
    "Role",
    "AccessToken",
    "hash_access_token",
    "UserRecoveryCode",
    "Notification",
    "NotificationFile",
    "AgentDevice",
    "Dataset",
    "DatasetTombstone",
    "SampleBatch",
    "SampleFile",
    "AcquisitionStream",
    "Ms2Group",
    "SampleItem",
    "TargetCollection",
    "TargetCollectionInSampleBatch",
    "TargetCompound",
    "TargetCompoundInTargetCollection",
    "TargetIon",
    "TargetIsotope",
    "IonizationMechanism",
    "IonizationMode",
    "MethodBinding",
    "MatchSample",
    "MatchCollection",
    "MatchCompound",
    "MatchIon",
    "MatchIsotope",
    "MatchRating",
    "PeakAssignmentRun",
    "PeakAssignment",
    "SampleMeasurementModel",
    "BatchPeak",
    "BatchPeakOccurrence",
    "BatchPeakVerification",
    "BatchPeakRun",
    "BatchPeakStage",
    "BatchPeakRunAnchor",
    "AttributeTemplate",
    "AttributeTemplateField",
    "MetadataField",
    "Environment",
    "AcquisitionMetadata",
    "Instrument",
    "InstrumentFunction",
    "ReferenceSource",
    "ReferenceCompound",
    "ReferenceSpectrum",
    "AssignmentCalibration",
    "AssignmentVerification",
]
