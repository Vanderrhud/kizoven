"""Pytest-only speedups that keep production security and schema migrations 100% intact.

1. Uses a lighter scrypt cost (`SCRYPT_N = 1024`) for integration tests while keeping
   production `SCRYPT_N = 16384` intact for tests that verify password hashing itself.
2. Disables synchronous WAL disk flush (`synchronous_commit = off`) strictly on
   connections to the disposable `autoclipper_test` database so ACID semantics and
   schema `init_db()` migrations run identically without per-commit EBS fsync overhead.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import pytest

import app.platform.identity.passwords as auth_passwords
from app.platform.work.postgres import PostgresConnectionPool


def _is_disposable_test_db(dsn: str) -> bool:
    try:
        db_name = urlparse(str(dsn or "")).path.lstrip("/")
    except Exception:
        return False
    return db_name == "autoclipper_test" or db_name.startswith("autoclipper_test_")


@pytest.fixture(scope="session", autouse=True)
def _fast_disposable_postgres_session() -> Any:
    """Apply test-DB-only `synchronous_commit = off` on disposable `autoclipper_test` connections."""
    orig_open_conn = PostgresConnectionPool._open_conn

    def _fast_open_conn(self: PostgresConnectionPool) -> Any:
        conn = orig_open_conn(self)
        if _is_disposable_test_db(self.dsn):
            conn.execute("SET synchronous_commit = off")
            conn.commit()
        return conn

    PostgresConnectionPool._open_conn = _fast_open_conn  # type: ignore[method-assign]
    try:
        yield
    finally:
        PostgresConnectionPool._open_conn = orig_open_conn  # type: ignore[method-assign]


@pytest.fixture(autouse=True)
def _fast_test_scrypt(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use faster scrypt cost for non-hashing tests while preserving real cost for scrypt tests."""
    if "scrypt" in request.node.name.lower():
        return
    monkeypatch.setattr(auth_passwords, "SCRYPT_N", 1024)
