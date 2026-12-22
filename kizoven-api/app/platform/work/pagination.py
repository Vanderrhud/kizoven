"""Opaque pagination cursors with listing-specific fields and scope."""

import base64
import json
from collections.abc import Mapping
from typing import Any


class InvalidCursorError(ValueError):
    """The cursor is malformed or belongs to a different listing."""


class CursorCodec:
    def __init__(self, kinds: Mapping[str, tuple[str, ...]]) -> None:
        self._kinds = dict(kinds)

    def _validate(self, payload: Any, expected_kind: str) -> None:
        if (
            not isinstance(payload, dict)
            or type(payload.get("v")) is not int
            or payload["v"] != 1
            or expected_kind not in self._kinds
            or payload.get("kind") != expected_kind
        ):
            raise InvalidCursorError("Invalid pagination cursor.")

        for field in self._kinds[expected_kind]:
            value = payload.get(field)
            if not isinstance(value, str) or not value or "\x00" in value:
                raise InvalidCursorError("Invalid pagination cursor.")
            try:
                value.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise InvalidCursorError("Invalid pagination cursor.") from exc

    def encode(self, kind: str, **fields: str | None) -> str:
        payload = {"v": 1, "kind": kind}
        payload.update({field: fields.get(field) for field in self._kinds.get(kind, ())})
        self._validate(payload, kind)
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    def decode(
        self, token: str, expected_kind: str, scope: Mapping[str, str | None] | None = None
    ) -> dict[str, Any]:
        if not isinstance(token, str) or not token:
            raise InvalidCursorError("Invalid pagination cursor.")
        try:
            raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != token:
                raise ValueError("Non-canonical cursor encoding.")
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise InvalidCursorError("Invalid pagination cursor.") from exc
        self._validate(payload, expected_kind)
        if scope is not None and any(payload.get(field) != value for field, value in scope.items()):
            raise InvalidCursorError("Invalid pagination cursor.")
        return payload
