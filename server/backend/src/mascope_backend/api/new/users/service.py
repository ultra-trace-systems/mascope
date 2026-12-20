"""
User management CRUD service module.

This module provides core CRUD operations for user management in the Mascope server.
It extends the FastAPI Users library by combining its user management functionality
with custom operations and integrations, including role filtering, validation, etc.
"""

from typing import Optional, Union

from sqlalchemy import select

from mascope_backend.accounts import ACCOUNT_TYPE_MACHINE, refuse_machine_account
from mascope_backend.api.lib.api_features import api_controller
from mascope_backend.api.lib.exceptions.api_exceptions import NotFoundException
from mascope_backend.api.lib.sorting import (
    count_rows,
    order_by_clauses,
    sortable_columns,
)
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.auth.exceptions import ForbiddenAccessException
from mascope_backend.api.new.auth.sessions import revoke_user_sessions
from mascope_backend.api.new.roles.exceptions import InvalidRoleException
from mascope_backend.api.new.users.first_owner.util import (
    check_last_owner_deletion,
    check_owner_role_change,
)
from mascope_backend.api.new.users.me.schemas import (
    UserUpdateMe,
    UserUpdateMeCredentials,
)
from mascope_backend.api.new.users.password.generate import (
    generate_random_password,
)
from mascope_backend.api.new.users.schemas import (
    PublicUserSortColumn,
    UserCreate,
    UserPublic,
    UserRead,
    UserSortColumn,
    UserUpdate,
)
from mascope_backend.api.new.users.user_manager.service import UserManager
from mascope_backend.api.new.users.util import check_username_exists
from mascope_backend.api.new.workspaces.system import add_to_system_workspaces
from mascope_backend.db import Role, User, async_session
from mascope_backend.runtime import runtime
from mascope_backend.socket.eviction import evict_ended_sessions
from mascope_backend.socket.records.service import emit_record_updated


@api_controller()
async def get_users(
    role_name_min: Optional[str] = None,
    role_name_max: Optional[str] = None,
    page: int | None = None,
    limit: int | None = None,
    sort: str | None = None,
    order: str = "desc",
    caller: User | None = None,
) -> dict:
    """
    Retrieves a paginated, sorted, and optionally filtered list of users.

    :param role_name_min: Minimum role name for filtering (inclusive), defaults to None.
    :type role_name_min: Optional[str]
    :param role_name_max: Maximum role name for filtering (inclusive), defaults to None.
    :type role_name_max: Optional[str]
    :param page: Page number for pagination, defaults to None (no pagination).
    :type page: int | None
    :param limit: Number of results per page, defaults to None (no pagination).
    :type limit: int | None
    :param sort: Column name to sort by, defaults to None: "registered_at" for
                 an admin caller, "id" for anyone else.
    :type sort: str | None
    :param order: Sort order, either 'asc' or 'desc', defaults to "desc".
    :type order: str
    :param caller: The user making the request, used for access control. Admin and
                   higher roles see full user details, defaults to None (public view).
    :type caller: User | None
    :raises ForbiddenAccessException: If a caller below admin filters by role or
                                      sorts by a column outside ``PublicUserSortColumn``.
    :raises NotFoundException: If no users are found in the database.
    :return: A dictionary containing the user list and metadata.
    :rtype: dict
    """
    # Validate pagination parameters
    if (page is None) != (limit is None):
        raise ValueError(
            "Both 'page' and 'limit' must be provided together or both omitted."
        )
    # Admins/owners see full user details; others get public-only fields.
    admin_level = auth_settings.ROLE_ACCESS_LEVELS["admin"]
    full_view = caller is not None and (
        caller.is_superuser
        or (caller.role_id is not None and caller.role_id >= admin_level)
    )
    # A caller below admin reads ids and usernames only. Filtering by role, or
    # ordering by anything else, would disclose the values that view omits.
    if not full_view:
        if role_name_min or role_name_max:
            raise ForbiddenAccessException(
                "Filtering users by role requires the admin role."
            )
        if sort is not None and sort not in sortable_columns(PublicUserSortColumn):
            raise ForbiddenAccessException(
                "Sorting users by anything but id or username requires the admin role."
            )
    sort = sort or ("registered_at" if full_view else "id")

    async with async_session() as session:
        # Step 1: Construct the base query with join to Role. Machine accounts
        # are excluded: this list is the human user-management view, and a
        # machine account is administered through Paired machines instead.
        query = (
            select(User, Role.role_name)
            .join(Role, Role.role_id == User.role_id)
            .where(User.account_type != ACCOUNT_TYPE_MACHINE)
        )

        # Step 2: Apply filtering if specified
        if role_name_min or role_name_max:
            # Retrieve role levels from the configuration
            role_access_levels = auth_settings.ROLE_ACCESS_LEVELS

            if role_name_min:
                min_access_level = role_access_levels.get(role_name_min, None)
                if min_access_level is not None:
                    query = query.filter(Role.role_id >= min_access_level)

            if role_name_max:
                max_access_level = role_access_levels.get(role_name_max, None)
                if max_access_level is not None:
                    query = query.filter(Role.role_id <= max_access_level)

        # Step 3: Get total count for pagination, before ordering (count_rows
        # says why)
        total = await count_rows(session, query)

        # Step 4: Apply sorting; the user id breaks ties (order_by_clauses
        # says why)
        query = query.order_by(*order_by_clauses(User, sort, order, UserSortColumn))

        # Step 5: Apply pagination and execute the query
        if page is not None and limit is not None:
            query = query.offset(page * limit).limit(limit)
        result = await session.execute(query)

        # Step 6: Construct the response data
        schema = UserRead if full_view else UserPublic
        users = []
        for user, role_name in result.all():
            user_data = user.to_dict()
            user_data["role_name"] = role_name
            users.append(schema.model_validate(user_data))

    return {
        "message": f"Retrieved {len(users)} user records.",
        "results": total,
        "data": users,
    }


