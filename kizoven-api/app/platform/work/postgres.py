"""Thread-safe PostgreSQL connection pooling."""

from __future__ import annotations

import queue
import threading
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row


class PostgresConnectionPool:
    """Thread-safe PostgreSQL connection pool bounded by `[min_size, max_size]`."""

    def __init__(self, dsn: str, *, min_size: int = 1, max_size: int = 10) -> None:
        self.dsn = dsn
        self.min_size = max(1, int(min_size))
        self.max_size = max(self.min_size, int(max_size))
        self._idle: queue.LifoQueue[psycopg.Connection[dict[str, Any]]] = queue.LifoQueue()
        self._slots = threading.BoundedSemaphore(self.max_size)
        self._closed = False
        self._lock = threading.Lock()
        self._native_pool: Any | None = None

        try:
            from psycopg_pool import ConnectionPool  # type: ignore

            self._native_pool = ConnectionPool(
                conninfo=self.dsn,
                min_size=self.min_size,
                max_size=self.max_size,
                kwargs={"row_factory": dict_row},
            )
        except ImportError:
            self._native_pool = None

    def _open_conn(self) -> psycopg.Connection[dict[str, Any]]:
        return psycopg.connect(self.dsn, row_factory=dict_row)

    @staticmethod
    def _is_usable(conn: psycopg.Connection[dict[str, Any]]) -> bool:
        return not (getattr(conn, "closed", False) or getattr(conn, "broken", False))

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection[dict[str, Any]]]:
        if self._native_pool is not None:
            with self._native_pool.connection() as conn:
                try:
                    yield conn
                    if self._is_usable(conn):
                        conn.commit()
                except BaseException:
                    if self._is_usable(conn):
                        try:
                            conn.rollback()
                        except Exception:
                            pass
                    raise
            return

        self._slots.acquire()
        conn: psycopg.Connection[dict[str, Any]] | None = None
        discard = False
        try:
            while not self._idle.empty():
                candidate = self._idle.get_nowait()
                if self._is_usable(candidate):
                    conn = candidate
                    break
                try:
                    candidate.close()
                except Exception:
                    pass

            if conn is None:
                conn = self._open_conn()

            try:
                yield conn
                if self._is_usable(conn):
                    conn.commit()
            except BaseException:
                if self._is_usable(conn):
                    try:
                        conn.rollback()
                    except Exception:
                        discard = True
                else:
                    discard = True
                raise
        except BaseException:
            if conn is not None and (discard or self._closed or not self._is_usable(conn)):
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None
            raise
        finally:
            if conn is not None:
                if not discard and not self._closed and self._is_usable(conn):
                    self._idle.put(conn)
                else:
                    try:
                        conn.close()
                    except Exception:
                        pass
            self._slots.release()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._native_pool is not None:
                self._native_pool.close()
                return
            while not self._idle.empty():
                try:
                    conn = self._idle.get_nowait()
                    conn.close()
                except Exception:
                    pass
