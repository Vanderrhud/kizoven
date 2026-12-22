"""Shared PostgreSQL notification listener."""

from __future__ import annotations

import asyncio
import re
import threading
from collections.abc import Callable
from contextlib import contextmanager
from typing import Iterator
from weakref import WeakValueDictionary

import psycopg


class PostgresNotificationHub:
    """Share one dedicated LISTEN connection among active waiters for this database."""

    _hubs: WeakValueDictionary[
        tuple[str, tuple[str, ...], Callable[[str, str], str]], PostgresNotificationHub
    ] = WeakValueDictionary()
    _hubs_lock = threading.Lock()

    @classmethod
    def for_database(
        cls, dsn: str, *, channels: tuple[str, ...], payload_key: Callable[[str, str], str]
    ) -> PostgresNotificationHub:
        key = (dsn, channels, payload_key)
        with cls._hubs_lock:
            hub = cls._hubs.get(key)
            if hub is None:
                hub = cls(dsn, channels=channels, payload_key=payload_key)
                cls._hubs[key] = hub
            return hub

    def __init__(
        self, dsn: str, *, channels: tuple[str, ...], payload_key: Callable[[str, str], str]
    ) -> None:
        if any(not re.fullmatch(r"[a-z_][a-z0-9_]*", channel) for channel in channels):
            raise ValueError("Notification channels must be unquoted PostgreSQL identifiers.")
        self._dsn = dsn
        self._channels = channels
        self._payload_key = payload_key
        self._condition = threading.Condition()
        self._waiters: dict[asyncio.Event, tuple[asyncio.AbstractEventLoop, str, str | None]] = {}
        self._thread: threading.Thread | None = None

    @contextmanager
    def watch(self, channel: str, job_id: str | None = None) -> Iterator[asyncio.Event]:
        wake = asyncio.Event()
        with self._condition:
            self._waiters[wake] = (asyncio.get_running_loop(), channel, job_id)
            if self._thread is None:
                self._thread = threading.Thread(target=self._listen, daemon=True)
                self._thread.start()
        try:
            yield wake
        finally:
            with self._condition:
                self._waiters.pop(wake)
                self._condition.notify_all()

    def _wake(self, channel: str | None = None, job_id: str | None = None) -> None:
        with self._condition:
            for wake, (loop, watched_channel, watched_job) in self._waiters.items():
                if channel is not None and (
                    watched_channel != channel or (watched_job is not None and watched_job != job_id)
                ):
                    continue
                try:
                    loop.call_soon_threadsafe(wake.set)
                except RuntimeError:
                    # The request's event loop may have closed during shutdown.
                    pass

    def _listen(self) -> None:
        while True:
            with self._condition:
                if not self._waiters:
                    self._thread = None
                    return
            try:
                with psycopg.connect(self._dsn, autocommit=True, connect_timeout=3) as conn:
                    for channel in self._channels:
                        conn.execute(f"LISTEN {channel}")
                    # Recheck committed data after connecting or reconnecting.
                    self._wake()
                    while True:
                        with self._condition:
                            if not self._waiters:
                                break
                        for notice in conn.notifies(timeout=0.5):
                            self._wake(notice.channel, self._payload_key(notice.channel, notice.payload))
            except psycopg.Error:
                # Consumers poll independently while LISTEN is unavailable.
                with self._condition:
                    if self._waiters:
                        self._condition.wait(timeout=0.5)
