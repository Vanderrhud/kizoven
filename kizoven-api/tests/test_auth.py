"""Unit and integration tests for first-party auth, Google OAuth PKCE, CSRF guard, and job ownership."""

from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from pydantic import ValidationError

from app.platform.identity.google import exchange_code_for_userinfo, sanitize_next_path
from app.platform.identity.passwords import hash_password, verify_password
from app.platform.identity.store import AuthRepository, hash_session_token
from app.tools.clipper.blocks.stubs import create_default_registry
from app.platform.config import Settings
from app.platform.storage.workspace import JobWorkspace
from app.main import create_app

TEST_POSTGRES_URL = "postgresql://autoclipper:autoclipper@127.0.0.1:5432/autoclipper_test"


def _make_auth_app(
    tmp_path: Path,
    *,
    google_client_id: str = "",
    google_client_secret: str = "",
    google_oauth_redirect_uri: str = "",
):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        jobs_dir=tmp_path / "jobs",
        database_url=TEST_POSTGRES_URL,
        storage_backend="local",
        compute_backend="local",
        min_source_duration_sec=1.0,
        static_dir=Path("static"),
        auth_app_base_url="http://localhost:3011",
        google_client_id=google_client_id,
        google_client_secret=google_client_secret,
        google_oauth_redirect_uri=google_oauth_redirect_uri,
    )
    app = create_app(settings)
    app.state.repo.clear_all()
    app.state.auth_repo.clear_all()
    return app


def _signup_client(
    app: Any,
    *,
    name: str,
    email: str,
    password: str = "StrongPass123!",
) -> tuple[TestClient, dict[str, Any]]:
    client = TestClient(app)
    res = client.post(
        "/api/auth/signup",
        json={"name": name, "email": email, "password": password},
    )
    assert res.status_code == 201, res.text
    return client, res.json()


def test_auth_settings_defaults_and_validation() -> None:
    s = Settings(_env_file=None)
    assert s.auth_session_ttl_days == 14
    assert s.auth_cookie_name == "kizoven_session"
    assert s.auth_hint_cookie_name == "kizoven_auth_hint"
    assert s.auth_cookie_domain == ""
    assert s.auth_cookie_secure is False
    assert s.auth_cookie_samesite == "lax"
    assert s.auth_app_base_url == "http://localhost:3011"
    assert s.google_client_id == ""
    assert s.google_client_secret == ""
    assert s.google_oauth_redirect_uri == ""

    with pytest.raises(ValidationError):
        Settings(_env_file=None, auth_cookie_samesite="invalid")  # type: ignore[arg-type]


def test_scrypt_password_hashing_and_next_sanitization() -> None:
    h1 = hash_password("MySecretPass99!")
    h2 = hash_password("MySecretPass99!")
    assert h1.startswith("$scrypt$n=16384$r=8$p=1$")
    assert h1 != h2
    assert verify_password("MySecretPass99!", h1) is True
    assert verify_password("WrongPass99!", h1) is False
    assert verify_password("MySecretPass99!", "$argon2$bad$hash") is False
    assert verify_password("MySecretPass99!", "") is False

    assert sanitize_next_path("/") == "/"
    assert sanitize_next_path("/clipper") == "/clipper"
    assert (
        sanitize_next_path("/clipper?url=https%3A%2F%2Fyoutu.be%2Fabc")
        == "/clipper?url=https%3A%2F%2Fyoutu.be%2Fabc"
    )
    for bad in (
        None,
        "",
        "https://evil.example/steal",
        "//evil.example/steal",
        "/\\evil.example",
        "\\evil",
        "/foo\nbar",
        "/https://evil.example",
    ):
        assert sanitize_next_path(bad) == "/", bad


