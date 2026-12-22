"""Transactional PostgreSQL credit accounts and append-only ledger."""

from dataclasses import dataclass
from functools import partial
from typing import Any, Callable, ContextManager
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from app.platform.identity.passwords import normalize_email
from app.platform.billing.errors import InsufficientCreditsError
from app.platform.config import DEFAULT_POSTGRES_URL

Connection = psycopg.Connection[dict[str, Any]]


@dataclass(frozen=True)
class Charge:
    amount: int
    reason: str
    idempotency_key: str
    job_id: str | None = None
    clip_id: str | None = None


class BillingStore:
    def __init__(
        self,
        database_url: str = DEFAULT_POSTGRES_URL,
        *,
        connect: Callable[[], ContextManager[Connection]] | None = None,
    ) -> None:
        self._connect = connect or partial(psycopg.connect, database_url, row_factory=dict_row)
        self.init_db()

    def init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS credit_accounts (
                    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
                    balance BIGINT NOT NULL DEFAULT 0 CHECK (balance >= 0),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS credit_ledger (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES credit_accounts(user_id) ON DELETE CASCADE,
                    entry_type TEXT NOT NULL CHECK (entry_type IN ('grant', 'charge', 'refund')),
                    amount BIGINT NOT NULL CHECK (
                        (entry_type = 'charge' AND amount < 0)
                        OR (entry_type IN ('grant', 'refund') AND amount > 0)
                    ),
                    balance_after BIGINT NOT NULL CHECK (balance_after >= 0),
                    reason TEXT NOT NULL,
                    job_id TEXT,
                    clip_id TEXT,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_credit_ledger_user_id ON credit_ledger (user_id, id DESC)"
            )

    @staticmethod
    def _ensure_account(conn: Connection, user_id: str) -> None:
        conn.execute(
            "INSERT INTO credit_accounts (user_id) VALUES (%s) ON CONFLICT DO NOTHING",
            (user_id,),
        )

    @staticmethod
    def _lock_owner(conn: Connection, user_id: str, session_id: str | None = None) -> None:
        from app.platform.identity.store import AuthRepository

        AuthRepository._lock_active_user(conn, user_id, session_id)

    def get_balance(self, user_id: str, *, session_id: str | None = None) -> int:
        with self._connect() as conn:
            self._lock_owner(conn, user_id, session_id)
            self._ensure_account(conn, user_id)
            row = conn.execute(
                "SELECT balance FROM credit_accounts WHERE user_id = %s", (user_id,)
            ).fetchone()
            assert row is not None
            return row["balance"]

    def _lock_account(self, conn: Connection, user_id: str) -> None:
        self._ensure_account(conn, user_id)
        conn.execute("SELECT 1 FROM credit_accounts WHERE user_id = %s FOR UPDATE", (user_id,))

    @staticmethod
    def _positive_amount(amount: int) -> None:
        if type(amount) is not int or amount <= 0:
            raise ValueError("Credit amount must be a positive integer")

    @staticmethod
    def get_entry(conn: Connection, user_id: str, key: str) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT * FROM credit_ledger WHERE idempotency_key = %s", (key,)
        ).fetchone()
        if row is not None and row["user_id"] != user_id:
            raise ValueError("Idempotency key belongs to another credit account")
        return row

    @staticmethod
    def _insert_entry(
        conn: Connection, user_id: str, entry_type: str, entry: Charge, balance_after: int
    ) -> dict[str, Any]:
        row = conn.execute(
            """
            INSERT INTO credit_ledger (
                user_id, entry_type, amount, balance_after, reason, job_id, clip_id, idempotency_key
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *
            """,
            (user_id, entry_type, entry.amount, balance_after, entry.reason,
             entry.job_id, entry.clip_id, entry.idempotency_key),
        ).fetchone()
        assert row is not None
        return row

    def debit(
        self, user_id: str, amount: int, *, reason: str, idempotency_key: str,
        job_id: str | None = None, clip_id: str | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            self._lock_owner(conn, user_id)
            return self.debit_many(
                conn, user_id, [Charge(amount, reason, idempotency_key, job_id, clip_id)]
            )[0]

    def debit_many(
        self, conn: Connection, user_id: str, charges: list[Charge]
    ) -> list[dict[str, Any]]:
        """Debit all new entries together inside the caller's transaction."""
        if not charges:
            return []
        self._lock_account(conn, user_id)
        entries: dict[str, dict[str, Any]] = {}
        pending: dict[str, Charge] = {}
        for charge in charges:
            key = charge.idempotency_key
            if key in entries or key in pending:
                continue
            original = self.get_entry(conn, user_id, key)
            if original is not None:
                entries[key] = original
            else:
                self._positive_amount(charge.amount)
                pending[key] = charge

        if pending:
            total = sum(charge.amount for charge in pending.values())
            updated = conn.execute(
                """
                UPDATE credit_accounts SET balance = balance - %s, updated_at = NOW()
                WHERE user_id = %s AND balance >= %s RETURNING balance
                """,
                (total, user_id, total),
            ).fetchone()
            if updated is None:
                raise InsufficientCreditsError()
            balance = updated["balance"] + total
            for key, charge in pending.items():
                balance -= charge.amount
                entries[key] = self._insert_entry(
                    conn, user_id, "charge",
                    Charge(-charge.amount, charge.reason, key, charge.job_id, charge.clip_id),
                    balance,
                )
        return [entries[charge.idempotency_key] for charge in charges]

    def _credit_in_tx(
        self, conn: Connection, user_id: str, entry_type: str, entry: Charge
    ) -> dict[str, Any]:
        self._lock_account(conn, user_id)
        original = self.get_entry(conn, user_id, entry.idempotency_key)
        if original is not None:
            return original
        self._positive_amount(entry.amount)
        updated = conn.execute(
            """
            UPDATE credit_accounts SET balance = balance + %s, updated_at = NOW()
            WHERE user_id = %s RETURNING balance
            """,
            (entry.amount, user_id),
        ).fetchone()
        assert updated is not None
        return self._insert_entry(conn, user_id, entry_type, entry, updated["balance"])

    def grant(
        self, user_id: str, amount: int, *, reason: str, idempotency_key: str
    ) -> dict[str, Any]:
        with self._connect() as conn:
            self._lock_owner(conn, user_id)
            return self._credit_in_tx(conn, user_id, "grant", Charge(amount, reason, idempotency_key))

    def grant_by_email(self, email: str, amount: int, reason: str) -> dict[str, Any]:
        with self._connect() as conn:
            user = conn.execute(
                "SELECT user_id FROM users WHERE email = %s AND is_active FOR NO KEY UPDATE", (normalize_email(email),)
            ).fetchone()
            if user is None:
                raise ValueError("Unknown user email")
            return self._credit_in_tx(
                conn, user["user_id"], "grant", Charge(amount, reason, f"grant:{uuid4().hex}")
            )

    def refund(self, user_id: str, charge_key: str) -> dict[str, Any]:
        with self._connect() as conn:
            self._lock_owner(conn, user_id)
            return self.refund_in_tx(conn, user_id, charge_key)

    def refund_in_tx(self, conn: Connection, user_id: str, charge_key: str) -> dict[str, Any]:
        self._lock_account(conn, user_id)
        charge = self.get_entry(conn, user_id, charge_key)
        if charge is None or charge["entry_type"] != "charge":
            raise ValueError("Refund requires an existing charge")
        return self._credit_in_tx(
            conn, user_id, "refund",
            Charge(-charge["amount"], f"{charge['reason']}_refund", f"refund:{charge_key}",
                   charge["job_id"], charge["clip_id"]),
        )

    def list_ledger(
        self, user_id: str, *, limit: int, cursor: int | None = None, session_id: str | None = None
    ) -> tuple[list[dict[str, Any]], int | None]:
        if not 1 <= limit <= 100:
            raise ValueError("Ledger page size must be between 1 and 100")
        with self._connect() as conn:
            self._lock_owner(conn, user_id, session_id)
            self._ensure_account(conn, user_id)
            rows = conn.execute(
                """
                SELECT id, entry_type, amount, balance_after, reason, job_id, clip_id, created_at
                FROM credit_ledger
                WHERE user_id = %s AND (%s::bigint IS NULL OR id < %s)
                ORDER BY id DESC LIMIT %s
                """,
                (user_id, cursor, cursor, limit + 1),
            ).fetchall()
        return rows[:limit], rows[limit - 1]["id"] if len(rows) > limit else None
