"""Account API and repository integration tests against the isolated test database."""

from __future__ import annotations

from datetime import datetime, timedelta
from http.cookies import SimpleCookie

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.google import GoogleUserInfo
from app.auth.passwords import hash_password, verify_password
from app.auth.store import UserInactiveError
from tests.test_auth import _make_auth_app, _signup_client

ALLOWED_ORIGIN = {"Origin": "http://localhost:3011"}
EMAIL = "account@example.com"
PASSWORD = "StrongPass123!"
NEW_PASSWORD = "NewPassword456!"

ACCOUNT_MUTATIONS = [
    ("PATCH", "/api/account/profile", {"name": "Updated Creator"}),
    ("POST", "/api/account/password", {"current_password": PASSWORD, "new_password": NEW_PASSWORD}),
    ("DELETE", "/api/account/sessions/{session_id}", None),
    ("POST", "/api/account/sessions/revoke-all", None),
    ("DELETE", "/api/account", {"confirmation": "DELETE"}),
]


@pytest.fixture
def account_app(tmp_path):
    app = _make_auth_app(tmp_path, google_client_id="test-client", google_client_secret="test-secret")
    try:
        yield app
    finally:
        app.state.repo.close()


@pytest.fixture
def account(account_app):
    return _signup_client(account_app, name="Account Creator", email=EMAIL, password=PASSWORD)


def _login(app, password=PASSWORD) -> httpx.Response:
    return TestClient(app).post("/api/auth/login", json={"email": EMAIL, "password": password})


def _assert_cookies_cleared(client: TestClient, response: httpx.Response) -> None:
    cookies = SimpleCookie()
    for header in response.headers.get_list("set-cookie"):
        cookies.load(header)
    assert set(cookies) == {"kizoven_session", "kizoven_auth_hint"}
    for name, cookie in cookies.items():
        assert cookie.value == ""
        assert cookie["max-age"] == "0"
        assert cookie["path"] == "/"
        assert cookie["samesite"] == "lax"
        assert bool(cookie["httponly"]) == (name == "kizoven_session")
        assert name not in client.cookies


def test_account_openapi_and_authentication(account_app):
    operations = ACCOUNT_MUTATIONS + [
        ("GET", "/api/account", None),
        ("GET", "/api/account/sessions", None),
    ]
    client = TestClient(account_app)
    paths = client.get("/openapi.json").json()["paths"]
    for method, path, body in operations:
        operation = paths[path][method.lower()]
        assert operation["tags"] == ["account"]
        if body is not None:
            assert operation["requestBody"]["required"]
        response = client.request(method, path.format(session_id="unknown"), json=body)
        assert response.status_code == 401


def test_account_profile_and_preferences_persist(account_app, account):
    client, initial = account
    response = client.get("/api/account")
    assert response.status_code == 200
    assert response.json() == initial
    assert set(initial) == {
        "user_id", "email", "name", "avatar_url", "auth_providers", "has_password",
        "notify_job_finished", "notify_product_updates", "created_at", "updated_at",
    }
    for field in ("created_at", "updated_at"):
        assert datetime.fromisoformat(initial[field]).utcoffset() == timedelta(0)

    for payload in ({}, {"name": "  "}, {"name": " x "}, {"name": "x" * 121},
                    {"notify_job_finished": "false"}, {"name": None}, {"email": "new@example.com"}):
        response = client.patch("/api/account/profile", json=payload, headers=ALLOWED_ORIGIN)
        assert response.status_code in (400, 422)
    assert client.get("/api/account").json() == initial

    response = client.patch(
        "/api/account/profile",
        json={"name": "  " + "x" * 120 + "  ", "notify_job_finished": False},
        headers=ALLOWED_ORIGIN,
    )
    assert response.status_code == 200
    updated = response.json()
    assert updated["name"] == "x" * 120
    assert updated["notify_job_finished"] is False
    assert updated["notify_product_updates"] is False
    assert updated["created_at"] == initial["created_at"]
    assert datetime.fromisoformat(updated["updated_at"]) > datetime.fromisoformat(initial["updated_at"])

    response = client.patch(
        "/api/account/profile",
        json={"notify_product_updates": True},
        headers={"Referer": "http://localhost:3011/account"},
    )
    assert response.status_code == 200
    persisted = response.json()
    assert persisted["notify_product_updates"] is True
    assert persisted["notify_job_finished"] is False
    assert persisted["name"] == updated["name"]
    assert account_app.state.auth_repo.get_user_by_id(initial["user_id"]).to_public_dict() == persisted
    assert client.get("/api/account").json() == persisted
    assert client.get("/api/auth/me").json() == persisted
    assert _login(account_app).json() == persisted