def test_auth_schema_session_and_oauth_state_lifecycle() -> None:
    auth_repo = AuthRepository(database_url=TEST_POSTGRES_URL)
    try:
        auth_repo.clear_all()
        with auth_repo._connect() as conn:
            table_rows = conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            ).fetchall()
            tables = {r["tablename"] for r in table_rows}
        assert {"users", "auth_identities", "auth_sessions", "oauth_states"} <= tables

        user = auth_repo.create_email_user(
            email="Creator@Example.COM",
            name="Creator One",
            password_hash=hash_password("Pass123456"),
        )
        assert user.email == "creator@example.com"
        assert user.auth_providers == ("email",)

        raw_token, session = auth_repo.create_session(user.user_id, ttl_days=14)
        assert session["token_hash"] != raw_token
        assert len(session["token_hash"]) == 64

        active = auth_repo.get_active_session_user(raw_token)
        assert active is not None
        assert active[1].user_id == user.user_id

        # Expired sessions are rejected
        past = datetime.now(timezone.utc) - timedelta(minutes=5)
        with auth_repo._connect() as conn:
            conn.execute(
                "UPDATE auth_sessions SET expires_at = %s WHERE session_id = %s",
                (past, session["session_id"]),
            )
        assert auth_repo.get_active_session_user(raw_token) is None

        # Revoked sessions are rejected
        raw2, _ = auth_repo.create_session(user.user_id, ttl_days=14)
        assert auth_repo.revoke_session_by_token(raw2) is True
        assert auth_repo.revoke_session_by_token(raw2) is False
        assert auth_repo.get_active_session_user(raw2) is None

        # OAuth state is single-use and rejects expired rows
        state_ok = auth_repo.create_oauth_state(
            code_verifier="verifier-123", next_path="/clipper"
        )
        consumed = auth_repo.consume_oauth_state(state_ok)
        assert consumed is not None
        assert consumed["code_verifier"] == "verifier-123"
        assert auth_repo.consume_oauth_state(state_ok) is None

        state_expired = auth_repo.create_oauth_state(
            code_verifier="verifier-exp", next_path="/", ttl_seconds=60
        )
        with auth_repo._connect() as conn:
            conn.execute(
                "UPDATE oauth_states SET expires_at = %s WHERE state = %s",
                (past, state_expired),
            )
        assert auth_repo.consume_oauth_state(state_expired) is None
    finally:
        auth_repo.close()


@pytest.mark.parametrize("legacy", [False, True], ids=["fresh", "legacy"])
def test_auth_account_schema_initializes_idempotently(legacy: bool) -> None:
    with psycopg.connect(TEST_POSTGRES_URL, row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True):
            conn.execute("CREATE SCHEMA account_schema_test")
            conn.execute("SET LOCAL search_path TO account_schema_test")
            token = "account-schema-test-session"
            if legacy:
                conn.execute(
                    """
                    CREATE TABLE users (
                        user_id TEXT PRIMARY KEY,
                        email TEXT NOT NULL UNIQUE,
                        name TEXT NOT NULL,
                        avatar_url TEXT,
                        is_active BOOLEAN NOT NULL DEFAULT TRUE,
                        created_at TIMESTAMPTZ NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL
                    );
                    CREATE TABLE auth_sessions (
                        session_id TEXT PRIMARY KEY,
                        token_hash TEXT NOT NULL UNIQUE,
                        user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                        expires_at TIMESTAMPTZ NOT NULL,
                        revoked_at TIMESTAMPTZ,
                        created_at TIMESTAMPTZ NOT NULL,
                        last_seen_at TIMESTAMPTZ NOT NULL
                    );
                    INSERT INTO users (user_id, email, name, created_at, updated_at)
                    VALUES ('usr_legacy', 'legacy@example.com', 'Legacy User', NOW(), NOW());
                    """
                )
                conn.execute(
                    """
                    INSERT INTO auth_sessions
                        (session_id, token_hash, user_id, expires_at, created_at, last_seen_at)
                    VALUES ('ses_legacy', %s, 'usr_legacy', NOW() + INTERVAL '1 day', NOW(), NOW())
                    """,
                    (hash_session_token(token),),
                )

            pool = SimpleNamespace(dsn=TEST_POSTGRES_URL, connection=lambda: nullcontext(conn))
            repo = AuthRepository(pool=pool)
            if not legacy:
                user = repo.create_email_user(
                    email="fresh@example.com", name="Fresh User", password_hash="test-hash"
                )
                token, _ = repo.create_session(user.user_id)

            session, user = repo.get_active_session_user(token, touch=False)
            assert user.notify_job_finished is True
            assert user.notify_product_updates is False
            assert session["user_agent"] is None
            assert session["ip_address"] is None
            if legacy:
                assert user.user_id == "usr_legacy"
                assert session["session_id"] == "ses_legacy"

            updated_user = repo.update_user_profile(
                user.user_id, notify_job_finished=False, notify_product_updates=True
            )
            token, _ = repo.create_session(
                user.user_id, user_agent=" Migration test ", ip_address="192.0.2.50"
            )
            repo.init_db()
            session, user = repo.get_active_session_user(token, touch=False)
            assert user == updated_user
            assert session["user_agent"] == "Migration test"
            assert session["ip_address"] == "192.0.2.50"
            assert conn.execute(
                "SELECT deactivated_at FROM users WHERE user_id = %s", (user.user_id,)
            ).fetchone() == {"deactivated_at": None}


