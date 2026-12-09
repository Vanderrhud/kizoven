"""PostgreSQL persistence for users, auth identities, opaque sessions, and OAuth PKCE states."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import psycopg

from app.auth.passwords import normalize_email
from app.config import DEFAULT_POSTGRES_URL
from app.storage.db import _PostgresConnectionPool


class EmailAlreadyExistsError(RuntimeError):
    """Raised when registering an email address that already exists."""


class UserInactiveError(RuntimeError):
    """Raised when attempting to authenticate a deactivated user."""


@dataclass(frozen=True)
class AuthenticatedUser:
    """Verified user identity safe for API serialization and request context."""

    user_id: str
    email: str
    name: str
    avatar_url: str | None
    auth_providers: tuple[str, ...]

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize public profile fields without exposing credentials."""
        return {
            "user_id": self.user_id,
            "email": self.email,
            "name": self.name,
            "avatar_url": self.avatar_url,
            "auth_providers": list(self.auth_providers),
        }


def hash_session_token(raw_token: str) -> str:
    """Compute SHA-256 hex digest of an opaque session token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _utc_now_dt() -> datetime:
    return datetime.now(timezone.utc)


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
        """Create auth tables and indexes idempotently."""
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
                if not bool(existing_identity["is_active"]):
                    raise UserInactiveError("User account is disabled.")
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
                if not bool(existing_user["is_active"]):
                    raise UserInactiveError("User account is disabled.")
                uid = str(existing_user["user_id"])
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
        self, user_id: str, *, ttl_days: int = 14
    ) -> tuple[str, dict[str, Any]]:
        """Create a persisted session storing only the SHA-256 token digest."""
        raw_token = secrets.token_urlsafe(32)
        token_hash = hash_session_token(raw_token)
        session_id = f"ses_{uuid.uuid4().hex[:16]}"
        now = _utc_now_dt()
        expires_at = now + timedelta(days=max(1, int(ttl_days)))
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO auth_sessions (
                    session_id, token_hash, user_id, expires_at, revoked_at, created_at, last_seen_at
                )
                VALUES (%s, %s, %s, %s, NULL, %s, %s)
                RETURNING *
                """,
                (session_id, token_hash, user_id, expires_at, now, now),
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
                    u.email,
                    u.name,
                    u.avatar_url,
                    u.is_active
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
            }
            user = self._build_user(conn, dict(row))
            return session_dict, user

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
