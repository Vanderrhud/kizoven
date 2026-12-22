"""Google OAuth 2.0 Authorization Code + PKCE helpers and safe redirect sanitization."""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from fastapi import Request

from app.platform.config import Settings

GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_SCOPES = "openid email profile"


@dataclass(frozen=True)
class GoogleUserInfo:
    """Verified Google identity profile returned by OIDC userinfo."""

    sub: str
    email: str
    name: str
    avatar_url: str | None


class GoogleOAuthError(RuntimeError):
    """Typed error raised during Google OAuth code exchange or profile validation."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def is_google_oauth_configured(cfg: Settings) -> bool:
    """Return True when both Google OAuth client ID and secret are configured."""
    return bool(cfg.google_client_id.strip() and cfg.google_client_secret.strip())


def sanitize_next_path(raw: str | None) -> str:
    """Allow only relative internal paths starting with a single `/`."""
    if not raw:
        return "/"
    trimmed = raw.strip()
    if not trimmed or any(ord(ch) < 32 for ch in trimmed):
        return "/"
    if not trimmed.startswith("/") or trimmed.startswith("//") or "\\" in trimmed:
        return "/"
    path_part = trimmed.split("?", 1)[0].split("#", 1)[0]
    if "://" in path_part:
        return "/"
    return trimmed


def generate_pkce_pair() -> tuple[str, str]:
    """Generate a `(code_verifier, code_challenge)` PKCE S256 pair."""
    code_verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return code_verifier, code_challenge


def resolve_google_redirect_uri(cfg: Settings, request: Request) -> str:
    """Return configured callback URI or derive it from the incoming request URL."""
    configured = cfg.google_oauth_redirect_uri.strip()
    if configured:
        return configured
    return str(request.url_for("google_oauth_callback"))


def build_google_authorize_url(
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
) -> str:
    """Build the Google OAuth2 authorization URL with PKCE S256 parameters."""
    params = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GOOGLE_SCOPES,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "access_type": "online",
            "prompt": "select_account",
        }
    )
    return f"{GOOGLE_AUTHORIZE_URL}?{params}"


async def exchange_code_for_userinfo(
    *,
    client_id: str,
    client_secret: str,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    http_client: httpx.AsyncClient | None = None,
) -> GoogleUserInfo:
    """Exchange Google authorization code + PKCE verifier and fetch verified OIDC userinfo."""
    async def _perform(client: httpx.AsyncClient) -> GoogleUserInfo:
        token_resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            },
        )
        if token_resp.status_code != 200:
            raise GoogleOAuthError(
                "oauth_exchange_failed",
                f"Google token exchange returned status {token_resp.status_code}.",
            )
        try:
            token_data = token_resp.json()
        except ValueError as exc:
            raise GoogleOAuthError(
                "oauth_exchange_failed", "Invalid JSON from Google token endpoint."
            ) from exc

        access_token = str(token_data.get("access_token") or "").strip()
        if not access_token:
            raise GoogleOAuthError(
                "oauth_exchange_failed", "Google token response missing access_token."
            )

        info_resp = await client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if info_resp.status_code != 200:
            raise GoogleOAuthError(
                "oauth_exchange_failed",
                f"Google userinfo request returned status {info_resp.status_code}.",
            )
        try:
            info_data = info_resp.json()
        except ValueError as exc:
            raise GoogleOAuthError(
                "oauth_exchange_failed", "Invalid JSON from Google userinfo endpoint."
            ) from exc

        sub = str(info_data.get("sub") or "").strip()
        email = str(info_data.get("email") or "").strip().lower()
        verified_raw = info_data.get("email_verified")
        is_verified = verified_raw is True or (
            isinstance(verified_raw, str) and verified_raw.strip().lower() == "true"
        )
        if not sub or not email:
            raise GoogleOAuthError(
                "oauth_exchange_failed", "Google userinfo missing required identity fields."
            )
        if not is_verified:
            raise GoogleOAuthError(
                "oauth_email_unverified", "Google account email is not verified."
            )

        name = str(info_data.get("name") or "").strip() or email.split("@", 1)[0]
        avatar_url = str(info_data.get("picture") or "").strip() or None
        return GoogleUserInfo(
            sub=sub,
            email=email,
            name=name,
            avatar_url=avatar_url,
        )

    if http_client is not None:
        return await _perform(http_client)
    async with httpx.AsyncClient(timeout=15.0) as client:
        return await _perform(client)