def test_auth_providers_reflects_google_env(tmp_path: Path) -> None:
    app_off = _make_auth_app(tmp_path)
    try:
        res = TestClient(app_off).get("/api/auth/providers")
        assert res.status_code == 200
        assert res.json() == {"email_password": True, "google": False}
    finally:
        app_off.state.repo.close()

    app_on = _make_auth_app(
        tmp_path,
        google_client_id="client-id",
        google_client_secret="client-secret",
    )
    try:
        res = TestClient(app_on).get("/api/auth/providers")
        assert res.status_code == 200
        assert res.json() == {"email_password": True, "google": True}
    finally:
        app_on.state.repo.close()


def test_email_signup_login_me_and_logout(tmp_path: Path) -> None:
    app = _make_auth_app(tmp_path)
    try:
        client = TestClient(app)

        # Missing session on /me -> 401
        assert client.get("/api/auth/me").status_code == 401

        # Short password -> 422
        short_pw = client.post(
            "/api/auth/signup",
            json={"name": "Ada", "email": "ada@example.com", "password": "short"},
        )
        assert short_pw.status_code == 422

        # Signup -> 201 with HttpOnly session cookie + non-HttpOnly hint cookie
        signup_res = client.post(
            "/api/auth/signup",
            headers={
                "User-Agent": f"  {'A' * 520}  ",
                "X-Forwarded-For": "invalid, 2001:db8::2, 192.0.2.60",
            },
            json={
                "name": "Ada Lovelace",
                "email": "Ada.Lovelace@Example.COM",
                "password": "CorrectHorseBattery9",
            },
        )
        assert signup_res.status_code == 201
        profile = signup_res.json()
        assert profile["email"] == "ada.lovelace@example.com"
        assert profile["name"] == "Ada Lovelace"
        assert profile["auth_providers"] == ["email"]
        assert profile["has_password"] is True
        assert profile["notify_job_finished"] is True
        assert profile["notify_product_updates"] is False
        assert "password_hash" not in profile
        assert "token_hash" not in profile
        signup_session, _ = app.state.auth_repo.get_active_session_user(
            client.cookies["kizoven_session"], touch=False
        )
        assert signup_session["user_agent"] == "A" * 512
        assert signup_session["ip_address"] == "2001:db8::2"

        set_cookie_headers = signup_res.headers.get_list("set-cookie")
        session_header = next(h for h in set_cookie_headers if h.startswith("kizoven_session="))
        hint_header = next(h for h in set_cookie_headers if h.startswith("kizoven_auth_hint="))
        assert "HttpOnly" in session_header
        assert "HttpOnly" not in hint_header
        assert client.cookies.get("kizoven_auth_hint") == "1"

        # Case-insensitive duplicate email -> 409 without issuing cookie or leaking profile
        dup_client = TestClient(app)
        dup_res = dup_client.post(
            "/api/auth/signup",
            json={
                "name": "Imposter",
                "email": "ada.lovelace@example.com",
                "password": "AnotherPassword99",
            },
        )
        assert dup_res.status_code == 409
        assert "kizoven_session" not in dup_res.cookies
        assert "Ada Lovelace" not in dup_res.text

        # /me works with active session
        me_res = client.get("/api/auth/me")
        assert me_res.status_code == 200
        assert me_res.json() == profile

        # Unknown email and wrong password both return 401 with identical message
        login_client = TestClient(app, client=("192.0.2.61", 50000))
        unknown = login_client.post(
            "/api/auth/login",
            json={"email": "missing@example.com", "password": "WrongPassword1"},
        )
        wrong_pw = login_client.post(
            "/api/auth/login",
            json={"email": "ADA.lovelace@example.com", "password": "WrongPassword1"},
        )
        assert unknown.status_code == 401
        assert wrong_pw.status_code == 401
        assert unknown.json()["detail"] == wrong_pw.json()["detail"]

        # Valid login -> 200
        ok_login = login_client.post(
            "/api/auth/login",
            headers={"User-Agent": "  ", "X-Forwarded-For": "invalid"},
            json={
                "email": "ADA.lovelace@example.com",
                "password": "CorrectHorseBattery9",
            },
        )
        assert ok_login.status_code == 200
        assert ok_login.json() == profile
        token_before_logout = login_client.cookies.get("kizoven_session")
        assert token_before_logout
        login_session, _ = app.state.auth_repo.get_active_session_user(
            token_before_logout, touch=False
        )
        assert login_session["user_agent"] is None
        assert login_session["ip_address"] == "192.0.2.61"

        # Logout revokes DB session and clears cookies
        logout_res = login_client.post("/api/auth/logout")
        assert logout_res.status_code == 200
        assert logout_res.json() == {"logged_out": True}
        assert login_client.get("/api/auth/me").status_code == 401
        assert (
            TestClient(app, cookies={"kizoven_session": token_before_logout})
            .get("/api/auth/me")
            .status_code
            == 401
        )

        # Deactivated account cannot log in
        with app.state.auth_repo._connect() as conn:
            conn.execute(
                "UPDATE users SET is_active = FALSE WHERE user_id = %s",
                (profile["user_id"],),
            )
        disabled_login = TestClient(app).post(
            "/api/auth/login",
            json={
                "email": "ada.lovelace@example.com",
                "password": "CorrectHorseBattery9",
            },
        )
        assert disabled_login.status_code == 401
    finally:
        app.state.repo.close()


