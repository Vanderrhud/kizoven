"""Media grant contracts exercised with local files and a stubbed R2 client."""

import asyncio
import base64
import hashlib
import hmac
import json
import re
import runpy
import secrets
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import anyio.to_thread
import httpx
import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI
from pydantic import ValidationError

from app.tools.clipper import worker
from app.platform import config
from app.platform.storage.media_grants import MediaCORSMiddleware, MediaGrant, sign_media_grant
from app.tools.clipper.routes import router
from app.platform.identity.store import AuthenticatedUser, hash_session_token
from app.platform.config import Settings
from app.tools.clipper.runner import JobRunner
from app.platform.storage.adapter import LocalStorageAdapter, R2StorageAdapter
from app.tools.clipper.db import JobRecordNotFoundError

PLAYBACK = "/api/jobs/job/clips/clip-1/playback-grant"
DOWNLOAD = "/api/jobs/job/clips/clip-1/download-grant"
EDITOR = "/api/jobs/job/clips/clip-1/editor"
ARTIFACT = "/api/jobs/job/artifacts"
MEDIA = bytes(range(40))
ORIGIN = "https://workspace.example"


class _MediaRepository:
    def __init__(self):
        self.deleted = False
        self.revoked = False
        self.clip = {
            "title": 'A "quoted" / \\ clip\r\n title',
            "video_key": "outputs/jobs/job/output/rendered.mp4",
            "poster_key": "output/clip-1.jpg",
        }

    @contextmanager
    def locked_job(self, job_id, *, user_id):
        if user_id != "owner" or self.get_job(job_id) is None:
            raise JobRecordNotFoundError(job_id)
        yield self, self.get_job(job_id)

    def execute(self, sql, args):
        if "auth_sessions" in sql:
            row = None if self.revoked or args != (hash_session_token("owner-cookie"), "owner") else {"active": 1}
        else:
            assert "FROM job_clips" in sql
            row = self.clip if args == ("job", "clip-1") else None
        return SimpleNamespace(fetchone=lambda: row)

    def get_job(self, job_id):
        if job_id == "job" and not self.deleted:
            return {"user_id": "owner", "job_config": {}, "analysis_status": "completed", "clips": []}
        return None

    def get_job_for_user(self, job_id, user_id):
        return self.get_job(job_id) if user_id == "owner" else None

    def get_job_clip(self, job_id, clip_id):
        return self.clip if (job_id, clip_id) == ("job", "clip-1") else None


@pytest.fixture
def media_app(tmp_path, monkeypatch):
    # Run synchronous ASGI work inline so these tests also run in sandboxes
    # that block the event loop's cross-thread wakeup socket.
    async def run_inline(func, *args, **kwargs):
        return func(*args)

    monkeypatch.setattr(anyio.to_thread, "run_sync", run_inline)
    app = FastAPI()
    app.add_middleware(MediaCORSMiddleware, origins=[ORIGIN])
    app.include_router(router)
    app.state.settings = Settings(_env_file=None)
    app.state.media_grant_key = secrets.token_bytes(32)
    repo = _MediaRepository()
    local = LocalStorageAdapter(tmp_path)
    app.state.runner = SimpleNamespace(
        repo=repo, storage=local, jobs_dir=tmp_path, export_summary=JobRunner.export_summary,
    )
    users = {
        f"{uid}-cookie": AuthenticatedUser(uid, f"{uid}@example.com", uid, None, ("email",))
        for uid in ("owner", "other")
    }

    def active_session(token, *, touch):
        return ({}, users[token]) if token in users else None

    app.state.auth_repo = SimpleNamespace(get_active_session_user=active_session)
    for rel, data in {
        "output/rendered.mp4": MEDIA,
        "output/clip-1.jpg": b"poster",
        "clips_raw/clip-1.mp4": b"clean",
    }.items():
        target = tmp_path / "job" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return app


class _ASGIClient:
    def __init__(self, app, user):
        self.app = app
        self.cookies = {app.state.settings.auth_cookie_name: f"{user}-cookie"} if user else {}

    def _request(self, method, url, **kwargs):
        async def request():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app), base_url="http://testserver", cookies=self.cookies,
            ) as client:
                return await client.request(method, url, **kwargs)

        return asyncio.run(request())

    def post(self, url, **kwargs):
        return self._request("POST", url, **kwargs)

    def get(self, url, **kwargs):
        return self._request("GET", url, **kwargs)

    def head(self, url, **kwargs):
        return self._request("HEAD", url, **kwargs)

    def options(self, url, **kwargs):
        return self._request("OPTIONS", url, **kwargs)


def _client(app, user=None):
    return _ASGIClient(app, user)