def test_password_change_validates_before_storing_and_revokes_peer_sessions(account_app, account):
    client, initial = account
    repo = account_app.state.auth_repo
    other_token, _ = repo.create_session(initial["user_id"])
    _, stored_hash, _ = repo.get_email_credentials(EMAIL)

    response = client.post(
        "/api/account/password",
        json={"current_password": "incorrect", "new_password": NEW_PASSWORD},
        headers=ALLOWED_ORIGIN,
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Current password is incorrect."
    for new_password in ("short", "é" * 513, PASSWORD):
        response = client.post(
            "/api/account/password",
            json={"current_password": PASSWORD, "new_password": new_password},
            headers=ALLOWED_ORIGIN,
        )
        assert response.status_code in (400, 422)
    assert repo.get_email_credentials(EMAIL)[1] == stored_hash
    assert repo.get_active_session_user(other_token) is not None
    assert client.get("/api/account").json() == initial

    response = client.post(
        "/api/account/password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=ALLOWED_ORIGIN,
    )
    assert response.status_code == 200
    assert response.json() == {"password_updated": True, "revoked_other_sessions": 1}
    user, rotated_hash, _ = repo.get_email_credentials(EMAIL)
    assert rotated_hash != stored_hash
    assert rotated_hash.startswith("$scrypt$")
    assert verify_password(NEW_PASSWORD, rotated_hash)
    assert datetime.fromisoformat(user.updated_at) > datetime.fromisoformat(initial["updated_at"])
    assert client.get("/api/account").status_code == 200
    assert TestClient(account_app, cookies={"kizoven_session": other_token}).get(
        "/api/auth/me"
    ).status_code == 401
    assert _login(account_app).status_code == 401
    assert _login(account_app, NEW_PASSWORD).status_code == 200


def test_google_only_account_cannot_change_password(account_app):
    repo = account_app.state.auth_repo
    user = repo.upsert_google_user(
        provider_user_id="google-only", email="google@example.com", name="Google Creator", avatar_url=None
    )
    token, _ = repo.create_session(user.user_id)
    client = TestClient(account_app, cookies={"kizoven_session": token})
    assert client.get("/api/account").json()["has_password"] is False
    response = client.post(
        "/api/account/password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=ALLOWED_ORIGIN,
    )
    assert response.status_code == 400
    assert "Google OAuth" in response.json()["detail"]
    assert client.get("/api/auth/me").status_code == 200


def test_session_listing_revoke_and_current_session_cookie_clearing(account_app, account):
    client, user = account
    repo = account_app.state.auth_repo
    user_id = user["user_id"]
    current_token = client.cookies["kizoven_session"]
    current, _ = repo.get_active_session_user(current_token, touch=False)
    older_token, older = repo.create_session(user_id)
    newer_token, newer = repo.create_session(
        user_id, user_agent="  Browser\x00 " + "x" * 600, ip_address=" 192.0.2.1\x00 "
    )
    _, expired = repo.create_session(user_id)
    revoked_token, revoked = repo.create_session(user_id)
    repo.revoke_session_by_token(revoked_token)
    _, outsider = _signup_client(account_app, name="Other Creator", email="other@example.com")
    outsider_token, foreign = repo.create_session(outsider["user_id"])
    with repo._connect() as conn:
        conn.execute(
            "UPDATE auth_sessions SET expires_at = NOW() - INTERVAL '1 day' WHERE session_id = %s",
            (expired["session_id"],),
        )
        conn.execute(
            """
            UPDATE auth_sessions SET last_seen_at = NOW() - INTERVAL '1 hour'
            WHERE session_id IN (%s, %s)
            """,
            (older["session_id"], newer["session_id"]),
        )

    response = client.get("/api/account/sessions")
    assert response.status_code == 200
    sessions = response.json()["sessions"]
    assert [session["session_id"] for session in sessions] == [
        current["session_id"], newer["session_id"], older["session_id"],
    ]
    assert [session["is_current"] for session in sessions] == [True, False, False]
    assert set(sessions[1]) == {
        "session_id", "created_at", "last_seen_at", "expires_at", "user_agent", "ip_address", "is_current",
    }
    assert sessions[1]["user_agent"] == "Browser " + "x" * 504
    assert sessions[1]["ip_address"] == "192.0.2.1"

    def revoke(session_id):
        return client.delete(f"/api/account/sessions/{session_id}", headers=ALLOWED_ORIGIN)

    for session_id in ("unknown", expired["session_id"], revoked["session_id"], foreign["session_id"]):
        assert revoke(session_id).status_code == 404
    response = revoke(newer["session_id"])
    assert response.status_code == 200
    assert response.json() == {
        "revoked": True, "session_id": newer["session_id"], "revoked_current": False,
    }
    assert "set-cookie" not in response.headers
    assert revoke(newer["session_id"]).status_code == 404
    assert repo.get_active_session_user(newer_token) is None
    assert repo.get_active_session_user(outsider_token) is not None
    assert client.get("/api/account").status_code == 200

    response = revoke(current["session_id"])
    assert response.status_code == 200
    assert response.json() == {
        "revoked": True, "session_id": current["session_id"], "revoked_current": True,
    }
    _assert_cookies_cleared(client, response)
    assert repo.get_active_session_user(current_token) is None
    assert repo.get_active_session_user(older_token) is not None


def test_revoke_all_sessions_signs_out_only_the_account(account_app, account):
    client, user = account
    repo = account_app.state.auth_repo
    token = client.cookies["kizoven_session"]
    peer_token, _ = repo.create_session(user["user_id"])
    _, other = _signup_client(account_app, name="Other Creator", email="other@example.com")
    outsider_token, _ = repo.create_session(other["user_id"])

    response = client.post("/api/account/sessions/revoke-all", headers=ALLOWED_ORIGIN)
    assert response.status_code == 200
    assert response.json() == {"revoked_count": 2, "logged_out": True}
    _assert_cookies_cleared(client, response)
    assert repo.list_active_sessions(user["user_id"]) == []
    assert repo.get_active_session_user(token) is None
    assert repo.get_active_session_user(peer_token) is None
    assert repo.get_active_session_user(outsider_token) is not None
    assert _login(account_app).status_code == 200


def test_deactivation_preserves_history_and_blocks_sign_in(account_app, account, monkeypatch):
    client, user = account
    repo = account_app.state.auth_repo
    user_id = user["user_id"]
    token = client.cookies["kizoven_session"]
    peer_token, _ = repo.create_session(user_id)
    linked = repo.upsert_google_user(
        provider_user_id="linked-google", email=EMAIL, name=user["name"], avatar_url=None,
    )
    assert linked.user_id == user_id
    job_response = client.post(
        "/api/jobs", json={"source_type": "youtube_url", "source_uri": "https://youtu.be/account"}
    )
    assert job_response.status_code == 201
    jobs = account_app.state.repo
    job_id = job_response.json()["job_id"]
    jobs.save_job_clips(job_id, user_id, [
        {"clip_id": "clip_01", "video_key": "clip_01.mp4", "subtitle_key": "clip_01.ass"},
    ])
    before_job, before_clip = jobs.get_job(job_id), jobs.get_job_clip(job_id, "clip_01")

    for payload in (None, {}, {"confirmation": "delete"}, {"confirmation": " DELETE "}):
        response = client.request("DELETE", "/api/account", json=payload, headers=ALLOWED_ORIGIN)
        assert response.status_code in (400, 422)
    assert len(repo.list_active_sessions(user_id)) == 2
    assert client.get("/api/account").status_code == 200

    response = client.request(
        "DELETE", "/api/account", json={"confirmation": "DELETE"}, headers=ALLOWED_ORIGIN
    )
    assert response.status_code == 200
    assert response.json() == {"deactivated": True}
    _assert_cookies_cleared(client, response)
    with repo._connect() as conn:
        row = conn.execute(
            "SELECT is_active, deactivated_at, updated_at FROM users WHERE user_id = %s", (user_id,)
        ).fetchone()
        assert row["is_active"] is False
        assert row["deactivated_at"] == row["updated_at"]
        assert row["deactivated_at"] > datetime.fromisoformat(user["updated_at"])
    assert repo.list_active_sessions(user_id) == []
    for stale_token in (token, peer_token):
        stale_client = TestClient(account_app, cookies={"kizoven_session": stale_token})
        assert stale_client.get("/api/auth/me").status_code == 401
        assert stale_client.get("/api/account").status_code == 401
    assert _login(account_app).status_code == 401
    duplicate = client.post(
        "/api/auth/signup", json={"name": "New Creator", "email": EMAIL, "password": PASSWORD}
    )
    assert duplicate.status_code == 409

    async def fake_exchange(**kwargs):
        return GoogleUserInfo(sub=kwargs["code"], email=EMAIL, name=user["name"], avatar_url=None)

    monkeypatch.setattr("app.auth.routes.exchange_code_for_userinfo", fake_exchange)
    for google_subject in ("linked-google", "unlinked-google"):
        state = repo.create_oauth_state(code_verifier="test-verifier", next_path="/")
        response = client.get(
            "/api/auth/google/callback",
            params={"state": state, "code": google_subject},
            cookies={"kizoven_oauth_state": state},
            follow_redirects=False,
        )
        assert response.status_code == 302
        assert response.headers["location"].endswith("/auth/callback?error=account_disabled")
        assert "kizoven_session" not in response.cookies
    assert jobs.get_job(job_id) == before_job
    assert jobs.get_job_clip(job_id, "clip_01") == before_clip


@pytest.mark.parametrize("headers", [
    {"Origin": "https://untrusted.example"},
    {"Origin": "null"},
    {"Referer": "https://untrusted.example/account"},
])
def test_account_mutations_share_cookie_csrf_guard(account_app, account, headers):
    client, user = account
    [session] = account_app.state.auth_repo.list_active_sessions(user["user_id"])
    for method, path, body in ACCOUNT_MUTATIONS:
        response = client.request(
            method, path.format(session_id=session["session_id"]), json=body, headers=headers
        )
        assert response.status_code == 403
    assert client.get("/api/account").json() == user
    assert _login(account_app).status_code == 200


def test_account_transactions_roll_back_if_revocation_fails(account_app, account, monkeypatch):
    client, user = account
    repo = account_app.state.auth_repo
    _, stored_hash, _ = repo.get_email_credentials(EMAIL)

    def fail(*args, **kwargs):
        raise RuntimeError("session revocation failed")

    with monkeypatch.context() as failure:
        failure.setattr(repo, "_revoke_active_sessions", fail)
        with pytest.raises(RuntimeError, match="session revocation failed"):
            repo.change_email_password(
                user["user_id"], current_password=PASSWORD,
                new_password_hash_fn=lambda: hash_password(NEW_PASSWORD),
                verify_password_fn=verify_password,
            )
        with pytest.raises(RuntimeError, match="session revocation failed"):
            repo.deactivate_account(user["user_id"])

    assert repo.get_email_credentials(EMAIL)[1:] == (stored_hash, True)
    assert client.get("/api/account").json() == user
    assert repo.change_email_password(
        user["user_id"], current_password=PASSWORD,
        new_password_hash_fn=lambda: hash_password(NEW_PASSWORD),
        verify_password_fn=verify_password,
    ) == 1
    assert client.get("/api/account").status_code == 401
    token = _login(account_app, NEW_PASSWORD).cookies["kizoven_session"]
    assert repo.get_active_session_user(token) is not None
    assert repo.deactivate_account(user["user_id"]) == 1
    with pytest.raises(UserInactiveError):
        repo.update_user_profile(user["user_id"], name="Inactive User")
    with pytest.raises(UserInactiveError):
        repo.create_session(user["user_id"])