def test_google_oauth_pkce_flow_linking_and_replay_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_unconfigured = _make_auth_app(tmp_path)
    try:
        res = TestClient(app_unconfigured).get(
            "/api/auth/google/start", follow_redirects=False
        )
        assert res.status_code == 503
    finally:
        app_unconfigured.state.repo.close()

    app = _make_auth_app(
        tmp_path,
        google_client_id="google-client-123",
        google_client_secret="google-secret-456",
        google_oauth_redirect_uri="http://localhost:8000/api/auth/google/callback",
    )
    try:
        client = TestClient(app)

        # Open redirect target is sanitized to '/'
        bad_next = client.get(
            "/api/auth/google/start?next=https://evil.example/phish",
            follow_redirects=False,
        )
        assert bad_next.status_code == 302
        bad_state = parse_qs(urlsplit(bad_next.headers["location"]).query)["state"][0]
        consumed_bad = app.state.auth_repo.consume_oauth_state(bad_state)
        assert consumed_bad is not None
        assert consumed_bad["next_path"] == "/"

        # Normal start with safe internal clipper handoff path
        start = client.get(
            "/api/auth/google/start",
            params={"next": "/clipper?url=https%3A%2F%2Fyoutu.be%2Fdemo"},
            follow_redirects=False,
        )
        assert start.status_code == 302
        auth_url = urlsplit(start.headers["location"])
        assert auth_url.netloc == "accounts.google.com"
        q = parse_qs(auth_url.query)
        assert q["code_challenge_method"] == ["S256"]
        assert q["client_id"] == ["google-client-123"]
        state = q["state"][0]
        assert client.cookies["kizoven_oauth_state"] == state
        state_cookie = start.headers["set-cookie"]
        for attribute in ("HttpOnly", "Max-Age=600", "SameSite=lax", "Path=/"):
            assert attribute.lower() in state_cookie.lower()

        async def _fake_exchange(**kwargs: Any):
            assert kwargs["code"] == "google-auth-code-1"
            assert kwargs["code_verifier"]
            from app.platform.identity.google import GoogleUserInfo

            return GoogleUserInfo(
                sub="google-sub-001",
                email="guser@example.com",
                name="Google Creator",
                avatar_url="https://lh3.googleusercontent.com/avatar.png",
            )

        monkeypatch.setattr("app.platform.identity.routes.exchange_code_for_userinfo", _fake_exchange)

        # An unbound callback must leave the state available for the browser that started OAuth.
        mismatched_client = TestClient(app)
        mismatched_client.get("/api/auth/google/start", follow_redirects=False)
        assert mismatched_client.cookies["kizoven_oauth_state"] != state
        for unbound_client in (TestClient(app), mismatched_client):
            unbound = unbound_client.get(
                "/api/auth/google/callback",
                params={"state": state, "code": "google-auth-code-1"},
                follow_redirects=False,
            )
            assert unbound.status_code == 302
            assert unbound.headers["location"].endswith("?error=oauth_state_invalid")
            assert "kizoven_session" not in unbound_client.cookies
            assert "kizoven_oauth_state" not in unbound_client.cookies
            assert "Max-Age=0" in unbound.headers["set-cookie"]

        cb = client.get(
            "/api/auth/google/callback",
            params={"state": state, "code": "google-auth-code-1"},
            headers={"User-Agent": "  OAuth Browser  ", "X-Forwarded-For": "192.0.2.62"},
            follow_redirects=False,
        )
        assert cb.status_code == 302
        assert (
            cb.headers["location"]
            == "http://localhost:3011/clipper?url=https%3A%2F%2Fyoutu.be%2Fdemo"
        )
        assert client.cookies.get("kizoven_session")
        assert client.cookies.get("kizoven_auth_hint") == "1"
        assert "kizoven_oauth_state" not in client.cookies
        oauth_session, _ = app.state.auth_repo.get_active_session_user(
            client.cookies["kizoven_session"], touch=False
        )
        assert oauth_session["user_agent"] == "OAuth Browser"
        assert oauth_session["ip_address"] == "192.0.2.62"

        me = client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["email"] == "guser@example.com"
        assert me.json()["auth_providers"] == ["google"]
        assert me.json()["has_password"] is False
        assert me.json()["notify_job_finished"] is True
        assert me.json()["notify_product_updates"] is False

        # Replay of consumed state must fail without setting a session
        replay_client = TestClient(app, cookies={"kizoven_oauth_state": state})
        replay = replay_client.get(
            "/api/auth/google/callback",
            params={"state": state, "code": "google-auth-code-1"},
            follow_redirects=False,
        )
        assert replay.status_code == 302
        assert (
            replay.headers["location"]
            == "http://localhost:3011/auth/callback?error=oauth_state_invalid"
        )
        assert "kizoven_session" not in replay.cookies

        # Unknown state also fails cleanly
        unknown = TestClient(app, cookies={"kizoven_oauth_state": "unknown-state"}).get(
            "/api/auth/google/callback",
            params={"state": "unknown-state", "code": "abc"},
            follow_redirects=False,
        )
        assert unknown.status_code == 302
        assert (
            unknown.headers["location"]
            == "http://localhost:3011/auth/callback?error=oauth_state_invalid"
        )

        # Link Google login to existing Email + Password user
        _email_client, existing = _signup_client(
            app, name="Hybrid User", email="hybrid@example.com"
        )
        hybrid_client = TestClient(app)
        start_hybrid = hybrid_client.get("/api/auth/google/start", follow_redirects=False)
        hybrid_state = parse_qs(urlsplit(start_hybrid.headers["location"]).query)["state"][0]

        async def _fake_hybrid_exchange(**kwargs: Any):
            from app.platform.identity.google import GoogleUserInfo

            return GoogleUserInfo(
                sub="google-sub-hybrid",
                email="hybrid@example.com",
                name="Hybrid User",
                avatar_url="https://img.example.com/hybrid.png",
            )

        monkeypatch.setattr(
            "app.platform.identity.routes.exchange_code_for_userinfo", _fake_hybrid_exchange
        )
        cb_hybrid = hybrid_client.get(
            "/api/auth/google/callback",
            params={"state": hybrid_state, "code": "hybrid-code"},
            follow_redirects=False,
        )
        assert cb_hybrid.status_code == 302
        hybrid_me = hybrid_client.get("/api/auth/me").json()
        assert hybrid_me["user_id"] == existing["user_id"]
        assert hybrid_me["auth_providers"] == ["email", "google"]
        assert hybrid_me["has_password"] is True
    finally:
        app.state.repo.close()