def test_settings_allow_time_to_renew():
    settings = Settings(_env_file=None)
    assert settings.media_playback_grant_ttl_sec == 900
    assert settings.media_download_grant_ttl_sec == 300
    assert settings.media_grant_secret == ""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, media_playback_grant_ttl_sec=1)


def test_create_app_uses_instance_keys_and_configured_secret(monkeypatch, tmp_path):
    settings = Settings(_env_file=None, embedded_worker=False, static_dir=tmp_path)
    runner = SimpleNamespace(repo=None, billing=None, registry=None, storage=None, compute=None)
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr(worker, "create_job_runtime", lambda *args, **kwargs: (runner, None))
    main = runpy.run_path(str(Path(__file__).resolve().parents[1] / "app/main.py"))
    first = main["app"].state.media_grant_key
    second = main["create_app"](settings).state.media_grant_key
    assert len(first) == len(second) == 32
    assert first != second
    configured = settings.model_copy(update={"media_grant_secret": "test-configured-key"})
    assert main["create_app"](configured).state.media_grant_key == b"test-configured-key"


def test_owner_playback_variants_use_cookie_free_urls(media_app):
    owner = _client(media_app, "owner")
    anonymous = _client(media_app)
    for request_options, variant, content, content_type in (
        ({}, "rendered", MEDIA, "video/mp4"),
        ({"json": {"variant": "clean"}}, "clean", b"clean", "video/mp4"),
        ({"params": {"variant": "poster"}}, "poster", b"poster", "image/jpeg"),
        ({"json": {"variant": "poster"}, "params": {"variant": "clean"}}, "poster", b"poster", "image/jpeg"),
    ):
        result = owner.post(PLAYBACK, **request_options)
        assert result.status_code == 200
        grant = result.json()
        assert grant["variant"] == variant
        assert grant["content_type"] == content_type
        assert grant["supports_range"] is True
        assert grant["cross_origin"] == "anonymous"
        assert grant["expires_in_sec"] == 900
        assert grant["renew_after_sec"] == 675
        assert 0 < grant["renew_after_sec"] < grant["expires_in_sec"]
        streamed = anonymous.get(grant["url"], headers={"Origin": ORIGIN})
        assert streamed.status_code == 200
        assert streamed.content == content
        assert streamed.headers["Content-Length"] == str(len(content))
        assert streamed.headers["Content-Type"] == content_type
        assert streamed.headers["Content-Disposition"] == "inline"
        assert streamed.headers["Accept-Ranges"] == "bytes"
        assert streamed.headers["Cache-Control"] == "private, no-store"
        assert streamed.headers["Access-Control-Allow-Origin"] == "*"
        assert "Access-Control-Allow-Credentials" not in streamed.headers


def test_suffix_range_allows_anonymous_cors_preflight(media_app):
    url = _client(media_app, "owner").post(PLAYBACK).json()["url"]
    preflight = _client(media_app).options(url, headers={
        "Origin": "https://another.example",
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "Range",
    })
    assert preflight.status_code == 200
    assert preflight.headers["Access-Control-Allow-Origin"] == "*"
    assert "Access-Control-Allow-Credentials" not in preflight.headers


@pytest.mark.parametrize("endpoint", [PLAYBACK, DOWNLOAD])
def test_grant_requires_owner_and_current_session(media_app, endpoint):
    owner = _client(media_app, "owner")
    assert _client(media_app).post(endpoint).status_code == 401
    assert _client(media_app, "other").post(endpoint).status_code == 404
    assert owner.post(endpoint, headers={"Origin": "https://untrusted.example"}).status_code == 403
    media_app.state.runner.repo.revoked = True
    assert owner.post(endpoint).status_code == 401


@pytest.mark.parametrize("variant, rel", [
    ("rendered", "output/rendered.mp4"),
    ("clean", "clips_raw/clip-1.mp4"),
    ("poster", "output/clip-1.jpg"),
])
def test_missing_variant_returns_404(media_app, variant, rel):
    (media_app.state.runner.jobs_dir / "job" / rel).unlink()
    owner = _client(media_app, "owner")
    assert owner.post(PLAYBACK, json={"variant": variant}).status_code == 404
    if variant != "poster":
        assert owner.post(DOWNLOAD, params={"variant": variant}).status_code == 404


