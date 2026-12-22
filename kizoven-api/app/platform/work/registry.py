"""Registration and shared hooks for Kizoven tools."""

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from fastapi import APIRouter

from app.platform.billing.store import Connection
from app.platform.config import Settings


class UserDataLockedError(RuntimeError):
    """A tool has active work that prevents user-data erasure."""


class Tool(Protocol):
    """Tool hooks required by the platform, with optional startup and shutdown hooks."""

    @property
    def name(self) -> str: ...

    def routers(self) -> Sequence[APIRouter]: ...

    def rates(self, settings: Settings) -> Mapping[str, Any]: ...

    def erase_user_data(self, conn: Connection, user_id: str) -> Sequence[str]: ...


@runtime_checkable
class ToolStartup(Protocol):
    def startup(self) -> None: ...


@runtime_checkable
class ToolShutdown(Protocol):
    def shutdown(self) -> None: ...


class ToolRegistry:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._tools: dict[str, Tool] = {}
        self._rate_keys: set[str] = set()

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        rate_keys = set(tool.rates(self._settings))
        duplicates = self._rate_keys & rate_keys
        if duplicates:
            raise ValueError(f"Rate keys already registered: {', '.join(sorted(duplicates))}")
        self._tools[tool.name] = tool
        self._rate_keys.update(rate_keys)

    def routers(self) -> list[APIRouter]:
        return [router for tool in self._tools.values() for router in tool.routers()]

    def rates(self, settings: Settings) -> dict[str, Any]:
        rates: dict[str, Any] = {}
        for tool in self._tools.values():
            rates.update(tool.rates(settings))
        return rates

    def erase_user_data(self, conn: Connection, user_id: str) -> list[str]:
        identifiers: list[str] = []
        for tool in self._tools.values():
            identifiers.extend(tool.erase_user_data(conn, user_id))
        return identifiers