def test_google_oauth_error_requires_bound_state_and_clears_cookie(tmp_path: Path) -> None:
    app = _make_auth_app(
        tmp_path,
        google_client_id="google-client-123",
        google_client_secret="google-secret-456",
    )
    try:
        client = TestClient(app)
        start = client.get(
            "/api/auth/google/start", params={"next": "/clipper"}, follow_redirects=False
        )
        assert start.status_code == 302
        state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
        params = {"state": state, "error": "access_denied"}
        unbound = TestClient(app).get(
            "/api/auth/google/callback", params=params, follow_redirects=False
        )
        assert unbound.status_code == 302
        assert unbound.headers["location"].endswith("?error=oauth_state_invalid")

        denied = client.get(
            "/api/auth/google/callback", params=params, follow_redirects=False
        )
        assert denied.status_code == 302
        assert denied.headers["location"].endswith("?error=oauth_denied&next=%2Fclipper")
        assert "kizoven_session" not in client.cookies
        assert "kizoven_oauth_state" not in client.cookies
        assert app.state.auth_repo.consume_oauth_state(state) is None
    finally:
        app.state.repo.close()


@pytest.mark.anyio
async def test_google_oauth_callback_rejects_unverified_email_via_http_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_auth_app(
        tmp_path,
        google_client_id="google-client-123",
        google_client_secret="google-secret-456",
    )
    try:
        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "oauth2.googleapis.com":
                return httpx.Response(200, json={"access_token": "tok_123"})
            if request.url.host == "openidconnect.googleapis.com":
                return httpx.Response(
                    200,
                    json={
                        "sub": "sub-unverified",
                        "email": "unverified@example.com",
                        "email_verified": False,
                        "name": "Unverified",
                    },
                )
            return httpx.Response(404)

        mock_http = httpx.AsyncClient(transport=httpx.MockTransport(_handler))

        async def _exchange_with_mock(**kwargs: Any):
            return await exchange_code_for_userinfo(**kwargs, http_client=mock_http)

        monkeypatch.setattr("app.platform.identity.routes.exchange_code_for_userinfo", _exchange_with_mock)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            start = await client.get("/api/auth/google/start", follow_redirects=False)
            assert start.status_code == 302
            state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
            cb = await client.get(
                "/api/auth/google/callback",
                params={"state": state, "code": "code-unverified"},
                follow_redirects=False,
            )
            assert cb.status_code == 302
            assert (
                cb.headers["location"]
                == "http://localhost:3011/auth/callback?error=oauth_email_unverified"
            )
            assert "kizoven_session" not in cb.cookies
            assert "kizoven_oauth_state" not in client.cookies
        await mock_http.aclose()
    finally:
        app.state.repo.close()


