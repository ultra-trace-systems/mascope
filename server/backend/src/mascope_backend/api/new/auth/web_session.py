"""
The web session check of a request, made before the request holds anything.

Whether a logout ended a session is on record in Redis
(:mod:`mascope_backend.api.new.auth.sessions`), and a Redis that hangs is waited
for, for seconds. fastapi-users reads the session token once the sign-in's
database session is open, which takes one of the worker's few ``db_semaphore``
permits. Asked there, a handful of web requests waiting on Redis would keep
every permit, and the requests with an access token, which need no Redis, would
queue behind them. So sign-in resolves the user manager through
:func:`get_signed_in_user_manager`, which asks first.
"""

from typing import Optional

from fastapi import Depends, HTTPException, Request, status

from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.auth.sessions import session_is_open
from mascope_backend.api.new.auth.strategies import get_jwt_strategy
from mascope_backend.api.new.users.user_manager.dependencies import get_user_manager
from mascope_backend.api.new.users.user_manager.service import UserManager
from mascope_backend.runtime import runtime


async def check_web_session(request: Request) -> Optional[str]:
    """
    Refuse a request whose web session a logout has ended.

    :param request: The incoming request. One without the session cookie, as
        every request with an access token is, asks Redis nothing.
    :raises HTTPException: 401, as fastapi-users answers for a token the
        strategy refuses.
    :raises SessionCheckUnavailableException: 503 when Redis cannot be read.
    :return: The session found open; ``None`` without a valid session token,
        which the strategy then refuses.
    """
    token = request.cookies.get(auth_settings.COOKIE_NAME)
    claims = get_jwt_strategy().decode(token)
    if claims is None:
        return None
    if not await session_is_open(claims.session_id):
        runtime.logger.info(
            f"Refused a web session of user {claims.user_id} that was signed out"
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
    return claims.session_id


async def get_signed_in_user_manager(
    # First, and the order matters: FastAPI resolves them in turn, and the user
    # manager's database session takes the permit.
    open_session_id: Optional[str] = Depends(check_web_session),
    user_manager: UserManager = Depends(get_user_manager),
) -> UserManager:
    """
    The user manager sign-in reads a request's account with.

    :param open_session_id: The session :func:`check_web_session` found open.
    :param user_manager: The request's user manager.
    :return: The user manager, told which session need not be asked about again.
    """
    user_manager.open_session_id = open_session_id
    return user_manager