def test_rendered_fallback_and_download_attachment(media_app):
    runner = media_app.state.runner
    runner.repo.clip["video_key"] = None
    (runner.jobs_dir / "job/output/rendered.mp4").rename(runner.jobs_dir / "job/output/clip-1.mp4")
    owner = _client(media_app, "owner")
    response = owner.post(DOWNLOAD, json={"variant": "rendered"})
    assert response.status_code == 200
    grant = response.json()
    assert grant["expires_in_sec"] == 300
    assert grant["disposition"] == "attachment"
    assert grant["content_type"] == "video/mp4"
    assert re.fullmatch(r"[a-zA-Z0-9_-]+\.mp4", grant["filename"])
    assert grant["filename"].endswith("-clip-1.mp4")
    streamed = _client(media_app).get(grant["url"])
    assert streamed.content == MEDIA
    assert streamed.headers["Content-Disposition"] == f'attachment; filename="{grant["filename"]}"'
    clean = owner.post(DOWNLOAD, params={"variant": "clean"}).json()
    assert _client(media_app).get(clean["url"]).content == b"clean"
    assert owner.post(DOWNLOAD, json={"variant": "poster"}).status_code == 422


@pytest.mark.parametrize("header, bounds", [
    (None, None),
    ("bytes=0-15", (0, 15)),
    ("bytes=5-", (5, 39)),
    ("bytes=-3", (37, 39)),
    ("bytes=-99", (0, 39)),
    ("bytes=39-100", (39, 39)),
    ("bytes=40-", ()),
    ("bytes=4-1", ()),
    ("bytes=-0", ()),
    ("bytes=-", ()),
    ("bytes=0-1,3-4", ()),
    ("bytes=0-1\N{SUPERSCRIPT TWO}", ()),
    ("items=0-1", ()),
    ("", ()),
])
def test_range_and_head_headers(media_app, header, bounds):
    url = _client(media_app, "owner").post(PLAYBACK).json()["url"]
    anonymous = _client(media_app)
    headers = [] if header is None else [(b"range", header.encode("latin-1"))]
    get = anonymous.get(url, headers=headers)
    head = anonymous.head(url, headers=headers)
    assert get.status_code == head.status_code
    assert get.headers == head.headers
    assert head.content == b""
    if bounds is None:
        assert get.status_code == 200
        assert get.content == MEDIA
        assert "Content-Range" not in get.headers
    elif bounds:
        start, end = bounds
        assert get.status_code == 206
        assert get.headers["Content-Range"] == f"bytes {start}-{end}/{len(MEDIA)}"
        assert get.headers["Content-Length"] == str(end - start + 1)
        assert get.content == MEDIA[start:end + 1]
    else:
        assert get.status_code == 416
        assert get.headers["Content-Range"] == f"bytes */{len(MEDIA)}"
        assert get.content == b""


def test_tokens_reject_tampering_expiration_and_deleted_jobs(media_app):
    url = _client(media_app, "owner").post(PLAYBACK).json()["url"]
    anonymous = _client(media_app)
    payload, signature = url.rsplit(".", 1)
    tampered = f"{payload}.{'A' if signature[0] != 'A' else 'B'}{signature[1:]}"
    assert anonymous.get(tampered).status_code == 401
    grant = MediaGrant("job", "output/rendered.mp4", "inline", "", "video/mp4", int(time.time()))
    key = media_app.state.media_grant_key
    expired = sign_media_grant(grant, key)
    assert anonymous.get(f"/api/media/stream/{expired}").status_code == 401
    wrong_key = sign_media_grant(replace(grant, exp=grant.exp + 60), secrets.token_bytes(32))
    assert anonymous.get(f"/api/media/stream/{wrong_key}").status_code == 401
    media_app.state.runner.repo.deleted = True
    assert anonymous.get(url).status_code == 404