def test_csrf_origin_guard_on_cookie_authenticated_mutations(tmp_path: Path) -> None:
    app = _make_auth_app(tmp_path)
    try:
        client, user = _signup_client(app, name="CSRF User", email="csrf@example.com")
        created = client.post(
            "/api/jobs",
            json={"source_type": "youtube_url", "source_uri": "https://youtu.be/csrf1"},
            headers={"Origin": "http://localhost:3011"},
        )
        assert created.status_code == 201
        job_id = created.json()["job_id"]

        for bad_headers in (
            {"Origin": "https://evil.example"},
            {"Origin": "null"},
            {"Referer": "https://evil.example/attack.html"},
        ):
            r_post = client.post(
                "/api/jobs",
                json={"source_type": "youtube_url", "source_uri": "https://youtu.be/csrf2"},
                headers=bad_headers,
            )
            assert r_post.status_code == 403

            r_patch = client.patch(
                f"/api/jobs/{job_id}/clips/clip_01",
                json={"framing_mode": "fit_blur"},
                headers=bad_headers,
            )
            assert r_patch.status_code == 403

            r_del = client.delete(f"/api/jobs/{job_id}", headers=bad_headers)
            assert r_del.status_code == 403

            r_logout = client.post("/api/auth/logout", headers=bad_headers)
            assert r_logout.status_code == 403

        # Allowed origin succeeds on delete and logout
        ok_del = client.delete(
            f"/api/jobs/{job_id}",
            headers={"Referer": "http://localhost:3011/clipper"},
        )
        assert ok_del.status_code == 200

        ok_logout = client.post(
            "/api/auth/logout",
            headers={"Origin": "http://localhost:3011"},
        )
        assert ok_logout.status_code == 200
        assert app.state.repo.list_jobs(user_id=user["user_id"]) == []
    finally:
        app.state.repo.close()


