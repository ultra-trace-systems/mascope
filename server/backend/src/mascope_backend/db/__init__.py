"""
Database initialization and configuration module.

This module handles PostgreSQL database connection setup, session management,
and initialization procedures.

Exports:
- Database connection functions (configure_database_engine, async_session, etc.)
- All ORM models from models.py
- All view mappings from views.py
"""

import asyncio
import os
from contextlib import AsyncExitStack, asynccontextmanager
from typing import AsyncGenerator, AsyncIterator, cast

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from mascope_backend.db import models
from mascope_backend.db.models import *  # noqa: F403, F401 - re-export models
from mascope_backend.db.secrets import postgres_password
from mascope_backend.db.views import Sample
from mascope_backend.runtime import runtime
from mascope_runtime.config import BackendConfig


# Initialize global variables at module load
ASYNC_SESSION_MAKER: async_sessionmaker[AsyncSession] | None = None
db_cfg = cast(BackendConfig, runtime.config).database

# Admission control for the dependency-injected session path (get_async_session
# only - nothing else may take a permit; see _DB_SEMAPHORE_PERMITS).
#
# A permit holder needs more than one connection. The auth SELECT opens a
# transaction on the injected session that is not committed, so that connection is
# held until the request ends; dependencies and controllers that run while it is
# still open (require_workspace_role -> _get_workspace_membership, and the ~290
# other async_session() call sites) then check out a SECOND connection, ungated.
# Free capacity beyond the admitted holders is what makes that second checkout
# possible.
#
# So the size is NOT a free choice, and NOT simply pool_size. Two conditions have
# to hold at once for N admitted holders:
#
#   N <= pool_size     - their own connections fit in the base pool
#   N <= max_overflow  - the overflow can serve all N nested checkouts at once
#
# hence min(). Sizing at the pool ceiling (pool_size + max_overflow) deadlocks the
# worker: every holder takes its auth connection, the pool is empty, and all of
# them then block on their nested checkout until pool_timeout (120 s) expires - on
# prod defaults, ten requests stalling a worker for two minutes. Sizing at
# pool_size alone is only safe while max_overflow >= pool_size, which prod (3/7)
# and dev (5/10) satisfy but the shipped base defaults (3/2) do not - so the
# condition is computed here rather than restated in a comment and left to drift.
#
# max(1, ...) keeps a max_overflow of 0 from producing a semaphore that admits
# nobody. See #1845.


def session_permits(pool_size: int, max_overflow: int) -> int:
    """How many requests a worker's pool admits at once (the rule above).

    Each holds up to two connections: its own, and the nested checkout its
    dependencies make. The sample-run gate (``peak_assignments.admission``)
    leaves them that much of the pool.

    :param pool_size: The pool's ``pool_size``.
    :param max_overflow: The pool's ``max_overflow``.
    :return: The number of permits, at least one.
    """
    return max(1, min(pool_size, max_overflow))


_DB_SEMAPHORE_PERMITS = session_permits(db_cfg.pool_size, db_cfg.max_overflow)
db_semaphore = asyncio.Semaphore(_DB_SEMAPHORE_PERMITS)


# Database configuration and session management
async def configure_database_engine() -> None:
    """
    Configure the PostgreSQL async engine and global session maker
    using SQLAlchemy's async_sessionmaker.
    This function is called during initialization (once per worker during startup)
    to establish a connection with the database.

    :return: None
    """
    database_url = db_cfg.get_postgres_url(
        password=postgres_password, env_name=runtime.env.name
    )
    db_name = db_cfg.get_postgres_database_name(env_name=runtime.env.name)
    runtime.logger.info(f"Using PostgreSQL at {db_cfg.host}:{db_cfg.port}/{db_name}")

    trace_mode: bool = runtime.config.log_level == "trace"

    engine = create_async_engine(
        database_url,
        pool_pre_ping=db_cfg.pool_pre_ping,
        echo=trace_mode,
        pool_size=db_cfg.pool_size,
        max_overflow=db_cfg.max_overflow,
        pool_timeout=db_cfg.pool_timeout,
    )

    # Define the global session maker using async_sessionmaker
    global ASYNC_SESSION_MAKER
    ASYNC_SESSION_MAKER = async_sessionmaker(
        engine, expire_on_commit=db_cfg.expire_on_commit
    )


