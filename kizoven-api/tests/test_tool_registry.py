"""Unit tests for tool registration and transactional erasure hooks."""

from unittest.mock import Mock, sentinel

import pytest
from fastapi import APIRouter

from app.platform.config import Settings
from app.platform.work.registry import Tool, ToolRegistry, UserDataLockedError


@pytest.fixture
def registry():
    return ToolRegistry(Settings(_env_file=None))


def _tool(name, rates):
    tool = Mock(spec=Tool)
    tool.name = name
    tool.routers.return_value = (APIRouter(),)
    tool.rates.return_value = rates
    tool.erase_user_data.return_value = [name]
    return tool


def test_registry_merges_routers_and_rates_in_registration_order(registry):
    first = _tool("first", {"analysis": 7})
    second = _tool("second", {"render": {"720p": 3}})
    registry.register(first)
    registry.register(second)

    settings = Settings(_env_file=None)
    assert registry.routers() == [*first.routers.return_value, *second.routers.return_value]
    assert registry.rates(settings) == {"analysis": 7, "render": {"720p": 3}}
    first.rates.assert_called_with(settings)
    second.rates.assert_called_with(settings)


def test_registry_rejects_duplicate_name_and_keeps_first_tool(registry):
    first = _tool("first", {"analysis": 7})
    registry.register(first)
    with pytest.raises(ValueError, match="first"):
        registry.register(_tool("first", {"render": 3}))

    assert registry.routers() == list(first.routers.return_value)
    assert registry.rates(Settings(_env_file=None)) == {"analysis": 7}


def test_registry_rejects_duplicate_top_level_rate_key_atomically(registry):
    first = _tool("first", {"render": {"720p": 3}})
    registry.register(first)
    with pytest.raises(ValueError, match="render"):
        registry.register(_tool("second", {"analysis": 7, "render": {"1080p": 4}}))

    second = _tool("second", {"analysis": 8})
    registry.register(second)
    assert registry.routers() == [*first.routers.return_value, *second.routers.return_value]
    assert registry.rates(Settings(_env_file=None)) == {"render": {"720p": 3}, "analysis": 8}


def test_registry_erases_in_order_and_collects_identifiers(registry):
    first = _tool("first", {})
    first.erase_user_data.return_value = ("id-1", "id-2")
    second = _tool("second", {})
    second.erase_user_data.return_value = ["id-3"]
    calls = Mock()
    calls.attach_mock(first.erase_user_data, "first")
    calls.attach_mock(second.erase_user_data, "second")
    registry.register(first)
    registry.register(second)

    assert registry.erase_user_data(sentinel.connection, "user") == ["id-1", "id-2", "id-3"]
    assert [call[0] for call in calls.mock_calls] == ["first", "second"]
    first.erase_user_data.assert_called_once_with(sentinel.connection, "user")
    second.erase_user_data.assert_called_once_with(sentinel.connection, "user")


@pytest.mark.parametrize("error", [UserDataLockedError("active work"), RuntimeError("failed")])
def test_registry_propagates_erasure_errors_and_stops(registry, error):
    first = _tool("first", {})
    first.erase_user_data.side_effect = error
    second = _tool("second", {})
    registry.register(first)
    registry.register(second)

    with pytest.raises(type(error)) as caught:
        registry.erase_user_data(sentinel.connection, "user")
    assert caught.value is error
    second.erase_user_data.assert_not_called()