def test_media_paths_block_staging_and_escape(media_app):
    runner = media_app.state.runner
    target = runner.jobs_dir / "job/output/rendered.mp4"
    attempts = runner.jobs_dir / "job/attempts"
    attempts.mkdir()
    staged = attempts / "staged.mp4"
    staged.write_bytes(MEDIA)
    outside = runner.jobs_dir / "outside.mp4"
    outside.write_bytes(MEDIA)
    owner = _client(media_app, "owner")
    anonymous = _client(media_app)
    url = owner.post(PLAYBACK).json()["url"]

    target.unlink()
    target.symlink_to(staged)
    assert owner.post(PLAYBACK).status_code == 404
    assert anonymous.get(url).status_code == 404
    target.unlink()
    target.symlink_to(outside)
    assert owner.post(PLAYBACK).status_code == 404
    assert anonymous.get(url).status_code == 404

    for job_id, path in (
        ("job", "attempts/staged.mp4"),
        ("job", "../outside.mp4"),
        ("job", "/outside.mp4"),
        ("../job", "output/rendered.mp4"),
    ):
        # Even a correctly signed payload must pass claim validation when served.
        claims = dict(j=job_id, p=path, d="inline", f="", c="video/mp4", exp=int(time.time()) + 60)
        payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=")
        signature = hmac.digest(media_app.state.media_grant_key, payload, hashlib.sha256)
        token = (payload + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")).decode()
        assert anonymous.get(f"/api/media/stream/{token}").status_code == 401

    for key in ("attempts/staged.mp4", "outputs/jobs/other/output/rendered.mp4", "outputs/jobs/job"):
        runner.repo.clip["video_key"] = key
        assert owner.post(PLAYBACK).status_code == 404


def test_editor_reports_clean_video_and_legacy_json_remains_available(media_app):
    runner = media_app.state.runner
    runner.storage.write_json("job", "02_transcript.json", {
        "provider": "test", "language": "en", "stage": "word_precise",
        "segments": [{"id": "s1", "start": 0, "end": 1, "text": "test"}],
    })
    plan = {
        "provider": "test", "model": "test",
        "clips": [{
            "clip_id": "clip-1", "title": "Title", "hook": "Hook", "virality_score": 70,
            "start": 0, "end": 1, "segment_ids": ["s1"],
        }],
    }
    runner.storage.write_json("job", "03_clips_plan.json", plan)
    owner = _client(media_app, "owner")
    assert owner.get(f"{ARTIFACT}/03_clips_plan.json").json() == plan
    assert _client(media_app).get(f"{ARTIFACT}/03_clips_plan.json").status_code == 401
    assert owner.get(EDITOR).json()["clean_video_available"] is True
    (runner.jobs_dir / "job/clips_raw/clip-1.mp4").unlink()
    assert owner.get(EDITOR).json()["clean_video_available"] is False


def test_r2_grants_use_direct_presigned_params_and_check_fresh_existence(media_app):
    s3 = Mock()
    s3.generate_presigned_url.return_value = "https://media.example/presigned"
    storage = R2StorageAdapter(
        account_id="", access_key_id="", secret_access_key="", bucket_name="clips", s3_client=s3,
    )
    media_app.state.runner.storage = storage
    owner = _client(media_app, "owner")
    assert owner.post(PLAYBACK, params={"variant": "clean"}).json()["url"] == s3.generate_presigned_url.return_value
    s3.generate_presigned_url.assert_called_once_with(
        "get_object", Params={
            "Bucket": "clips", "Key": "temp/jobs/job/clips_raw/clip-1.mp4",
            "ResponseContentDisposition": "inline", "ResponseContentType": "video/mp4",
        }, ExpiresIn=900,
    )
    download = owner.post(DOWNLOAD).json()
    s3.generate_presigned_url.assert_called_with(
        "get_object", Params={
            "Bucket": "clips", "Key": "outputs/jobs/job/output/rendered.mp4",
            "ResponseContentDisposition": f'attachment; filename="{download["filename"]}"',
            "ResponseContentType": "video/mp4",
        }, ExpiresIn=300,
    )
    legacy = owner.get(f"{ARTIFACT}/output/rendered.mp4", follow_redirects=False)
    assert legacy.status_code == 307
    s3.generate_presigned_url.assert_called_with(
        "get_object", Params={"Bucket": "clips", "Key": "outputs/jobs/job/output/rendered.mp4"}, ExpiresIn=3600,
    )
    storage.update_artifact_cache("job", ["output/rendered.mp4"])
    s3.head_object.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadObject")
    assert owner.post(PLAYBACK).status_code == 404


def test_db_grants_use_real_session_and_job_records(tmp_path):
    from fastapi.testclient import TestClient

    from tests.test_api import _issue_auth_cookies, _make_app

    app = _make_app(tmp_path)
    repo = app.state.repo
    try:
        owner, user = _issue_auth_cookies(app, credits=0)
        other, _ = _issue_auth_cookies(app, email="other@example.com", credits=0)
        repo.create_job(
            job_id="job", source_type="uploaded_media", source_uri="uploads/input.mp4", title="Job",
            block_defaults=[], user_id=user.user_id,
        )
        repo.save_job_clips("job", user.user_id, [{
            "clip_id": "clip-1", "title": "Saved clip", "duration_sec": 1,
            "video_key": "output/published.mp4", "subtitle_key": "output/clip-1.ass",
        }])
        target = app.state.runner.jobs_dir / "job/output/published.mp4"
        target.parent.mkdir(parents=True)
        target.write_bytes(MEDIA)
        assert TestClient(app, cookies=other).post(PLAYBACK).status_code == 404
        response = TestClient(app, cookies=owner).post(PLAYBACK)
        assert response.status_code == 200
        url = response.json()["url"]
        anonymous = TestClient(app)
        assert anonymous.get(url, headers={"Range": "bytes=0-15"}).content == MEDIA[:16]
        repo.delete_job("job")
        assert anonymous.get(url).status_code == 404
    finally:
        repo.close()
