"""FastAPI routes for first-party Email + Password and Google OAuth (PKCE) authentication."""

from __future__ import annotations

import hmac
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, field_validator

from app.platform.identity.dependencies import (
    enforce_cookie_csrf_origin,
    get_current_user,
    get_session_client_metadata,
)
from app.platform.identity.google import (
    GoogleOAuthError,
    build_google_authorize_url,
    exchange_code_for_userinfo,
    generate_pkce_pair,
    is_google_oauth_configured,
    resolve_google_redirect_uri,
    sanitize_next_path,
)
from app.platform.identity.passwords import (
    DUMMY_PASSWORD_HASH,
    hash_password,
    normalize_email,
    validate_email,
    validate_password,
    verify_password,
)
from app.platform.identity.store import (
    AuthenticatedUser,
    AuthRepository,
    EmailAlreadyExistsError,
    UserInactiveError,
)
from app.platform.config import Settings, get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])
OAUTH_STATE_COOKIE = "kizoven_oauth_state"


class SignupRequest(BaseModel):
    """Payload for POST /api/auth/signup."""

    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=1024)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Name must be at least 2 characters.")
        return cleaned

    @field_validator("email")
    @classmethod
    def clean_email(cls, value: str) -> str:
        return validate_email(value)

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return validate_password(value)


class LoginRequest(BaseModel):
    """Payload for POST /api/auth/login."""

    email: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=1024)

    @field_validator("email")
    @classmethod
    def clean_email(cls, value: str) -> str:
        cleaned = normalize_email(value)
        if not cleaned:
            raise ValueError("Email must not be empty.")
        return cleaned


def _get_settings(request: Request) -> Settings:
    return getattr(request.app.state, "settings", None) or get_settings()


def _get_auth_repo(request: Request) -> AuthRepository:
    return request.app.state.auth_repo


def _cookie_domain(cfg: Settings) -> str | None:
    domain = cfg.auth_cookie_domain.strip()
    return domain or None


def _set_auth_cookies(response: Response, cfg: Settings, raw_token: str) -> None:
    max_age = max(1, int(cfg.auth_session_ttl_days)) * 86400
    domain = _cookie_domain(cfg)
    secure = bool(cfg.auth_cookie_secure)
    samesite = cfg.auth_cookie_samesite

    response.set_cookie(
        key=cfg.auth_cookie_name,
        value=raw_token,
        max_age=max_age,
        httponly=True,
        secure=secure,
        samesite=samesite,
        path="/",
        domain=domain,
    )
    response.set_cookie(
        key=cfg.auth_hint_cookie_name,
        value="1",
        max_age=max_age,
        httponly=False,
        secure=secure,
        samesite=samesite,
        path="/",
        domain=domain,
    )


def _clear_auth_cookies(response: Response, cfg: Settings) -> None:
    domain = _cookie_domain(cfg)
    secure = bool(cfg.auth_cookie_secure)
    samesite = cfg.auth_cookie_samesite

    response.delete_cookie(
        key=cfg.auth_cookie_name,
        path="/",
        domain=domain,
        secure=secure,
        httponly=True,
        samesite=samesite,
    )
    response.delete_cookie(
        key=cfg.auth_hint_cookie_name,
        path="/",
        domain=domain,
        secure=secure,
        httponly=False,
        samesite=samesite,
    )


def _clear_oauth_state_cookie(response: Response, cfg: Settings) -> None:
    response.delete_cookie(
        key=OAUTH_STATE_COOKIE,
        path="/",
        secure=cfg.auth_cookie_secure,
        httponly=True,
        samesite="lax",
    )


def _callback_error_redirect(
    cfg: Settings, error_code: str, *, next_path: str = "/"
) -> RedirectResponse:
    base = cfg.auth_app_base_url.rstrip("/")
    params: dict[str, str] = {"error": error_code}
    if next_path and next_path != "/":
        params["next"] = next_path
    response = RedirectResponse(
        url=f"{base}/auth/callback?{urlencode(params)}",
        status_code=status.HTTP_302_FOUND,
    )
    _clear_oauth_state_cookie(response, cfg)
    return response


@router.get("/providers")
def list_auth_providers(request: Request) -> dict[str, bool]:
    """Advertise enabled authentication methods."""
    cfg = _get_settings(request)
    return {
        "email_password": True,
        "google": is_google_oauth_configured(cfg),
    }


@router.post("/signup", status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, request: Request) -> JSONResponse:
    """Register a new Email + Password account and establish a persisted session."""
    cfg = _get_settings(request)
    auth_repo = _get_auth_repo(request)

    pw_hash = hash_password(payload.password)
    try:
        user = auth_repo.create_email_user(
            email=payload.email,
            name=payload.name,
            password_hash=pw_hash,
        )
    except EmailAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from exc

    try:
        raw_token, _session = auth_repo.create_session(
            user.user_id,
            ttl_days=cfg.auth_session_ttl_days,
            **get_session_client_metadata(request),
        )
    except UserInactiveError as exc:
        raise HTTPException(status_code=401, detail="Authentication required.") from exc
    response = JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=user.to_public_dict(),
    )
    _set_auth_cookies(response, cfg, raw_token)
    return response