def test_mandatory_auth_rejects_unauthenticated_requests(tmp_path: Path) -> None:
    app = _make_auth_app(tmp_path)
    try:
        anon = TestClient(app)
        assert anon.get("/api/health").status_code == 200
        assert anon.get("/api/blocks").status_code == 200

        protected_calls = [
            ("POST", "/api/probe", {"duration_sec": 60.0}),
            ("POST", "/api/jobs", {"source_type": "youtube_url", "source_uri": "https://youtu.be/x"}),
            ("GET", "/api/jobs", None),
            ("GET", "/api/clips", None),
            ("GET", "/api/jobs/job_demo", None),
            ("POST", "/api/jobs/job_demo/enqueue", None),
            ("POST", "/api/jobs/job_demo/cancel", None),
            ("POST", "/api/jobs/job_demo/select-clips", {"selected_clip_ids": ["clip_01"]}),
            ("POST", "/api/jobs/job_demo/upload-url", {"filename": "in.mp4"}),
            ("PUT", "/api/jobs/job_demo/upload-local", None),
            ("GET", "/api/jobs/job_demo/events?once=true", None),
            ("POST", "/api/jobs/job_demo/run/ingestor", None),
            ("POST", "/api/jobs/job_demo/run-all", None),
            ("GET", "/api/jobs/job_demo/artifacts/01_meta.json", None),
            ("GET", "/api/jobs/job_demo/clips/clip_01/editor", None),
            ("PATCH", "/api/jobs/job_demo/clips/clip_01", {"framing_mode": "fit_blur"}),
            ("POST", "/api/jobs/job_demo/clips/clip_01/rerender", None),
            ("DELETE", "/api/jobs/job_demo", None),
        ]
        for method, path, body in protected_calls:
            kwargs = {"json": body} if body is not None else {}
            resp = anon.request(method, path, **kwargs)
            assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"
    finally:
        app.state.repo.close()


