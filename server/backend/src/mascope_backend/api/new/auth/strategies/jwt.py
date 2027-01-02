import secrets
import time
from typing import NamedTuple, Optional

import jwt
from fastapi_users import exceptions
from fastapi_users.authentication import JWTStrategy
from fastapi_users.jwt import generate_jwt
from fastapi_users.manager import BaseUserManager

from mascope_backend.api.lib.exceptions.api_exceptions import NotFoundException
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.auth.sessions import (
    end_session,
    session_is_open,
    session_revoked,
    web_session_id,
)
from mascope_backend.db import User
from mascope_backend.runtime import runtime


class Claims(NamedTuple):
    """The claims of a token whose signature, audience and expiry hold."""

    user_id: str
    #: ``None`` for a token minted before tokens carried one.
    issued_at: Optional[int]
    #: ``None`` for a token without an expiry.
    expires_at: Optional[int]
    #: ``None`` for a token minted before tokens carried one.
    jti: Optional[str]

    @property
    def session_id(self) -> str:
        """The session's name in the record of the ended ones."""
        return web_session_id(self.user_id, self.issued_at, self.jti)


class WebSession(NamedTuple):
    """A web session that may be used, as its token gives it."""

    user: User
    #: The token's ``iat``, ``None`` for one minted before tokens carried one.
    issued_at: Optional[int]
    #: The token's ``exp``, ``None`` for a token without an expiry.
    expires_at: Optional[int]
    #: What a logout ends the session by (``sessions.web_session_id``).
    session_id: str


class SessionJWTStrategy(JWTStrategy[User, int]):
    """
    The web session token, which the server can end before it expires.

    fastapi-users writes only subject, audience and expiry, which leaves nothing
    to compare a revocation with. This strategy also writes ``iat`` and ``jti``
    and, on every read, refuses a token issued before the account's session
    cutoff and one whose session a logout has ended (see
    :mod:`mascope_backend.api.new.auth.sessions`). The refusal is a ``None``
    from :meth:`read_token`, which fastapi-users answers with its usual 401 -
    before any route dependency, so the password and enrolment gates never see
    a revoked session, and neither does ``GET /api/users/me``, which skips them.
    """

    async def write_token(self, user: User) -> str:
        data = {
            "sub": str(user.id),
            "aud": self.token_audience,
            "iat": int(time.time()),
            # The issue time is a whole second, which two sessions of one
            # account can share; this is the session's own.
            "jti": secrets.token_urlsafe(16),
        }
        return generate_jwt(
            data, self.encode_key, self.lifetime_seconds, algorithm=self.algorithm
        )

    async def read_session(
        self, token: Optional[str], user_manager: BaseUserManager[User, int]
    ) -> Optional[WebSession]:
        """
        The session a token opens: its account, its times and its id.

        The socket keeps the times and the id beside its session so it can make
        the same checks later without the token: subscribe compares the issue
        time with the account's session cutoff and asks whether a logout ended
        the session, and a session whose token has expired is signed out
        (:mod:`mascope_backend.socket.eviction`).

        :param token: The encoded token.
        :param user_manager: Resolves the subject to a user.
        :raises SessionCheckUnavailableException: When Redis, which has the
            sessions ended by a logout, cannot be read.
        :return: The session; ``None`` when the token is invalid or expired,
            its account is gone, or its session has been revoked or ended.
        """
        claims = self.decode(token)
        if claims is None:
            return None

        # A request has asked already, before it took its database permit
        # (auth/web_session.py). A caller that has not, as the socket's connect,
        # asks here: before the account is read, so a Redis that hangs is not
        # waited for with a database connection in hand.
        checked = getattr(user_manager, "open_session_id", None)
        if checked != claims.session_id and not await session_is_open(
            claims.session_id
        ):
            runtime.logger.info(
                f"Refused a web session of user {claims.user_id} that was signed out"
            )
            return None

        try:
            user = await user_manager.get(user_manager.parse_id(claims.user_id))
        except (exceptions.UserNotExists, exceptions.InvalidID, NotFoundException):
            # The project's UserManager.get raises NotFoundException (a 404)
            # for an account that is gone; a deleted account's cookie is no
            # session, so it answers 401 as an invalid token does.
            return None

        if session_revoked(user, claims.issued_at):
            runtime.logger.info(
                f"Refused a web session of user {user.id} issued before its "
                "session cutoff"
            )
            return None
        return WebSession(user, claims.issued_at, claims.expires_at, claims.session_id)

    async def destroy_token(self, token: str, user: User) -> None:
        """
        End the session of a token: the strategy's half of a logout.

        fastapi-users' JWT strategy cannot, so its logout only clears the
        cookie, and a copy of the token works until it expires.

        :param token: The encoded token, as the logout request authenticated
            with it.
        :param user: The account it belongs to.
        :raises SessionCheckUnavailableException: When the end could not be
            recorded; the logout then answers 503 and clears no cookie.
        """
        claims = self.decode(token)
        if claims is None:
            # Expired since the request authenticated: refused already.
            return
        await end_session(claims.session_id, claims.expires_at)

    def issued_at(self, token: Optional[str]) -> Optional[int]:
        """
        The issue time of a token, without looking its account up.

        For a caller that has already authenticated the token and needs only
        which session it is: logout signs out the sockets that session
        authenticated (:func:`mascope_backend.socket.eviction.sign_out_session`).

        :param token: The encoded token.
        :return: Its ``iat``, or ``None`` when it has none or is invalid.
        """
        claims = self.decode(token)
        return claims.issued_at if claims else None

    def decode(self, token: Optional[str]) -> Optional[Claims]:
        """
        A token's claims, once its signature, audience and expiry hold.

        :param token: The encoded token.
        :return: The claims; ``None`` when the token is invalid or expired.
        """
        if token is None:
            return None
        try:
            data = jwt.decode(
                token,
                self.decode_key,
                audience=self.token_audience,
                algorithms=[self.algorithm],
                # The issue time is compared with the cutoff (sessions.py).
                # PyJWT's own check would refuse a token that reads as issued
                # in the future, which a host clock set back makes of every
                # session opened just before.
                options={"verify_iat": False},
            )
        except jwt.PyJWTError:
            return None
        user_id = data.get("sub")
        if user_id is None:
            return None
        issued_at = data.get("iat")
        if issued_at is not None and not isinstance(issued_at, int):
            return None
        # PyJWT has already refused an expired token and a non-numeric expiry.
        expires_at = data.get("exp")
        if expires_at is not None:
            expires_at = int(expires_at)
        # Nor does it let a token pass whose id is not text.
        return Claims(user_id, issued_at, expires_at, data.get("jti"))

    async def read_token(
        self, token: Optional[str], user_manager: BaseUserManager[User, int]
    ) -> Optional[User]:
        session = await self.read_session(token, user_manager)
        return session.user if session else None


# JWT strategy for cookie authentication
def get_jwt_strategy() -> SessionJWTStrategy:
    """
    Returns a JWT strategy for handling user authentication via cookies.

    This function configures a JWT (JSON Web Token) strategy, which FastAPI Users uses to handle
    user authentication. The JWT is signed using a secret key and has a defined expiration time.

    :return: A configured JWT strategy for handling authentication.
    :rtype: SessionJWTStrategy
    """
    return SessionJWTStrategy(
        secret=auth_settings.JWT_SECRET_KEY,
        lifetime_seconds=auth_settings.JWT_EXPIRATION_SECONDS,
        token_audience=auth_settings.JWT_AUDIENCE,
        algorithm=auth_settings.JWT_ALGORITHM,
    )