@api_controller()
async def get_user(user_id: int) -> dict:
    """
    Retrieves a user by their ID.

    :param user_id: The ID of the user to retrieve.
    :type user_id: int
    :raises NotFoundException: If the user does not exist.
    :return: The user object.
    """
    async with async_session() as session:
        # Step 1: Retrieve the user by ID
        user = await session.get(User, user_id)
        if not user:
            raise NotFoundException(f"User with ID '{user_id}' not found.")

        # Step 2: Validate the user's role ID
        role_access_levels = auth_settings.ROLE_ACCESS_LEVELS
        if user.role_id is None or user.role_id not in role_access_levels.values():
            raise InvalidRoleException(
                detail=f"The user's role ID '{user.role_id}' is not defined in the configuration. Please check for configuration issues"
            )

        # Step 3: Fetch role name by joining with the Role table
        query = select(Role.role_name).filter(Role.role_id == user.role_id)
        result = await session.execute(query)
        role_name = result.scalar_one_or_none()

        if not role_name:
            raise InvalidRoleException(
                detail=f"The role ID '{user.role_id}' is not defined in the configuration. Please check for configuration issues"
            )

        # Step 4: Prepare and return the validated user data
        user_data = user.to_dict()
        user_data["role_name"] = role_name

        # Step 5: Validate and return the user read data
        validated_user = UserRead.model_validate(user_data)
        return {
            "message": f"User '{validated_user.username}' retrieved.",
            "data": validated_user,
        }


@api_controller()
async def register_user(
    user_create: UserCreate,
    user_manager: UserManager,
    safe: bool = True,
    require_password_change: bool = True,
) -> dict:
    """
    Registers a new user in Mascope.

    :param user_create: The details of the user to be registered.
    :type user_create: UserCreate
    :param user_manager: The UserManager instance for user operations.
    :type user_manager: UserManager
    :param safe: If True, sensitive fields (is_superuser, is_active, is_verified)
                will be restricted during creation, defaults to True
    :type safe: bool
    :param require_password_change: Whether the account must replace its password
                before it can use the application, defaults to True because the
                password is one someone else knows.
    :type require_password_change: bool
    :raises UsernameAlreadyExistsException: If the username already exists.
    :raises UserAlreadyExists: If a user with the same email already exists.
    :return: The registered user's details, and the generated temporary password
             when the caller supplied none.
    :rtype: dict
    """
    # --- Check if the username already exists ---
    await check_username_exists(user_create.username)

    # --- Generate the hand-over password when the caller supplied none ---
    # Asking an administrator to invent one buys nothing: the holder must
    # replace it at first sign-in regardless, so its only job is to survive
    # being read out once. A generated one does that better than an invented
    # one, and cannot be a password the administrator uses elsewhere. Returned
    # exactly once, like a password reset; nothing can recover it afterwards.
    generated_password = None
    if not user_create.password:
        generated_password = generate_random_password()
        user_create.password = generated_password

    # --- Sync is_superuser with role_id (owner role requires superuser) ---
    user_create.is_superuser = (
        user_create.role_id == auth_settings.ROLE_ACCESS_LEVELS.get("owner")
    )

    # --- Create the user ---
    created_user = await user_manager.create(
        user_create=user_create,
        safe=safe,
        require_password_change=require_password_change,
    )

    # --- Auto-add to system workspaces with matching global role ---
    role_name = next(
        (
            name
            for name, level in auth_settings.ROLE_ACCESS_LEVELS.items()
            if level == user_create.role_id
        ),
        "guest",
    )
    await add_to_system_workspaces(created_user.id, role_name)

    # --- Validate and return the registered user's details ---
    user = (await get_user(user_id=created_user.id))["data"]
    if generated_password is None:
        return {
            "message": f"User '{user.username}' registered successfully.",
            "data": user,
        }
    return {
        "message": (
            f"User '{user.username}' registered. Share the temporary password "
            "with them - it is shown only once, and they must replace it at "
            "first sign-in."
        ),
        "data": user,
        "temporary_password": generated_password,
    }