async def dispose_engine() -> None:
    """
    Dispose the async engine and close all connection pool connections.
    Resets ASYNC_SESSION_MAKER to None so any accidental post-dispose
    call to async_session() fails immediately.
    No-op if the engine has not been configured.

    :return: None
    """
    global ASYNC_SESSION_MAKER
    if ASYNC_SESSION_MAKER is None:
        return
    engine = ASYNC_SESSION_MAKER.kw["bind"]
    await engine.dispose()
    ASYNC_SESSION_MAKER = None


def async_session() -> AsyncSession:
    """
    Session getter for manual session management.

    This function returns a new SQLAlchemy session that needs to be manually handled.
    It is useful for scenarios where we need fine-grained control over the session's
    lifecycle, such as flushing manually or performing tasks outside the session block.

    Key points:
    - Requires manual management (you must use `async with`).
    - Useful for batch processing where manual flushes or commits are required.

    Example usage:
        async with async_session() as session:
            # Perform operations within the session block
            session.flush()  # Optionally flush without committing

    :return: A new SQLAlchemy async session.
    :rtype: AsyncSession
    """
    if ASYNC_SESSION_MAKER is None:
        raise RuntimeError(
            "Database engine is not configured. Call configure_database_engine() first."
        )
    return ASYNC_SESSION_MAKER()


@asynccontextmanager
async def owned_session(
    independent_transaction: bool, session: AsyncSession | None = None
) -> AsyncIterator[AsyncSession | None]:
    """
    The session a controller taking an ``independent_transaction`` flag runs in.

    Not independent, it is the caller's ``session``, left open for the caller
    to commit. Independent, it is a session opened here and closed on the way
    out, however the controller leaves: a commit returns the connection, but a
    failure before it would leave the connection checked out until the garbage
    collector terminates it ("The garbage collector is trying to clean up
    non-checked-in connection"). The close is shielded, so a request cancelled
    mid-save - a client gone, which cancels the handler again at its next
    await - still returns the connection.

    Example usage:
        async with owned_session(independent_transaction, session) as session:
            ...

    :param independent_transaction: Whether the controller runs a transaction
        of its own.
    :param session: The caller's session, for a controller that does not.
    :yield: The session to run in.
    """
    if not independent_transaction:
        yield session
        return
    own = async_session()
    try:
        yield own
    finally:
        await asyncio.shield(own.close())


