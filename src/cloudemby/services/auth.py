"""Authentication, hashed token issuance/revocation, and user lifecycle service."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.core.security import (
    generate_token,
    hash_password,
    hash_token,
    needs_rehash,
    verify_password,
)
from cloudemby.db.base import utcnow
from cloudemby.db.models.user import User, UserToken
from cloudemby.db.session import is_sqlite_lock_error

logger = logging.getLogger(__name__)
_LAST_USED_TOUCH_INTERVAL = timedelta(seconds=60)


class AuthError(RuntimeError):
    """Domain error for authentication and user lifecycle guardrails."""

    def __init__(self, message: str, *, status_code: int = 401) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(slots=True, frozen=True)
class IssuedToken:
    """Plaintext token returned once at login time alongside DB record metadata."""

    token: str
    token_id: str
    user: User
    token_scope: str


class AuthService:
    """Manages user authentication, scoped hashed tokens, and admin safety invariants."""

    def __init__(self, *, token_ttl_days: int = 30) -> None:
        self._token_ttl_days = token_ttl_days

    async def authenticate_user(
        self,
        session: AsyncSession,
        username: str,
        password: str,
        *,
        require_admin: bool = False,
    ) -> User:
        """Verify username/password and active/admin flags."""
        clean_username = username.strip()
        if not clean_username or not password:
            raise AuthError("用户名或密码不能为空", status_code=401)

        user = await session.scalar(select(User).where(User.username == clean_username))
        if user is None or not verify_password(password, user.password_hash):
            raise AuthError("用户名或密码错误", status_code=401)
        if not user.is_active:
            raise AuthError("账号已被禁用", status_code=403)
        if require_admin and not user.is_admin:
            raise AuthError("需要管理员权限", status_code=403)

        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
            await session.commit()
        return user

    async def issue_token(
        self,
        session: AsyncSession,
        user: User,
        *,
        token_scope: str,
        client_name: str | None = None,
        device_name: str | None = None,
        device_id: str | None = None,
        app_version: str | None = None,
        ttl_days: int | None = None,
    ) -> IssuedToken:
        """Create a new opaque token and store only its SHA-256 hash."""
        if token_scope not in {"emby", "admin"}:
            raise ValueError(f"Invalid token_scope: {token_scope!r}")
        if token_scope == "admin" and not user.is_admin:
            raise AuthError("非管理员无法签发管理端 Token", status_code=403)

        raw_token = generate_token(32)
        now = utcnow()
        days = self._token_ttl_days if ttl_days is None else ttl_days
        expires_at = now + timedelta(days=days) if days > 0 else None

        record = UserToken(
            user_id=user.id,
            token_hash=hash_token(raw_token),
            token_scope=token_scope,
            client_name=client_name,
            device_name=device_name,
            device_id=device_id,
            app_version=app_version,
            expires_at=expires_at,
            last_used_at=now,
            created_at=now,
        )
        session.add(record)
        await session.commit()
        await session.refresh(record)
        return IssuedToken(
            token=raw_token,
            token_id=record.id,
            user=user,
            token_scope=token_scope,
        )

    async def login(
        self,
        session: AsyncSession,
        username: str,
        password: str,
        *,
        token_scope: str,
        client_name: str | None = None,
        device_name: str | None = None,
        device_id: str | None = None,
        app_version: str | None = None,
    ) -> IssuedToken:
        """Authenticate and issue a scoped session token."""
        user = await self.authenticate_user(
            session,
            username,
            password,
            require_admin=(token_scope == "admin"),
        )
        return await self.issue_token(
            session,
            user,
            token_scope=token_scope,
            client_name=client_name,
            device_name=device_name,
            device_id=device_id,
            app_version=app_version,
        )

    async def verify_token(
        self,
        session: AsyncSession,
        raw_token: str | None,
        *,
        required_scope: str,
    ) -> tuple[User, UserToken] | None:
        """Validate raw token against hashed DB store, enforcing scope, expiry, and user state."""
        if not raw_token:
            return None
        digest = hash_token(raw_token.strip())
        token_row = await session.scalar(
            select(UserToken).where(
                UserToken.token_hash == digest,
                UserToken.token_scope == required_scope,
            )
        )
        if token_row is None:
            return None

        now = utcnow()
        if token_row.expires_at is not None:
            expires_at = (
                token_row.expires_at.replace(tzinfo=UTC)
                if token_row.expires_at.tzinfo is None
                else token_row.expires_at.astimezone(UTC)
            )
            if expires_at <= now:
                return None

        user = await session.get(User, token_row.user_id)
        if user is None or not user.is_active:
            return None
        if required_scope == "admin" and not user.is_admin:
            return None

        if token_row.last_used_at is None:
            should_touch = True
        else:
            last_used = (
                token_row.last_used_at.replace(tzinfo=UTC)
                if token_row.last_used_at.tzinfo is None
                else token_row.last_used_at.astimezone(UTC)
            )
            should_touch = (now - last_used) >= _LAST_USED_TOUCH_INTERVAL

        if should_touch:
            token_id = token_row.id
            # Materialize scalar fields before expunge so a lock rollback cannot expire them.
            _ = (
                user.id,
                user.username,
                user.password_hash,
                user.is_admin,
                user.is_active,
                user.created_at,
                user.updated_at,
            )
            _ = (
                token_row.id,
                token_row.user_id,
                token_row.token_hash,
                token_row.token_scope,
                token_row.client_name,
                token_row.device_name,
                token_row.device_id,
                token_row.app_version,
                token_row.last_used_at,
                token_row.expires_at,
                token_row.created_at,
            )
            if user in session:
                session.expunge(user)
            if token_row in session:
                session.expunge(token_row)
            try:
                await session.execute(
                    update(UserToken)
                    .where(UserToken.id == token_id)
                    .values(last_used_at=now)
                )
                await session.commit()
            except OperationalError as exc:
                if not is_sqlite_lock_error(exc):
                    raise
                await session.rollback()
                logger.debug(
                    "Skipped last_used_at update for token %s due to SQLite lock",
                    token_id,
                )
            else:
                token_row.last_used_at = now
        return user, token_row

    async def revoke_token(self, session: AsyncSession, raw_token: str) -> bool:
        """Revoke a single opaque token."""
        digest = hash_token(raw_token.strip())
        result = await session.execute(delete(UserToken).where(UserToken.token_hash == digest))
        await session.commit()
        return (result.rowcount or 0) > 0

    async def revoke_all_user_tokens(self, session: AsyncSession, user_id: str) -> int:
        """Invalidate every active session token belonging to `user_id`."""
        result = await session.execute(delete(UserToken).where(UserToken.user_id == user_id))
        await session.commit()
        return result.rowcount or 0

    async def _count_active_admins(self, session: AsyncSession) -> int:
        count = await session.scalar(
            select(func.count(User.id)).where(
                User.is_admin.is_(True),
                User.is_active.is_(True),
            )
        )
        return int(count or 0)

    async def create_user(
        self,
        session: AsyncSession,
        username: str,
        password: str,
        *,
        is_admin: bool = False,
        is_active: bool = True,
    ) -> User:
        clean_username = username.strip()
        if not clean_username:
            raise AuthError("用户名不能为空", status_code=400)
        if len(password) < 6:
            raise AuthError("密码长度至少为 6 位", status_code=400)

        existing = await session.scalar(select(User).where(User.username == clean_username))
        if existing is not None:
            raise AuthError(f"用户名 {clean_username!r} 已存在", status_code=409)

        user = User(
            username=clean_username,
            password_hash=hash_password(password),
            is_admin=is_admin,
            is_active=is_active,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user

    async def change_password(
        self,
        session: AsyncSession,
        user_id: str,
        new_password: str,
    ) -> User:
        """Change user password and revoke all existing tokens for that user."""
        if len(new_password) < 6:
            raise AuthError("密码长度至少为 6 位", status_code=400)
        user = await session.get(User, user_id)
        if user is None:
            raise AuthError("用户不存在", status_code=404)
        user.password_hash = hash_password(new_password)
        await session.execute(delete(UserToken).where(UserToken.user_id == user_id))
        await session.commit()
        await session.refresh(user)
        return user

    async def update_user_flags(
        self,
        session: AsyncSession,
        user_id: str,
        *,
        is_admin: bool | None = None,
        is_active: bool | None = None,
    ) -> User:
        """Update active/admin flags while protecting the last active admin."""
        user = await session.get(User, user_id)
        if user is None:
            raise AuthError("用户不存在", status_code=404)

        removing_admin = (is_admin is False and user.is_admin) or (
            is_active is False and user.is_active and user.is_admin
        )
        if (
            removing_admin
            and user.is_active
            and user.is_admin
            and await self._count_active_admins(session) <= 1
        ):
            raise AuthError("禁止禁用或降级最后一个活跃管理员", status_code=400)

        if is_admin is not None:
            user.is_admin = is_admin
        if is_active is not None:
            user.is_active = is_active

        if user.is_active is False:
            await session.execute(delete(UserToken).where(UserToken.user_id == user_id))
        elif is_admin is False:
            await session.execute(
                delete(UserToken).where(
                    UserToken.user_id == user_id,
                    UserToken.token_scope == "admin",
                )
            )
        await session.commit()
        await session.refresh(user)
        return user

    async def delete_user(self, session: AsyncSession, user_id: str) -> None:
        """Delete a user while protecting the last active admin."""
        user = await session.get(User, user_id)
        if user is None:
            raise AuthError("用户不存在", status_code=404)
        if user.is_admin and user.is_active and await self._count_active_admins(session) <= 1:
            raise AuthError("禁止删除最后一个活跃管理员", status_code=400)
        await session.delete(user)
        await session.commit()