@api_controller()
async def update_user(
    user_id: int,
    user_update: Union[UserUpdate, UserUpdateMe, UserUpdateMeCredentials],
    user_manager: UserManager,
) -> dict:
    """
    Updates a user's details.

    :param user_id: The ID of the user to update.
    :type user_id: int
    :param user_update: The updates to apply to the user.
    :type user_update: UserUpdate
    :param user_manager: The UserManager instance.
    :type user_manager: UserManager
    :raises NotFoundException: If the user does not exist.
    :raises LastOwnerDowngradeException: If attempting to downgrade the last owner
    :return: The updated user details.
    """
    # --- Retrieve the user ---
    user = await user_manager.get(user_id)

    # --- Machine accounts are not managed here ---
    refuse_machine_account(user)

    # --- Check owner role downgrade only for full UserUpdate schema ---
    if (
        isinstance(user_update, UserUpdate)
        and hasattr(user_update, "role_id")
        and user_update.role_id is not None
    ):
        await check_owner_role_change(user_id, user_update.role_id)

        # --- Sync is_superuser with role_id (owner role requires superuser) ---
        user_update.is_superuser = (
            user_update.role_id == auth_settings.ROLE_ACCESS_LEVELS.get("owner")
        )

    # --- Check username new username already exists if it's being updated ---
    if (
        hasattr(user_update, "username")
        and user_update.username
        and user_update.username != user.username
    ):
        await check_username_exists(user_update.username)

    # --- Update the user ---
    await user_manager.update(user_update, user)

    # --- Validate and return the updated user details ---
    user = (await get_user(user_id=user_id))["data"]
    message = f"User '{user.username}' updated successfully."
    if user_update.password is not None:
        message += " Access tokens must be regenerated due to password change."
    return {
        "message": message,
        "data": user,
    }


@api_controller()
async def delete_user(user_id: int, user_manager: UserManager) -> dict:
    """
    Deletes a user by their ID.

    :param user_id: The ID of the user to delete.
    :type user_id: int
    :param user_manager: The UserManager instance.
    :type user_manager: UserManager
    :raises NotFoundException: If the user does not exist.
    :raises LastOwnerDeletionException: If attempting to delete the last owner
    :return: A success message.
    :rtype: dict
    """
    # Step 1: Fetch the user
    user = await user_manager.get(user_id)

    # A machine account is removed by revoking its device, not deleted here -
    # deleting it would orphan the device and silently break the agent.
    refuse_machine_account(user)

    # Step 2: Check if this would remove last owner
    await check_last_owner_deletion(user_id)

    # Step 3: Perform the delete operation
    await user_manager.delete(user)

    return {"message": f"User '{user.username}' deleted successfully."}


@api_controller()
async def sign_out_everywhere(user_id: int) -> dict:
    """
    End every web session of an account.

    Moves the account's session cutoff to now (see
    :mod:`mascope_backend.api.new.auth.sessions`), so every browser signed in
    as it is refused on its next request, the caller's own included when it is
    the same account. API access tokens are separate credentials and are left
    alone; the account can sign in again straight away.

    :param user_id: The account whose sessions to end.
    :raises NotFoundException: If the user does not exist.
    :raises ForbiddenAccessException: If the account is a machine account.
    :return: A success message.
    :rtype: dict
    """
    async with async_session() as session:
        user = await session.get(User, user_id)
    if user is None:
        raise NotFoundException(f"User with ID '{user_id}' not found.")
    # A machine account never signs in, so it has no web session to end.
    refuse_machine_account(user)

    if await revoke_user_sessions(user_id) is None:
        raise NotFoundException(f"User with ID '{user_id}' not found.")
    await evict_ended_sessions(user_id)

    # Open tabs re-fetch the current user on this event, which is how they find
    # out their session is over without waiting for the next click. The auth
    # store ignores the payload, so the id is enough.
    await emit_record_updated(
        record_type="user_me",
        record_id=str(user_id),
        record={"id": user_id},
        room=f"user-{user_id}",
    )
    runtime.logger.info(f"Web sessions of user {user_id} were signed out")
    return {
        "message": (
            "Every web session of this account has been signed out. API access "
            "tokens are not affected."
        )
    }
