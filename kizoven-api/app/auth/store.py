"""PostgreSQL persistence for users, auth identities, opaque sessions, and OAuth PKCE states."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import psycopg

from app.auth.passwords import normalize_email
from app.config import DEFAULT_POSTGRES_URL
from app.storage.db import JobRepository, _PostgresConnectionPool


class EmailAlreadyExistsError(RuntimeError):
    """Raised when registering an email address that already exists."""


class UserInactiveError(RuntimeError):
    """Raised when an operation requires an active user."""


class EmailPasswordUnavailableError(RuntimeError):
    """Raised when the account has no email password to change."""


class IncorrectCurrentPasswordError(RuntimeError):
    """Raised when the supplied current password does not match."""


@dataclass(frozen=True)
class AuthenticatedUser:
    """Verified user identity safe for API serialization and request context."""

    user_id: str
    email: str
    name: str
    avatar_url: str | None
    auth_providers: tuple[str, ...]
    notify_job_finished: bool = True
    notify_product_updates: bool = False
    created_at: str = ""
    updated_at: str = ""

    @property
    def has_password(self) -> bool:
        return "email" in self.auth_providers

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize public profile fields without exposing credentials."""
        return {
            "user_id": self.user_id,
            "email": self.email,
            "name": self.name,
            "avatar_url": self.avatar_url,
            "auth_providers": list(self.auth_providers),
            "notify_job_finished": self.notify_job_finished,
            "notify_product_updates": self.notify_product_updates,
            "has_password": self.has_password,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def hash_session_token(raw_token: str) -> str:
    """Compute SHA-256 hex digest of an opaque session token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _utc_now_dt() -> datetime:
    return datetime.now(timezone.utc)


def sanitize_session_metadata(value: str | None, limit: int) -> str | None:
    """Remove control characters and bound the length of stored client metadata."""
    printable = "".join(char for char in (value or "") if char.isprintable())
    return printable.strip()[:limit].rstrip() or None


class AuthRepository:
    """PostgreSQL repository for users, identities, sessions, and OAuth PKCE states."""

    def __init__(
        self,
        database_url: str = DEFAULT_POSTGRES_URL,
        *,
        pool: _PostgresConnectionPool | None = None,
        pool_min: int = 1,
        pool_max: int = 10,
    ) -> None:
        if pool is not None:
            self.database_url = pool.dsn
            self._pool = pool
            self._owns_pool = False
        else:
            resolved = str(database_url or "").strip() or DEFAULT_POSTGRES_URL
            if not resolved.startswith(("postgresql://", "postgres://")):
                raise ValueError(
                    f"AuthRepository requires a PostgreSQL connection URL (got '{resolved}')"
                )
            self.database_url = resolved
            self._pool = _PostgresConnectionPool(
                self.database_url,
                min_size=max(1, int(pool_min)),
                max_size=max(1, int(pool_max)),
            )
            self._owns_pool = True
        self.init_db()

    def close(self) -> None:
        """Close the PostgreSQL pool only if owned by this repository instance."""
        if self._owns_pool:
            self._pool.close()

    @contextmanager
    def _connect(self) -> Iterator[psycopg.Connection[dict[str, Any]]]:
        with self._pool.connection() as conn:
            yield conn

    def init_db(self) -> None:
        """Create and migrate auth tables and indexes idempotently."""
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    avatar_url TEXT,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMPTZ NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_identities (
                    identity_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    provider TEXT NOT NULL,
                    provider_user_id TEXT NOT NULL,
                    password_hash TEXT,
                    email TEXT,
                    created_at TIMESTAMPTZ NOT NULL,
                    UNIQUE (provider, provider_user_id)
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    session_id TEXT PRIMARY KEY,
                    token_hash TEXT NOT NULL UNIQUE,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    expires_at TIMESTAMPTZ NOT NULL,
                    revoked_at TIMESTAMPTZ,
                    created_at TIMESTAMPTZ NOT NULL,
                    last_seen_at TIMESTAMPTZ NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS oauth_states (
                    state TEXT PRIMARY KEY,
                    code_verifier TEXT NOT NULL,
                    next_path TEXT NOT NULL DEFAULT '/',
                    expires_at TIMESTAMPTZ NOT NULL,
                    consumed_at TIMESTAMPTZ,
                    created_at TIMESTAMPTZ NOT NULL
                );
                """
            )
            conn.execute(
                """
                ALTER TABLE users
                    ADD COLUMN IF NOT EXISTS notify_job_finished BOOLEAN NOT NULL DEFAULT TRUE,
                    ADD COLUMN IF NOT EXISTS notify_product_updates BOOLEAN NOT NULL DEFAULT FALSE,
                    ADD COLUMN IF NOT EXISTS deactivated_at TIMESTAMPTZ;
                """
            )
            conn.execute(
                """
                ALTER TABLE auth_sessions
                    ADD COLUMN IF NOT EXISTS user_agent TEXT,
                    ADD COLUMN IF NOT EXISTS ip_address TEXT;
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_auth_identities_user_id ON auth_identities (user_id);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_id ON auth_sessions (user_id);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires_at ON auth_sessions (expires_at);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_oauth_states_expires_at ON oauth_states (expires_at);"
            )

    def clear_all(self) -> None:
        """Delete all auth records (used in isolated test suites)."""
        with self._connect() as conn:
            conn.execute("DELETE FROM oauth_states")
            conn.execute("DELETE FROM auth_sessions")
            conn.execute("DELETE FROM auth_identities")
            conn.execute("DELETE FROM users")

    @staticmethod
    def _load_providers(
        conn: psycopg.Connection[dict[str, Any]], user_id: str
    ) -> tuple[str, ...]:
        rows = conn.execute(
            "SELECT DISTINCT provider FROM auth_identities WHERE user_id = %s ORDER BY provider ASC",
            (user_id,),
        ).fetchall()
        return tuple(str(r["provider"]) for r in rows)

    @classmethod
    def _build_user(
        cls,
        conn: psycopg.Connection[dict[str, Any]],
        row: dict[str, Any],
    ) -> AuthenticatedUser:
        uid = str(row["user_id"])
        return AuthenticatedUser(
            user_id=uid,
            email=str(row["email"]),
            name=str(row["name"]),
            avatar_url=row.get("avatar_url"),
            auth_providers=cls._load_providers(conn, uid),
            notify_job_finished=row["notify_job_finished"],
            notify_product_updates=row["notify_product_updates"],
            created_at=row["created_at"].astimezone(timezone.utc).isoformat(),
            updated_at=row["updated_at"].astimezone(timezone.utc).isoformat(),
        )

    def create_email_user(
        self,
        *,
        email: str,
        name: str,
        password_hash: str,
    ) -> AuthenticatedUser:
        """Create a user and email/password identity inside one transaction."""
        clean_email = normalize_email(email)
        clean_name = name.strip()
        user_id = f"usr_{uuid.uuid4().hex[:16]}"
        identity_id = f"idn_{uuid.uuid4().hex[:16]}"
        now = _utc_now_dt()
        try:
            with self._connect() as conn:
                user_row = conn.execute(
                    """
                    INSERT INTO users (user_id, email, name, avatar_url, is_active, created_at, updated_at)
                    VALUES (%s, %s, %s, NULL, TRUE, %s, %s)
                    RETURNING *
                    """,
                    (user_id, clean_email, clean_name, now, now),
                ).fetchone()
                conn.execute(
                    """
                    INSERT INTO auth_identities (
                        identity_id, user_id, provider, provider_user_id, password_hash, email, created_at
                    )
                    VALUES (%s, %s, 'email', %s, %s, %s, %s)
                    """,
                    (identity_id, user_id, clean_email, password_hash, clean_email, now),
                )
                assert user_row is not None
                return self._build_user(conn, dict(user_row))
        except psycopg.errors.UniqueViolation as exc:
            raise EmailAlreadyExistsError(
                f"An account with email '{clean_email}' already exists."
            ) from exc

    def get_email_credentials(
        self, email: str
    ) -> tuple[AuthenticatedUser, str, bool] | None:
        """Fetch user, stored scrypt hash, and active flag for an email identity."""
        clean_email = normalize_email(email)
        if not clean_email:
            return None
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT u.*, ai.password_hash
                FROM users u
                JOIN auth_identities ai ON ai.user_id = u.user_id
                WHERE u.email = %s AND ai.provider = 'email'
                LIMIT 1
                """,
                (clean_email,),
            ).fetchone()
            if row is None or not row.get("password_hash"):
                return None
            user = self._build_user(conn, dict(row))
            return user, str(row["password_hash"]), bool(row["is_active"])

    def get_user_by_id(self, user_id: str) -> AuthenticatedUser | None:
        """Fetch an active or inactive user record by `user_id`."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE user_id = %s",
                (user_id,),
            ).fetchone()
            if row is None:
                return None
            return self._build_user(conn, dict(row))

    def update_user_profile(
        self,
        user_id: str,
        *,
        session_id: str | None = None,
        name: str | None = None,
        notify_job_finished: bool | None = None,
        notify_product_updates: bool | None = None,
    ) -> AuthenticatedUser:
        """Update the supplied profile fields for an active user."""
        with self._connect() as conn:
            self._lock_active_user(conn, user_id, session_id)
            row = conn.execute(
                """
                UPDATE users
                SET name = COALESCE(%s, name),
                    notify_job_finished = COALESCE(%s, notify_job_finished),
                    notify_product_updates = COALESCE(%s, notify_product_updates),
                    updated_at = NOW()
                WHERE user_id = %s AND is_active
                RETURNING *
                """,
                (name, notify_job_finished, notify_product_updates, user_id),
            ).fetchone()
            if row is None:
                raise UserInactiveError("An active user account is required.")
            return self._build_user(conn, row)

    @staticmethod
    def _lock_active_user(
        conn: psycopg.Connection[dict[str, Any]], user_id: str, session_id: str | None = None
    ) -> None:
        # Job billing may take an FK key-share lock while it holds the parent job.
        row = conn.execute(
            "SELECT user_id FROM users WHERE user_id = %s AND is_active FOR NO KEY UPDATE",
            (user_id,),
        ).fetchone()
        if row is None:
            raise UserInactiveError("An active user account is required.")

        if session_id is not None and conn.execute(
            """
            SELECT 1 FROM auth_sessions
            WHERE session_id = %s AND user_id = %s
              AND revoked_at IS NULL AND expires_at > clock_timestamp()
            FOR UPDATE
            """,
            (session_id, user_id),
        ).fetchone() is None:
            raise UserInactiveError("An active session is required.")

    def change_email_password(
        self,
        user_id: str,
        *,
        current_password: str,
        new_password_hash_fn: Callable[[], str],
        verify_password_fn: Callable[[str, str], bool],
        current_session_id: str | None = None,
    ) -> int:
        """Verify and rotate an email password, revoking the user's other sessions."""
        with self._connect() as conn:
            self._lock_active_user(conn, user_id, current_session_id)
            identity = conn.execute(
                """
                SELECT identity_id, password_hash
                FROM auth_identities
                WHERE user_id = %s AND provider = 'email'
                """,
                (user_id,),
            ).fetchone()
        if identity is None or not identity["password_hash"]:
            raise EmailPasswordUnavailableError("This account signs in via Google OAuth.")
        if not verify_password_fn(current_password, identity["password_hash"]):
            raise IncorrectCurrentPasswordError("Current password is incorrect.")
        replacement_hash = new_password_hash_fn()

        with self._connect() as conn:
            self._lock_active_user(conn, user_id, current_session_id)
            changed = conn.execute(
                """
                UPDATE auth_identities SET password_hash = %s
                WHERE identity_id = %s AND password_hash = %s
                """,
                (replacement_hash, identity["identity_id"], identity["password_hash"]),
            )
            if not changed.rowcount:
                raise IncorrectCurrentPasswordError("Current password is incorrect.")

            conn.execute("UPDATE users SET updated_at = NOW() WHERE user_id = %s", (user_id,))
            return self._revoke_active_sessions(conn, user_id, except_session_id=current_session_id)

    def upsert_google_user(
        self,
        *,
        provider_user_id: str,
        email: str,
        name: str,
        avatar_url: str | None,
    ) -> AuthenticatedUser:
        """Find, link, or create a user authenticated via Google OAuth."""
        clean_email = normalize_email(email)
        clean_sub = provider_user_id.strip()
        clean_name = (name or "").strip() or clean_email.split("@", 1)[0]
        clean_avatar = (avatar_url or "").strip() or None
        now = _utc_now_dt()

        with self._connect() as conn:
            existing_identity = conn.execute(
                """
                SELECT u.*
                FROM auth_identities ai
                JOIN users u ON u.user_id = ai.user_id
                WHERE ai.provider = 'google' AND ai.provider_user_id = %s
                LIMIT 1
                """,
                (clean_sub,),
            ).fetchone()
            if existing_identity is not None:
                self._lock_active_user(conn, existing_identity["user_id"])
                if clean_avatar and not existing_identity.get("avatar_url"):
                    existing_identity = conn.execute(
                        """
                        UPDATE users SET avatar_url = %s, updated_at = %s
                        WHERE user_id = %s RETURNING *
                        """,
                        (clean_avatar, now, existing_identity["user_id"]),
                    ).fetchone()
                    assert existing_identity is not None
                return self._build_user(conn, dict(existing_identity))

            existing_user = conn.execute(
                "SELECT * FROM users WHERE email = %s LIMIT 1",
                (clean_email,),
            ).fetchone()
            if existing_user is not None:
                uid = str(existing_user["user_id"])
                self._lock_active_user(conn, uid)
                conn.execute(
                    """
                    INSERT INTO auth_identities (
                        identity_id, user_id, provider, provider_user_id, password_hash, email, created_at
                    )
                    VALUES (%s, %s, 'google', %s, NULL, %s, %s)
                    ON CONFLICT (provider, provider_user_id) DO NOTHING
                    """,
                    (f"idn_{uuid.uuid4().hex[:16]}", uid, clean_sub, clean_email, now),
                )
                if clean_avatar and not existing_user.get("avatar_url"):
                    existing_user = conn.execute(
                        """
                        UPDATE users SET avatar_url = %s, updated_at = %s
                        WHERE user_id = %s RETURNING *
                        """,
                        (clean_avatar, now, uid),
                    ).fetchone()
                    assert existing_user is not None
                return self._build_user(conn, dict(existing_user))

            user_id = f"usr_{uuid.uuid4().hex[:16]}"
            created_user = conn.execute(
                """
                INSERT INTO users (user_id, email, name, avatar_url, is_active, created_at, updated_at)
                VALUES (%s, %s, %s, %s, TRUE, %s, %s)
                RETURNING *
                """,
                (user_id, clean_email, clean_name, clean_avatar, now, now),
            ).fetchone()
            conn.execute(
                """
                INSERT INTO auth_identities (
                    identity_id, user_id, provider, provider_user_id, password_hash, email, created_at
                )
                VALUES (%s, %s, 'google', %s, NULL, %s, %s)
                """,
                (f"idn_{uuid.uuid4().hex[:16]}", user_id, clean_sub, clean_email, now),
            )
            assert created_user is not None
            return self._build_user(conn, dict(created_user))

    def create_session(
        self,
        user_id: str,
        *,
        ttl_days: int = 14,
        expected_password_hash: str | None = None,
        user_agent: str | None = None,
        ip_address: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Create a session with client metadata and a SHA-256 digest of the token."""
        raw_token = secrets.token_urlsafe(32)
        token_hash = hash_session_token(raw_token)
        session_id = f"ses_{uuid.uuid4().hex[:16]}"
        now = _utc_now_dt()
        expires_at = now + timedelta(days=max(1, int(ttl_days)))
        user_agent = sanitize_session_metadata(user_agent, 512)
        ip_address = sanitize_session_metadata(ip_address, 64)
        with self._connect() as conn:
            self._lock_active_user(conn, user_id)
            if expected_password_hash is not None and conn.execute(
                """
                SELECT 1 FROM auth_identities
                WHERE user_id = %s AND provider = 'email' AND password_hash = %s
                """,
                (user_id, expected_password_hash),
            ).fetchone() is None:
                raise UserInactiveError("Email credentials have changed.")
            row = conn.execute(
                """
                INSERT INTO auth_sessions (
                    session_id, token_hash, user_id, expires_at, created_at, last_seen_at,
                    user_agent, ip_address
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (session_id, token_hash, user_id, expires_at, now, now, user_agent, ip_address),
            ).fetchone()
            assert row is not None
            return raw_token, dict(row)

    def get_active_session_user(
        self, raw_token: str, *, touch: bool = True
    ) -> tuple[dict[str, Any], AuthenticatedUser] | None:
        """Resolve an active, non-expired, non-revoked session cookie token."""
        clean = (raw_token or "").strip()
        if not clean:
            return None
        token_hash = hash_session_token(clean)
        now = _utc_now_dt()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    s.session_id,
                    s.token_hash,
                    s.user_id,
                    s.expires_at,
                    s.revoked_at,
                    s.created_at AS session_created_at,
                    s.last_seen_at,
                    s.user_agent,
                    s.ip_address,
                    u.email,
                    u.name,
                    u.avatar_url,
                    u.notify_job_finished,
                    u.notify_product_updates,
                    u.created_at,
                    u.updated_at
                FROM auth_sessions s
                JOIN users u ON u.user_id = s.user_id
                WHERE s.token_hash = %s
                  AND s.revoked_at IS NULL
                  AND s.expires_at > %s
                  AND u.is_active = TRUE
                LIMIT 1
                """,
                (token_hash, now),
            ).fetchone()
            if row is None:
                return None
            if touch:
                conn.execute(
                    "UPDATE auth_sessions SET last_seen_at = %s WHERE session_id = %s",
                    (now, row["session_id"]),
                )
            session_dict = {
                "session_id": row["session_id"],
                "token_hash": row["token_hash"],
                "user_id": row["user_id"],
                "expires_at": row["expires_at"],
                "revoked_at": row["revoked_at"],
                "created_at": row["session_created_at"],
                "last_seen_at": now if touch else row["last_seen_at"],
                "user_agent": row["user_agent"],
                "ip_address": row["ip_address"],
            }
            user = self._build_user(conn, dict(row))
            return session_dict, user

    def list_active_sessions(
        self, user_id: str, *, current_session_id: str | None = None
    ) -> list[dict[str, Any]]:
        """List active sessions with client metadata safe for API serialization."""
        with self._connect() as conn:
            return conn.execute(
                """
                SELECT session_id, created_at, last_seen_at, expires_at, user_agent, ip_address,
                       session_id IS NOT DISTINCT FROM %s AS is_current
                FROM auth_sessions
                WHERE user_id = %s AND revoked_at IS NULL AND expires_at > NOW()
                ORDER BY last_seen_at DESC, created_at DESC
                """,
                (current_session_id, user_id),
            ).fetchall()

    def revoke_session_by_id(
        self, user_id: str, session_id: str, *, current_session_id: str | None = None
    ) -> bool:
        """Revoke an active session owned by the user."""
        with self._connect() as conn:
            self._lock_active_user(conn, user_id, current_session_id)
            cur = conn.execute(
                """
                UPDATE auth_sessions SET revoked_at = NOW()
                WHERE user_id = %s AND session_id = %s
                  AND revoked_at IS NULL AND expires_at > NOW()
                """,
                (user_id, session_id),
            )
            return cur.rowcount > 0

    @staticmethod
    def _revoke_active_sessions(
        conn: psycopg.Connection[dict[str, Any]],
        user_id: str,
        *,
        except_session_id: str | None = None,
    ) -> int:
        cur = conn.execute(
            """
            UPDATE auth_sessions SET revoked_at = NOW()
            WHERE user_id = %s AND revoked_at IS NULL AND expires_at > NOW()
              AND session_id IS DISTINCT FROM %s
            """,
            (user_id, except_session_id),
        )
        return cur.rowcount

    def revoke_all_sessions(self, user_id: str, *, current_session_id: str | None = None) -> int:
        """Revoke the user's active sessions in a single transaction."""
        with self._connect() as conn:
            self._lock_active_user(conn, user_id, current_session_id)
            return self._revoke_active_sessions(conn, user_id)

    def erase_account(
        self, jobs: JobRepository, user_id: str, session_id: str, *,
        is_live: Callable[[str], bool], cleanup_location: str, r2: bool,
    ) -> list[str]:
        """Erase the account and commit its job media inventory in one transaction."""
        with self._connect() as conn:
            self._lock_active_user(conn, user_id, session_id)
            job_ids = jobs.erase_owned_jobs(
                conn, user_id, is_live=is_live, cleanup_location=cleanup_location, r2=r2
            )
            conn.execute("DELETE FROM users WHERE user_id = %s", (user_id,))
            return job_ids

    def revoke_session_by_token(self, raw_token: str) -> bool:
        """Revoke an active session matching `raw_token`."""
        clean = (raw_token or "").strip()
        if not clean:
            return False
        token_hash = hash_session_token(clean)
        now = _utc_now_dt()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE auth_sessions
                SET revoked_at = %s
                WHERE token_hash = %s AND revoked_at IS NULL
                """,
                (now, token_hash),
            )
            return (cur.rowcount or 0) > 0

    def create_oauth_state(
        self,
        *,
        code_verifier: str,
        next_path: str,
        ttl_seconds: int = 600,
    ) -> str:
        """Persist a short-lived single-use OAuth PKCE state record."""
        state = secrets.token_urlsafe(32)
        now = _utc_now_dt()
        expires_at = now + timedelta(seconds=max(1, int(ttl_seconds)))
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO oauth_states (state, code_verifier, next_path, expires_at, consumed_at, created_at)
                VALUES (%s, %s, %s, %s, NULL, %s)
                """,
                (state, code_verifier, next_path, expires_at, now),
            )
        return state

    def consume_oauth_state(self, state: str) -> dict[str, Any] | None:
        """Atomically consume an unconsumed, non-expired OAuth PKCE state."""
        clean = (state or "").strip()
        if not clean:
            return None
        now = _utc_now_dt()
        with self._connect() as conn:
            row = conn.execute(
                """
                UPDATE oauth_states
                SET consumed_at = %s
                WHERE state = %s
                  AND consumed_at IS NULL
                  AND expires_at > %s
                RETURNING *
                """,
                (now, clean, now),
            ).fetchone()
            return dict(row) if row is not None else None