def test_job_ownership_isolation_legacy_null_and_spoof_protection(
    tmp_path: Path,
) -> None:
    app = _make_auth_app(tmp_path)
    try:
        client_a, user_a = _signup_client(app, name="User A", email="usera@example.com")
        client_b, user_b = _signup_client(app, name="User B", email="userb@example.com")

        # User A attempts to spoof user_id=user_b on POST /api/jobs -> ignored
        create_a = client_a.post(
            "/api/jobs",
            json={
                "source_type": "uploaded_media",
                "source_uri": "demo.mp4",
                "title": "User A Job",
                "user_id": user_b["user_id"],
            },
        )
        assert create_a.status_code == 201
        job_a = create_a.json()
        job_a_id = job_a["job_id"]
        assert job_a["user_id"] == user_a["user_id"]

        # Seed a clip and artifact for User A's job
        ws_a = JobWorkspace(app.state.runner.jobs_dir, job_a_id)
        ws_a.ensure_dirs()
        ws_a.resolve_artifact_path("01_meta.json").write_text(
            json.dumps({"job_id": job_a_id, "title": "Secret A"}), encoding="utf-8"
        )
        app.state.repo.save_job_clips(
            job_a_id,
            user_a["user_id"],
            [
                {
                    "clip_id": "clip_01",
                    "title": "Clip A",
                    "hook": "Hook A",
                    "video_key": f"outputs/jobs/{job_a_id}/output/clip_01.mp4",
                    "subtitle_key": f"outputs/jobs/{job_a_id}/output/clip_01.ass",
                }
            ],
        )

        # Seed a legacy pre-auth job with user_id=NULL
        legacy_job_id = "job_legacy_null_01"
        app.state.repo.create_job(
            job_id=legacy_job_id,
            source_type="youtube_url",
            source_uri="https://youtu.be/legacy",
            title="Legacy Unowned",
            user_id=None,
            block_defaults=create_default_registry().list_blocks(),
        )
        app.state.repo.save_job_clips(
            legacy_job_id,
            None,
            [
                {
                    "clip_id": "clip_01",
                    "title": "Legacy Clip",
                    "hook": "Legacy Hook",
                    "video_key": "outputs/jobs/job_legacy_null_01/output/clip_01.mp4",
                    "subtitle_key": "outputs/jobs/job_legacy_null_01/output/clip_01.ass",
                }
            ],
        )

        # User B creates their own job with the same uploaded filename -> isolated (201, not deduplicated)
        create_b = client_b.post(
            "/api/jobs",
            json={"source_type": "uploaded_media", "source_uri": "demo.mp4", "title": "User B Job"},
        )
        assert create_b.status_code == 201
        job_b_id = create_b.json()["job_id"]
        assert job_b_id != job_a_id
        app.state.repo.save_job_clips(
            job_b_id,
            user_b["user_id"],
            [
                {
                    "clip_id": "clip_01",
                    "title": "Clip B",
                    "hook": "Hook B",
                    "video_key": f"outputs/jobs/{job_b_id}/output/clip_01.mp4",
                    "subtitle_key": f"outputs/jobs/{job_b_id}/output/clip_01.ass",
                }
            ],
        )

        # User B's listings never leak User A or legacy NULL rows even if query params try to override
        jobs_b = client_b.get(f"/api/jobs?user_id={user_a['user_id']}").json()["jobs"]
        assert [j["job_id"] for j in jobs_b] == [job_b_id]

        clips_b = client_b.get(
            f"/api/clips?user_id={user_a['user_id']}&job_id={job_a_id}"
        ).json()["clips"]
        assert clips_b == []

        clips_b_own = client_b.get("/api/clips").json()["clips"]
        assert [c["job_id"] for c in clips_b_own] == [job_b_id]

        # Mark job_a running to also verify DELETE returns 404 (never leaking 409) and User B isn't blocked
        app.state.repo.update_job_status(job_a_id, "running")

        for target_job_id in (job_a_id, legacy_job_id):
            foreign_calls = [
                ("GET", f"/api/jobs/{target_job_id}", None),
                ("POST", f"/api/jobs/{target_job_id}/enqueue", None),
                ("POST", f"/api/jobs/{target_job_id}/cancel", None),
                ("POST", f"/api/jobs/{target_job_id}/select-clips", {"selected_clip_ids": ["clip_01"]}),
                ("POST", f"/api/jobs/{target_job_id}/upload-url", {"filename": "x.mp4"}),
                ("PUT", f"/api/jobs/{target_job_id}/upload-local?filename=x.mp4", None),
                ("GET", f"/api/jobs/{target_job_id}/events?once=true", None),
                ("POST", f"/api/jobs/{target_job_id}/run/ingestor", None),
                ("POST", f"/api/jobs/{target_job_id}/run-all", None),
                ("GET", f"/api/jobs/{target_job_id}/artifacts/01_meta.json", None),
                ("GET", f"/api/jobs/{target_job_id}/clips/clip_01/editor", None),
                ("PATCH", f"/api/jobs/{target_job_id}/clips/clip_01", {"framing_mode": "fit_blur"}),
                ("POST", f"/api/jobs/{target_job_id}/clips/clip_01/rerender", None),
                ("DELETE", f"/api/jobs/{target_job_id}", None),
            ]
            for method, path, body in foreign_calls:
                kwargs = {"json": body} if body is not None else {}
                resp = client_b.request(method, path, **kwargs)
                assert resp.status_code == 404, f"{method} {path} returned {resp.status_code}: {resp.text}"

        # job_a remained untouched in 'running' state
        assert app.state.repo.get_job(job_a_id)["status"] == "running"

        # User A running a job does NOT block User B under '1 User = 1 Active Job'
        app.state.billing.grant(
            user_b["user_id"], 7, reason="test_funding", idempotency_key=f"test:{user_b['user_id']}"
        )
        enqueue_b = client_b.post(f"/api/jobs/{job_b_id}/enqueue")
        assert enqueue_b.status_code == 202
    finally:
        app.state.repo.close()