async def get_async_session(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency-injected session for FastAPI route handlers.

    This function yields a session that is automatically managed by FastAPI's
    dependency injection system. The session holds one ``db_semaphore``
    permit from the moment it is opened until it is closed, and how long
    that is depends on the scope it is declared with:

    - ``Depends(get_async_session, scope="function")`` closes it when the
      endpoint returns and its response has been built, before the response
      is sent and before the request's background tasks run.
    - ``Depends(get_async_session)``, request scope, closes it only after
      the response is sent and every background task has run (FastAPI
      0.118 and later). A route that hands a long run to
      ``background_tasks.add_task`` would hold the permit for the whole run,
      and once a worker's permits are all held that way, every signed-in
      request on it waits (#3240).

    Every request reaches it through sign-in: ``get_user_db`` and
    ``get_access_token_db`` declare it function-scoped and share the one
    session. A new caller declares it function-scoped too, and returns
    rather than yields if it wraps it in a dependency of its own: FastAPI
    refuses a request-scoped ``yield`` dependency that depends on a
    function-scoped one.

    A route that waits long inside the endpoint itself, and needs nothing more
    of the sign-in, gives both back sooner with ``release_request_session``.

    Example usage in a FastAPI route:
        from fastapi import Depends

        @app.get("/items")
        async def get_items(
            session: AsyncSession = Depends(get_async_session, scope="function"),
        ):
            # Perform operations within the session

    :param request: The request the session is opened for.
    :yield: Yields an active SQLAlchemy session for database interactions.
    :rtype: AsyncGenerator[AsyncSession, None]
    """
    if ASYNC_SESSION_MAKER is None:
        raise RuntimeError(
            "Database engine is not configured. Call configure_database_engine() first."
        )
    async with AsyncExitStack() as held:
        await held.enter_async_context(db_semaphore)
        session = await held.enter_async_context(ASYNC_SESSION_MAKER())
        # Closing the stack empties it, so an early release leaves nothing to
        # close, or to give back twice, on the way out.
        request.state.release_db_session = held.aclose
        yield session


async def release_request_session(request: Request) -> None:
    """
    Close a request's injected session and give back its permit now.

    For a route whose endpoint waits long on something other than the
    database: until the endpoint returns, the request would otherwise keep one
    of the worker's few ``db_semaphore`` permits, and a few such requests
    would leave every other signed-in request on the worker waiting. The
    signed-in user stays readable, its columns being loaded; the injected
    session must not be used again. A session the route opens itself
    (``async_session``) is unaffected.

    :param request: The request whose sign-in opened the session. One that
        opened none, or released it already, is left as it is.
    """
    release = getattr(request.state, "release_db_session", None)
    if release is not None:
        await release()


# Initialization and main interface functions
async def init_db() -> None:
    """
    Initialize database connection for a worker process.

    This function is called by each worker during startup.
    It configures the database engine for this worker's connection pool.

    :raises Exception: If engine configuration or connection test fails
    :return: None
    """
    try:
        await configure_database_engine()
        await _test_database_connection()
        _log_pool_configuration()
    except Exception:
        runtime.logger.exception("Database initialization error")
        raise


async def _test_database_connection() -> None:
    """
    Test connection and log PostgreSQL version.

    :raises Exception: If the connection cannot be established
    :return: None
    """
    try:
        async with async_session() as session:
            result = await session.execute(text("SELECT version()"))
            pg_version = result.scalar()
            runtime.logger.info(
                f"PostgreSQL connection established successfully. Version: {pg_version}"
            )

            result = await session.execute(text("SELECT datname FROM pg_database"))
            databases = [row[0] for row in result.fetchall()]
            runtime.logger.debug(f"Available databases: {databases}")
    except Exception:
        # No log here: init_db logs the failure once, with the traceback
        raise


def _log_pool_configuration() -> None:
    """
    Log connection pool configuration for this worker.

    :return: None
    """
    if ASYNC_SESSION_MAKER is None:
        return
    try:
        engine = ASYNC_SESSION_MAKER.kw["bind"]
        worker_pid = os.getpid()

        runtime.logger.debug(
            f"Worker {worker_pid} pool config: "
            f"size={engine.pool.size()}, "
            f"max_overflow={engine.pool._max_overflow}, "
            f"timeout={engine.pool._timeout}s, "
            f"session_admissions={_DB_SEMAPHORE_PERMITS}"
        )
        # Say so when the overflow is what caps admissions, rather than letting
        # the throttle look like the pool size it no longer follows. Raising
        # pool_size is the obvious response to pool exhaustion, and on its own
        # it does not raise this: the nested checkout every admitted request
        # makes is served from max_overflow.
        if db_cfg.max_overflow < db_cfg.pool_size:
            runtime.logger.warning(
                f"max_overflow ({db_cfg.max_overflow}) is below pool_size "
                f"({db_cfg.pool_size}), so concurrent injected sessions are "
                f"capped at {_DB_SEMAPHORE_PERMITS} instead of "
                f"{db_cfg.pool_size}. Raise max_overflow to at least pool_size "
                "to use the whole base pool."
            )
    except Exception as e:
        runtime.logger.debug(f"Could not log pool configuration: {e}")


__all__ = [
    # Connection management
    "configure_database_engine",
    "dispose_engine",
    "async_session",
    "owned_session",
    "get_async_session",
    "init_db",
    # Views
    "Sample",
    # Models (dynamically included from models.__all__)
    *models.__all__,
]
