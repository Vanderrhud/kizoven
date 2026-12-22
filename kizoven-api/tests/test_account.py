"""Account API and repository integration tests against the isolated test database."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import Mock
from http.cookies import SimpleCookie

import httpx
import pytest
from fastapi.testclient import TestClient

from app.platform.identity.google import GoogleUserInfo
from app.platform.identity.passwords import hash_password, verify_password
from app.platform.identity.store import UserInactiveError
from app.main import create_app
from app.tools.clipper.worker import _sweep_media_cleanup
from app.platform.storage.adapter import R2StorageAdapter
from tests.test_storage_adapter import FakeS3Client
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
        assert cookie["expires"]
        assert not cookie["secure"]
        assert not cookie["domain"]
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


def _delete(client):
    return client.request("DELETE", "/api/account", json={"confirmation": "DELETE"}, headers=ALLOWED_ORIGIN)


def _job(app, job_id, user_id=None, source_type="youtube_url"):
    return app.state.repo.create_job(
        job_id=job_id, source_type=source_type, source_uri="uploads/sample.mp4",
        title="Account deletion test", user_id=user_id, block_defaults=app.state.registry.list_blocks(),
    )


def _r2(app, s3):
    adapter = R2StorageAdapter(
        account_id="test", access_key_id="", secret_access_key="", bucket_name="test",
        s3_client=s3, jobs_dir=app.state.runner.jobs_dir,
    )
    app.state.runner.storage = app.state.storage = adapter
    return adapter


def _google_callback(app, client, monkeypatch, subject):
    async def fake_exchange(**kwargs):
        return GoogleUserInfo(sub=kwargs["code"], email=EMAIL, name="Google Creator", avatar_url=None)

    monkeypatch.setattr("app.platform.identity.routes.exchange_code_for_userinfo", fake_exchange)
    state = app.state.auth_repo.create_oauth_state(code_verifier="test-verifier", next_path="/")
    client.cookies.set("kizoven_oauth_state", state)
    return client.get(
        "/api/auth/google/callback", params={"state": state, "code": subject},
        follow_redirects=False,
    )


@pytest.mark.parametrize("backend", ["local", "r2"])
@pytest.mark.parametrize("reregister_with_google", [False, True])
def test_account_erases_owned_workspace_and_releases_identities(
    account_app, account, monkeypatch, backend, reregister_with_google,
):
    client, user = account
    auth, jobs = account_app.state.auth_repo, account_app.state.repo
    billing = account_app.state.billing
    user_id = user["user_id"]
    old_token = client.cookies["kizoven_session"]
    peer_token, _ = auth.create_session(user_id)
    assert auth.upsert_google_user(
        provider_user_id="linked-google", email=EMAIL, name=user["name"], avatar_url=None,
    ).user_id == user_id
    other_client, other = _signup_client(account_app, name="Other Creator", email="other@example.com")
    other_id = other["user_id"]
    billing.grant(user_id, 15, reason="test", idempotency_key="account-owned-grant")
    billing.grant(other_id, 7, reason="test", idempotency_key="other-grant")

    s3 = FakeS3Client()
    storage = _r2(account_app, s3) if backend == "r2" else account_app.state.storage
    for job_id, owner in (
        ("account_job", user_id), ("account_job_review", user_id), ("account_job_other", other_id),
        ("account_job_legacy", None),
    ):
        _job(account_app, job_id, owner)
        storage.write_json(job_id, "uploads/source.json", {"source": job_id})
        storage.write_json(job_id, "output/manifest.json", {"job": job_id})
        local_ws = account_app.state.runner.jobs_dir / job_id
        local_ws.mkdir(parents=True, exist_ok=True)
        (local_ws / "leftover.mp4").write_bytes(b"video")

    jobs.enqueue_job("account_job")
    jobs.update_job_status("account_job", "in_progress")
    claim = jobs.claim_next_queue_item()
    jobs.complete_queue_item(claim["queue_id"])
    jobs.update_job_status("account_job_review", "awaiting_selection")
    jobs.enqueue_job("account_job_other")
    jobs.save_job_clips("account_job", user_id, [
        {"clip_id": "clip_01", "video_key": "clip_01.mp4", "subtitle_key": "clip_01.ass"},
    ])
    billing.debit(
        user_id, 2, reason="test", idempotency_key="owned-job-debit", job_id="account_job"
    )

    for payload in (None, {}, {"confirmation": "delete"}, {"confirmation": " DELETE "},
                    {"confirmation": None}, {"confirmation": True}, ["DELETE"],
                    {"confirmation": "DELETE", "extra": False}):
        invalid = client.request("DELETE", "/api/account", json=payload, headers=ALLOWED_ORIGIN)
        assert invalid.status_code in (400, 422)
        assert "set-cookie" not in invalid.headers
    assert len(auth.list_active_sessions(user_id)) == 2

    response = _delete(client)
    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": True, "cleanup_pending": False}
    _assert_cookies_cleared(client, response)

    with jobs._connect() as conn:
        for table in ("users", "auth_sessions", "auth_identities", "credit_accounts", "credit_ledger"):
            assert conn.execute(f"SELECT 1 FROM {table} WHERE user_id = %s", (user_id,)).fetchone() is None
        for table in ("jobs", "job_blocks", "job_queue", "job_clips", "job_media_cleanup"):
            assert conn.execute(
                f"SELECT 1 FROM {table} WHERE job_id = ANY(%s)", (["account_job", "account_job_review"],)
            ).fetchone() is None
    for job_id in ("account_job", "account_job_review"):
        assert not (account_app.state.runner.jobs_dir / job_id).exists()
        assert not any(f"/{job_id}/" in key for key in s3.objects)
    for job_id in ("account_job_other", "account_job_legacy"):
        assert jobs.get_job(job_id) is not None
        assert (account_app.state.runner.jobs_dir / job_id / "leftover.mp4").is_file()
        assert storage.read_json(job_id, "output/manifest.json") == {"job": job_id}
    assert other_client.get("/api/auth/me").status_code == 200
    assert other_client.get("/api/billing/balance").json()["balance"] == 7
    assert other_client.get("/api/billing/ledger").json()["entries"][0]["amount"] == 7

    for stale_token in (old_token, peer_token):
        stale_client = TestClient(account_app, cookies={"kizoven_session": stale_token})
        for url in ("/api/auth/me", "/api/account", "/api/billing/balance", "/api/billing/ledger",
                    "/api/jobs", "/api/jobs/account_job", "/api/jobs/account_job/events",
                    "/api/jobs/account_job/artifacts/output/manifest.json"):
            assert stale_client.get(url).status_code == 401, url
        assert _delete(stale_client).status_code == 401
    assert _login(account_app).status_code == 401

    if reregister_with_google:
        callback = _google_callback(account_app, client, monkeypatch, "linked-google")
        assert callback.status_code == 302
        assert "kizoven_session" in callback.cookies
        assert client.get("/api/auth/me").json()["auth_providers"] == ["google"]
    else:
        signup = client.post(
            "/api/auth/signup",
            json={"name": "New Creator", "email": EMAIL.upper(), "password": PASSWORD},
        )
        assert signup.status_code == 201
        callback = _google_callback(account_app, client, monkeypatch, "linked-google")
        assert callback.status_code == 302
        assert client.get("/api/auth/me").json()["auth_providers"] == ["email", "google"]
        assert client.get("/api/auth/me").json()["user_id"] == signup.json()["user_id"]
    assert client.get("/api/auth/me").json()["user_id"] != user_id
    assert client.get("/api/jobs").json() == {
        "jobs": [],
        "limit": 50,
        "has_more": False,
        "next_cursor": None,
    }
    assert client.get("/api/billing/balance").json()["balance"] == 0


@pytest.mark.parametrize("active", [
    "queued", "running", "running_block", "queued_rerender", "claimed_rerender",
    "rendering", "cancelled_live", "writer_guard",
])
def test_account_conflict_preserves_data_and_cookies(account_app, account, active):
    client, user = account
    repo, runner = account_app.state.repo, account_app.state.runner
    job_id, user_id = "job_account_active", user["user_id"]
    _job(account_app, job_id, user_id)
    runner.storage.write_json(job_id, "output/manifest.json", {"ready": True})
    account_app.state.billing.grant(user_id, 1, reason="test", idempotency_key="active-account")
    if active in {"queued", "running"}:
        repo.update_job_status(job_id, active)
    elif active == "running_block":
        with repo._connect() as conn:
            conn.execute("UPDATE job_blocks SET status = 'running' WHERE job_id = %s", (job_id,))
    elif active in {"queued_rerender", "claimed_rerender"}:
        repo.update_job_status(job_id, "completed")
        repo.enqueue_job(job_id, action="rerender_clip:clip_01:renderer", preserve_job_status=True)
        if active == "claimed_rerender":
            assert repo.claim_next_queue_item()["job_id"] == job_id
    elif active == "rendering":
        repo.save_job_clips(
            job_id,
            user_id,
            [
                {
                    "clip_id": "clip_01",
                    "video_key": "clip_01.mp4",
                    "subtitle_key": "clip_01.ass",
                    "render_status": "rendering",
                }
            ],
        )
    elif active == "cancelled_live":
        repo.update_job_status(job_id, "cancelled")
        with runner.job_activity(job_id):
            _assert_active_conflict(client)
        assert _delete(client).status_code == 200
        return
    else:
        repo.set_erasure_guard(job_id, "test-guard", "e2b")
        runner.startup_recover()
    _assert_active_conflict(client)
    assert repo.get_job(job_id)
    assert not repo.media_cleanup_pending([job_id])
    assert runner.storage.read_json(job_id, "output/manifest.json") == {"ready": True}
    assert client.get("/api/billing/balance").json()["balance"] == 1


def _assert_active_conflict(client):
    response = _delete(client)
    assert response.status_code == 409
    assert response.json() == {"detail": "account_has_active_jobs"}
    assert "set-cookie" not in response.headers
    assert client.get("/api/account").status_code == 200


def test_erasure_rolls_back_after_job_and_intent_writes(account_app, account, monkeypatch):
    client, user = account
    jobs = account_app.state.repo
    storage = account_app.state.storage
    job_id = "rollback_job"
    _job(account_app, job_id, user["user_id"])
    storage.write_json(job_id, "output/manifest.json", {"owned": True})
    original = jobs.erase_owned_jobs

    def fail_after_job_erase(conn, *args, **kwargs):
        assert original(conn, *args, **kwargs) == [job_id]
        assert conn.execute("SELECT 1 FROM job_media_cleanup WHERE job_id = %s", (job_id,)).fetchone()
        assert not conn.execute("SELECT 1 FROM jobs WHERE job_id = %s", (job_id,)).fetchone()
        raise RuntimeError("injected erasure failure")

    monkeypatch.setattr(jobs, "erase_owned_jobs", fail_after_job_erase)
    cleanup = Mock()
    monkeypatch.setattr(storage, "delete_job_storage", cleanup)
    response = _delete(TestClient(account_app, cookies=client.cookies, raise_server_exceptions=False))
    assert response.status_code == 500
    assert "set-cookie" not in response.headers
    cleanup.assert_not_called()
    assert client.get("/api/auth/me").status_code == 200
    assert jobs.get_job(job_id)
    assert not jobs.media_cleanup_pending([job_id])
    assert storage.exists(job_id, "output/manifest.json")


def test_pending_account_r2_cleanup_resweeps_late_put_after_restart(account_app, account):
    client, user = account
    job_id, user_id = "r2_pending_job", user["user_id"]
    jobs = account_app.state.repo
    s3 = FakeS3Client()
    storage = _r2(account_app, s3)
    _job(account_app, job_id, user_id, "uploaded_media")
    grant = client.post(f"/api/jobs/{job_id}/upload-url", json={"expires_sec": 60})
    assert grant.status_code == 200
    key = grant.json()["object_key"]
    s3.put_object(Bucket="test", Key=key, Body=b"original")
    storage.write_json(job_id, "output/manifest.json", {"clip": True})
    response = _delete(client)
    assert response.status_code == 202
    assert response.json() == {"deleted": True, "cleanup_pending": True}
    _assert_cookies_cleared(client, response)
    assert not s3.objects
    assert jobs.media_cleanup_pending([job_id])
    with jobs._connect() as conn:
        cleanup = conn.execute("SELECT * FROM job_media_cleanup WHERE job_id = %s", (job_id,)).fetchone()
        assert cleanup["error_category"] == "r2_put_quiescence_unknown"
        assert cleanup["put_expires_at"] > datetime.now(timezone.utc)
        assert "upload_url" not in cleanup

    restarted = create_app(account_app.state.settings)
    try:
        s3.put_object(Bucket="test", Key=key, Body=b"late PUT")
        storage = _r2(restarted, s3)
        clock = lambda: cleanup["put_expires_at"] + timedelta(minutes=10)
        assert _sweep_media_cleanup(
            restarted.state.repo, storage, restarted.state.runner.jobs_dir, job_ids=[job_id], clock=clock,
        )
        assert not s3.objects
        assert restarted.state.repo.media_cleanup_pending([job_id])
    finally:
        restarted.state.repo.close()


@pytest.mark.parametrize("request_kind", ["login", "google_link", "balance", "grant"])
def test_old_account_requests_lose_to_committed_erasure(
    account_app, account, monkeypatch, request_kind,
):
    client, user = account
    auth, billing = account_app.state.auth_repo, account_app.state.billing
    captured = Event()
    release = Event()

    def delay(original):
        def blocked(*args, **kwargs):
            captured.set()
            assert release.wait(5)
            return original(*args, **kwargs)
        return blocked

    stale_client = TestClient(account_app, cookies=client.cookies)
    if request_kind == "login":
        monkeypatch.setattr(auth, "create_session", delay(auth.create_session))
        call = lambda: _login(account_app)
    elif request_kind == "google_link":
        previous = auth._lock_active_user
        blocked = delay(previous)
        monkeypatch.setattr(
            auth, "_lock_active_user",
            lambda conn, uid, sid=None: (previous if sid else blocked)(conn, uid, sid),
        )
        call = lambda: _google_callback(account_app, stale_client, monkeypatch, "google-race")
    elif request_kind == "balance":
        monkeypatch.setattr(billing, "get_balance", delay(billing.get_balance))
        call = lambda: stale_client.get("/api/billing/balance")
    else:
        monkeypatch.setattr(billing, "grant_by_email", delay(billing.grant_by_email))
        call = lambda: billing.grant_by_email(EMAIL, 5, "racing grant")

    with ThreadPoolExecutor() as pool:
        stale = pool.submit(call)
        try:
            assert captured.wait(5)
            assert _delete(client).status_code == 200
        finally:
            release.set()
        if request_kind == "grant":
            with pytest.raises(ValueError, match="Unknown user email"):
                stale.result(5)
        elif request_kind == "google_link":
            result = stale.result(5)
            assert result.status_code == 302 and "error=" in result.headers["location"]
            assert "kizoven_session" not in result.cookies
        else:
            assert stale.result(5).status_code == 401
    assert auth.get_user_by_id(user["user_id"]) is None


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
    with repo._connect() as conn:
        conn.execute(
            "UPDATE users SET is_active = FALSE, deactivated_at = NOW() WHERE user_id = %s",
            (user["user_id"],),
        )
    assert _login(account_app, NEW_PASSWORD).status_code == 401
    with pytest.raises(UserInactiveError):
        repo.update_user_profile(user["user_id"], name="Inactive User")
    with pytest.raises(UserInactiveError):
        repo.create_session(user["user_id"])


def test_startup_worker_retries_pending_cleanup_after_storage_failure(account_app, account, monkeypatch):
    client, user = account
    jobs, storage = account_app.state.repo, account_app.state.storage
    job_id = "pending_on_restart"
    _job(account_app, job_id, user["user_id"])
    storage.write_json(job_id, "output/manifest.json", {"exists": True})

    with monkeypatch.context() as faults:
        faults.setattr(storage, "delete_job_storage", Mock(side_effect=OSError("offline")))
        deleted = _delete(client)
        assert deleted.status_code == 202
        assert deleted.json() == {"deleted": True, "cleanup_pending": True}
        _assert_cookies_cleared(client, deleted)
        assert storage.exists(job_id, "output/manifest.json")
        assert jobs.get_job(job_id) is None
    with jobs._connect() as conn:
        assert conn.execute(
            "UPDATE job_media_cleanup SET next_attempt_at = NOW() WHERE job_id = %s RETURNING error_category",
            (job_id,),
        ).fetchone() == {"error_category": "media_sweep_failed"}

    restarted = create_app(account_app.state.settings)
    finished = Event()
    original = restarted.state.repo.finish_media_cleanup

    def observe_finish(claim, **kwargs):
        original(claim, **kwargs)
        if claim.job_id == job_id:
            finished.set()

    monkeypatch.setattr(restarted.state.repo, "finish_media_cleanup", observe_finish)
    with TestClient(restarted):
        assert finished.wait(5)
        assert not restarted.state.repo.media_cleanup_pending([job_id])
        assert not restarted.state.storage.exists(job_id, "output/manifest.json")