@router.post("/login")
def login(payload: LoginRequest, request: Request) -> JSONResponse:
    """Authenticate an existing Email + Password user in constant time."""
    cfg = _get_settings(request)
    auth_repo = _get_auth_repo(request)

    creds = auth_repo.get_email_credentials(payload.email)
    if creds is None:
        verify_password(payload.password, DUMMY_PASSWORD_HASH)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    user, stored_hash, is_active = creds
    password_ok = verify_password(payload.password, stored_hash)
    if not password_ok or not is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    try:
        raw_token, _session = auth_repo.create_session(
            user.user_id,
            ttl_days=cfg.auth_session_ttl_days,
            expected_password_hash=stored_hash,
            **get_session_client_metadata(request),
        )
    except UserInactiveError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        ) from exc
    response = JSONResponse(
        status_code=status.HTTP_200_OK,
        content=user.to_public_dict(),
    )
    _set_auth_cookies(response, cfg, raw_token)
    return response


@router.post("/logout")
def logout(
    request: Request,
    _csrf: None = Depends(enforce_cookie_csrf_origin),
) -> JSONResponse:
    """Revoke the current session (if present) and clear session/hint cookies."""
    cfg = _get_settings(request)
    auth_repo = _get_auth_repo(request)

    raw_token = request.cookies.get(cfg.auth_cookie_name)
    if raw_token:
        auth_repo.revoke_session_by_token(raw_token)

    response = JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"logged_out": True},
    )
    _clear_auth_cookies(response, cfg)
    return response


@router.get("/me")
def get_me(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return the currently authenticated user profile."""
    return current_user.to_public_dict()


@router.get("/google/start")
def google_oauth_start(
    request: Request,
    next: str | None = Query(default="/"),
) -> RedirectResponse:
    """Initiate Google OAuth 2.0 Authorization Code flow with PKCE."""
    cfg = _get_settings(request)
    if not is_google_oauth_configured(cfg):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured.",
        )

    auth_repo = _get_auth_repo(request)
    safe_next = sanitize_next_path(next)
    code_verifier, code_challenge = generate_pkce_pair()
    state = auth_repo.create_oauth_state(
        code_verifier=code_verifier,
        next_path=safe_next,
    )
    redirect_uri = resolve_google_redirect_uri(cfg, request)
    authorize_url = build_google_authorize_url(
        client_id=cfg.google_client_id.strip(),
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=code_challenge,
    )
    response = RedirectResponse(url=authorize_url, status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        key=OAUTH_STATE_COOKIE,
        value=state,
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=cfg.auth_cookie_secure,
        path="/",
    )
    return response


@router.get("/google/callback", name="google_oauth_callback")
async def google_oauth_callback(
    request: Request,
    state: str | None = Query(default=None),
    code: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> RedirectResponse:
    """Handle Google OAuth callback, verify PKCE state, create session, and redirect."""
    cfg = _get_settings(request)
    if not is_google_oauth_configured(cfg):
        return _callback_error_redirect(cfg, "oauth_not_configured")

    state_cookie = request.cookies.get(OAUTH_STATE_COOKIE)
    if not state or not state_cookie or not hmac.compare_digest(
        state.encode("utf-8"), state_cookie.encode("utf-8")
    ):
        return _callback_error_redirect(cfg, "oauth_state_invalid")
    if not code and not error:
        return _callback_error_redirect(cfg, "oauth_state_invalid")

    auth_repo = _get_auth_repo(request)
    state_record = auth_repo.consume_oauth_state(state)
    if state_record is None:
        return _callback_error_redirect(cfg, "oauth_state_invalid")

    safe_next = sanitize_next_path(state_record.get("next_path"))
    if error:
        return _callback_error_redirect(cfg, "oauth_denied", next_path=safe_next)
    redirect_uri = resolve_google_redirect_uri(cfg, request)

    try:
        userinfo = await exchange_code_for_userinfo(
            client_id=cfg.google_client_id.strip(),
            client_secret=cfg.google_client_secret.strip(),
            code=code,
            code_verifier=str(state_record["code_verifier"]),
            redirect_uri=redirect_uri,
        )
    except GoogleOAuthError as exc:
        return _callback_error_redirect(cfg, exc.code, next_path=safe_next)
    except httpx.HTTPError:
        return _callback_error_redirect(
            cfg, "oauth_exchange_failed", next_path=safe_next
        )

    try:
        user = auth_repo.upsert_google_user(
            provider_user_id=userinfo.sub,
            email=userinfo.email,
            name=userinfo.name,
            avatar_url=userinfo.avatar_url,
        )
        raw_token, _session = auth_repo.create_session(
            user.user_id,
            ttl_days=cfg.auth_session_ttl_days,
            **get_session_client_metadata(request),
        )
    except UserInactiveError:
        return _callback_error_redirect(cfg, "account_disabled", next_path=safe_next)

    target_url = f"{cfg.auth_app_base_url.rstrip('/')}{safe_next}"
    response = RedirectResponse(url=target_url, status_code=status.HTTP_302_FOUND)
    _set_auth_cookies(response, cfg, raw_token)
    _clear_oauth_state_cookie(response, cfg)
    return response
