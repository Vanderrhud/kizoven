"""FastAPI authentication dependencies and cookie CSRF Origin/Referer guard."""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from app.auth.store import AuthenticatedUser, AuthRepository
from app.config import Settings

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _get_settings_from_request(request: Request) -> Settings | None:
    return getattr(request.app.state, "settings", None)


def _get_auth_repo(request: Request) -> AuthRepository:
    return request.app.state.auth_repo


def _normalize_origin(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().rstrip("/")
    if not cleaned or cleaned == "*" or cleaned.lower() == "null":
        return None
    parsed = urlsplit(cleaned)
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}".lower()


def _allowed_csrf_origins(request: Request) -> set[str]:
    allowed: set[str] = set()
    cfg = _get_settings_from_request(request)
    if cfg is not None:
        for entry in str(getattr(cfg, "cors_allow_origins", "") or "").split(","):
            norm = _normalize_origin(entry)
            if norm is not None:
                allowed.add(norm)
        app_origin = _normalize_origin(getattr(cfg, "auth_app_base_url", ""))
        if app_origin is not None:
            allowed.add(app_origin)

    if request.url.scheme and request.url.netloc:
        allowed.add(f"{request.url.scheme}://{request.url.netloc}".lower())
    return allowed


def enforce_cookie_csrf_origin(request: Request) -> None:
    """Reject cross-origin mutating requests authenticated via session cookie."""
    if request.method.upper() not in _MUTATING_METHODS:
        return

    cfg = _get_settings_from_request(request)
    cookie_name = getattr(cfg, "auth_cookie_name", "kizoven_session") if cfg else "kizoven_session"
    if cookie_name not in request.cookies:
        return

    allowed = _allowed_csrf_origins(request)
    if "origin" in request.headers:
        origin = _normalize_origin(request.headers.get("origin"))
        if origin is None or origin not in allowed:
            raise HTTPException(
                status_code=403,
                detail="Cross-origin request rejected by CSRF origin check.",
            )
        return

    if "referer" in request.headers:
        referer_origin = _normalize_origin(request.headers.get("referer"))
        if referer_origin is None or referer_origin not in allowed:
            raise HTTPException(
                status_code=403,
                detail="Cross-origin request rejected by CSRF referer check.",
            )


def get_optional_user(request: Request) -> AuthenticatedUser | None:
    """Resolve authenticated user from session cookie if valid, else return None."""
    cfg = _get_settings_from_request(request)
    cookie_name = getattr(cfg, "auth_cookie_name", "kizoven_session") if cfg else "kizoven_session"
    raw_token = request.cookies.get(cookie_name)
    if not raw_token:
        return None
    auth_repo = _get_auth_repo(request)
    result = auth_repo.get_active_session_user(raw_token, touch=True)
    if result is None:
        return None
    _session, user = result
    return user


def get_current_user(request: Request) -> AuthenticatedUser:
    """Require an active authenticated session and validate cookie CSRF origin on mutations."""
    user = get_optional_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    enforce_cookie_csrf_origin(request)
    return user
