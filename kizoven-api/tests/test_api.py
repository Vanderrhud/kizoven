"""API, zero-disk R2 artifact serving, `1 User = 1 Active Job`, `job_clips`, SSE, Review Mode, and workbench UI tests."""

import asyncio
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.tools.clipper.routes import router
from app.platform.identity.dependencies import get_current_user
from app.platform.identity.passwords import hash_password
from app.platform.identity.store import AuthenticatedUser
from app.tools.clipper.blocks.stubs import (
    StubClipFetcherAdapter,
    StubCuratorAdapter,
    StubIngestorAdapter,
    StubReframerAdapter,
    StubRendererAdapter,
    StubTranscriberAdapter,
    create_default_registry,
)
from app.platform.config import Settings
from app.main import create_app
from app.tools.clipper.runner import (
    JobNotFoundError,
    JobRunner,
    UnknownBlockError,
    UserActiveJobLimitError,
    WorkerBusyError,
)
from app.platform.storage.adapter import R2StorageAdapter
from app.tools.clipper.db import JobRepository
from tests.test_storage_adapter import FakeS3Client

TEST_POSTGRES_URL = "postgresql://autoclipper:autoclipper@127.0.0.1:5432/autoclipper_test"


def _create_sample_mp4(path: Path) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:d=1.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.5",
            "-shortest",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _create_sample_mp3(path: Path) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.5",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _make_app(tmp_path: Path):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        jobs_dir=tmp_path / "jobs",
        database_url=TEST_POSTGRES_URL,
        storage_backend="local",
        compute_backend="local",
        min_source_duration_sec=1.0,
        static_dir=Path("static"),
    )
    app = create_app(settings)
    app.state.repo.clear_all()
    app.state.auth_repo.clear_all()
    return app


def _issue_auth_cookies(
    app: FastAPI,
    *,
    email: str = "owner@example.com",
    name: str = "Test Owner",
    credits: int = 5000,
) -> tuple[dict[str, str], AuthenticatedUser]:
    user = app.state.auth_repo.create_email_user(
        email=email,
        name=name,
        password_hash=hash_password("strongpass123"),
    )
    if credits:
        app.state.billing.grant(
            user.user_id, credits, reason="test_funding", idempotency_key=f"test:{user.user_id}"
        )
    raw_token, _session = app.state.auth_repo.create_session(user.user_id)
    cookie_name = app.state.settings.auth_cookie_name
    return {cookie_name: raw_token}, user


def _make_authed_client(
    app: FastAPI,
    *,
    email: str = "owner@example.com",
    name: str = "Test Owner",
) -> tuple[TestClient, AuthenticatedUser]:
    cookies, user = _issue_auth_cookies(app, email=email, name=name)
    return TestClient(app, cookies=cookies), user


def test_db_repository_crud() -> None:
    repo = JobRepository(database_url=TEST_POSTGRES_URL)
    try:
        repo.clear_all()
        registry = create_default_registry()

        created = repo.create_job(
            job_id="job_db_01",
            source_type="youtube_url",
            source_uri="https://youtu.be/demo",
            title="Demo Podcast",
            block_defaults=registry.list_blocks(),
        )
        assert created["status"] == "created"
        assert len(created["blocks"]) == 6
        assert all(b["status"] == "pending" for b in created["blocks"])

        repo.update_block_state(
            job_id="job_db_01",
            block_name="ingestor",
            status="completed",
        )
        fetched = repo.get_job("job_db_01")
        assert fetched is not None
        assert fetched["blocks"][0]["status"] == "completed"

        all_jobs = repo.list_jobs()
        assert len(all_jobs) == 1

        assert repo.delete_job("job_db_01") is True
        assert repo.get_job("job_db_01") is None
    finally:
        repo.close()


def test_health_blocks_and_job_lifecycle(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    try:
        client, authed_user = _make_authed_client(app)

        health = client.get("/api/health")
        assert health.status_code == 200
        hdata = health.json()
        assert hdata["status"] == "ok"
        assert hdata["db_backend"] == "postgres"
        assert hdata["storage_backend"] == "local"
        assert hdata["compute_backend"] == "local"
        assert hdata["blocks_registered"] == 6
        assert hdata["busy"] is False
        assert hdata["disk_free_mb"] > 0

        blocks = client.get("/api/blocks")
        assert blocks.status_code == 200
        blocks_list = blocks.json()["blocks"]
        assert len(blocks_list) == 6
        assert blocks_list[0]["active_adapter"] == "ytdlp_local_ingestor"

        bad = client.post(
            "/api/jobs", json={"source_type": "youtube_url", "source_uri": "   "}
        )
        assert bad.status_code == 422

        sample_video = _create_sample_mp4(tmp_path / "episode_terbaru.mp4")
        res = client.post(
            "/api/jobs",
            json={
                "source_type": "uploaded_media",
                "source_uri": "episode_terbaru.mp4",
                "user_id": "user_01",
                "min_clip_sec": 15.0,
                "max_clip_sec": 30.0,
                "job_config": {
                    "framing_mode": "fit_blur",
                    "subtitle_preset": "clean_karaoke",
                    "max_clips": 3,
                },
            },
        )
        assert res.status_code == 201
        job = res.json()
        job_id = job["job_id"]
        assert job["status"] == "created"
        assert job["expires_at"] is not None
        assert job["user_id"] == authed_user.user_id

        up_res = client.post(
            f"/api/jobs/{job_id}/upload-url", json={"filename": "upload.mp4"}
        )
        assert up_res.status_code == 200
        assert up_res.json()["backend"] == "local"

        uploaded = client.put(
            f"/api/jobs/{job_id}/upload-local",
            params={"filename": "episode_terbaru.mp4"},
            content=sample_video.read_bytes(),
        )
        assert uploaded.status_code == 200

        assert client.get("/api/jobs/job_unknown").status_code == 404

        premature = client.post(f"/api/jobs/{job_id}/run/curator")
        assert premature.status_code == 400
        assert "02_transcript.json" in premature.json()["detail"]

        r1 = client.post(f"/api/jobs/{job_id}/run/ingestor")
        assert r1.status_code == 200
        r1_data = r1.json()
        assert r1_data["title"] == "episode_terbaru"
        assert "01_meta.json" in r1_data["artifacts"]

        meta = client.get(f"/api/jobs/{job_id}/artifacts/01_meta.json")
        assert meta.status_code == 200
        assert meta.json()["ingest_mode"] == "audio_first"

        traversal = client.get(f"/api/jobs/{job_id}/artifacts/../../etc/passwd")
        assert traversal.status_code in (400, 404)

        app.state.registry.register(StubTranscriberAdapter(), activate=True)
        app.state.registry.register(StubCuratorAdapter(), activate=True)
        app.state.registry.register(StubClipFetcherAdapter(), activate=True)
        app.state.registry.register(StubReframerAdapter(), activate=True)
        app.state.registry.register(StubRendererAdapter(), activate=True)

        r_all = client.post(f"/api/jobs/{job_id}/run-all")
        assert r_all.status_code == 200
        final_job = r_all.json()
        assert final_job["status"] == "completed"
        assert all(b["status"] == "completed" for b in final_job["blocks"])
        assert "06_render_manifest.json" in final_job["artifacts"]
        assert len(final_job["clips"]) == 1
        assert final_job["telemetry"]["stt_provider"] == "stub_deepgram"
        assert final_job["telemetry"]["llm_provider"] == "stub_llm"

        # Fast-history endpoint /api/clips scoped to authenticated user
        clips_resp = client.get("/api/clips")
        assert clips_resp.status_code == 200
        assert len(clips_resp.json()["clips"]) == 1

        sse_res = client.get(f"/api/jobs/{job_id}/events?once=true")
        assert sse_res.status_code == 200
        assert "event: job_update" in sse_res.text
        latest_event_id = app.state.repo.get_latest_job_event_id(job_id)
        assert latest_event_id > 0
        assert sse_res.text.startswith(f"id: {latest_event_id}\n")

        deleted = client.delete(f"/api/jobs/{job_id}")
        assert deleted.status_code == 200
        assert not (tmp_path / "jobs" / job_id).exists()
        assert client.get(f"/api/jobs/{job_id}").status_code == 404
    finally:
        app.state.repo.close()


def test_uploaded_media_api_confines_uploads(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)
        for uri in ("/etc/passwd", "../other/a.mp4", "~/a.mp4", "http://127.0.0.1/a.mp4"):
            response = client.post("/api/jobs", json={"source_type": "uploaded_media", "source_uri": uri})
            assert response.status_code == 400, uri

        created = client.post(
            "/api/jobs", json={"source_type": "uploaded_media", "source_uri": "episode.mp4"}
        )
        assert created.status_code == 201
        assert created.json()["source_uri"] == "uploads/episode.mp4"
        job_id = created.json()["job_id"]
        job_url = f"/api/jobs/{job_id}"

        for filename in ("../01_meta.json", "sub/file.mp4"):
            assert client.post(f"{job_url}/upload-url", json={"filename": filename}).status_code == 400
            assert client.put(f"{job_url}/upload-local", params={"filename": filename}).status_code == 400

        job_dir = app.state.runner.jobs_dir / job_id
        root_meta = job_dir / "01_meta.json"
        job_dir.mkdir()
        root_meta.write_bytes(b"original metadata")
        uploaded = client.put(
            f"{job_url}/upload-local", params={"filename": "01_meta.json"}, content=b"upload bytes"
        )
        assert uploaded.status_code == 200
        assert uploaded.json() == {
            "uploaded": True, "filename": "01_meta.json", "source_uri": "uploads/01_meta.json"
        }
        assert root_meta.read_bytes() == b"original metadata"
        assert (job_dir / "uploads" / "01_meta.json").read_bytes() == b"upload bytes"

        youtube = client.post(
            "/api/jobs",
            json={"source_type": "youtube_url", "source_uri": "https://youtu.be/video"},
        )
        assert youtube.status_code == 201
        youtube_url = f"/api/jobs/{youtube.json()['job_id']}"
        assert client.post(f"{youtube_url}/upload-url", json={"filename": "video.mp4"}).status_code == 400
        assert client.put(f"{youtube_url}/upload-local", params={"filename": "video.mp4"}).status_code == 400
    finally:
        app.state.repo.close()


def test_r2_zero_disk_mode_ram_json_and_307_redirect(tmp_path: Path) -> None:
    fake_s3 = FakeS3Client()
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        jobs_dir=tmp_path / "jobs",
        database_url=TEST_POSTGRES_URL,
        storage_backend="r2",
        r2_account_id="acc",
        r2_access_key_id="key",
        r2_secret_access_key="sec",
        r2_bucket_name="autoclipper",
        compute_backend="local",
        static_dir=Path("static"),
    )
    app = create_app(settings)
    try:
        app.state.repo.clear_all()
        app.state.auth_repo.clear_all()
        r2 = R2StorageAdapter(
            account_id="acc",
            access_key_id="key",
            secret_access_key="sec",
            bucket_name="autoclipper",
            s3_client=fake_s3,
        )
        app.state.storage = r2
        app.state.runner.storage = r2

        client, _ = _make_authed_client(app, email="r2@example.com")
        assert client.get("/api/health").status_code == 200

        res = client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://youtu.be/zero_disk",
                "user_id": "user_r2",
            },
        )
        assert res.status_code == 201
        job_id = res.json()["job_id"]

        # True Zero-Disk: neither data/ nor jobs/ was created on VPS disk
        assert not (tmp_path / "data").exists()
        assert not (tmp_path / "jobs").exists()

        # Seed JSON & MP4 directly in R2
        r2.write_json(job_id, "01_meta.json", {"title": "In RAM"})
        tmp_mp4 = tmp_path / "clip.mp4"
        tmp_mp4.write_bytes(b"mp4bytes")
        r2.save_file(job_id, "output/clip_01.mp4", tmp_mp4)

        json_res = client.get(f"/api/jobs/{job_id}/artifacts/01_meta.json")
        assert json_res.status_code == 200
        assert json_res.json() == {"title": "In RAM"}
        assert not (tmp_path / "jobs").exists()

        mp4_res = client.get(
            f"/api/jobs/{job_id}/artifacts/output/clip_01.mp4",
            follow_redirects=False,
        )
        assert mp4_res.status_code == 307
        assert "r2.example.com" in mp4_res.headers["location"]
        assert not (tmp_path / "jobs").exists()
    finally:
        app.state.repo.close()


def test_user_id_isolation_active_limit_and_duplicate_guard(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    try:
        alice_client, alice = _make_authed_client(
            app, email="alice@example.com", name="Alice"
        )
        bob_client, bob = _make_authed_client(
            app, email="bob@example.com", name="Bob"
        )

        r1 = alice_client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://youtu.be/one",
                "user_id": "spoofed-alice",
            },
        )
        assert r1.status_code == 201
        assert r1.json()["user_id"] == alice.user_id
        job1 = r1.json()["job_id"]

        # Duplicate submit for same user & source_uri within window -> 200 deduplicated
        dup = alice_client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://youtu.be/one",
            },
        )
        assert dup.status_code == 200
        assert dup.json()["job_id"] == job1
        assert dup.json()["deduplicated"] is True

        # Different authenticated user -> allowed as separate job
        r_bob = bob_client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://youtu.be/one",
            },
        )
        assert r_bob.status_code == 201
        assert r_bob.json()["user_id"] == bob.user_id
        assert r_bob.json()["job_id"] != job1

        # GET /api/jobs always scopes to authenticated user (even if ?user_id=... is passed)
        alice_jobs = alice_client.get(f"/api/jobs?user_id={bob.user_id}").json()["jobs"]
        assert len(alice_jobs) == 1
        assert alice_jobs[0]["user_id"] == alice.user_id

        # Alice creates a second job with a different URL, then tries to run while job1 is running -> 409
        r2 = alice_client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://youtu.be/two",
            },
        )
        assert r2.status_code == 201
        job2 = r2.json()["job_id"]

        app.state.repo.update_job_status(job1, "running")
        blocked = alice_client.post(f"/api/jobs/{job2}/enqueue")
        assert blocked.status_code == 409
        assert "active job" in blocked.json()["detail"].lower()
    finally:
        app.state.repo.close()


def test_review_mode_pauses_at_block_3_and_resumes_plus_cancel_and_queue(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    try:
        for adapter in (
            StubIngestorAdapter(),
            StubTranscriberAdapter(),
            StubCuratorAdapter(),
            StubClipFetcherAdapter(),
            StubReframerAdapter(),
            StubRendererAdapter(),
        ):
            app.state.registry.register(adapter, activate=True)
        client, _ = _make_authed_client(app)

        res = client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://youtu.be/review_test",
                "job_config": {"process_mode": "review"},
            },
        )
        assert res.status_code == 201
        job_id = res.json()["job_id"]

        paused = client.post(f"/api/jobs/{job_id}/run-all")
        assert paused.status_code == 200
        pdata = paused.json()
        assert pdata["status"] == "awaiting_selection"
        assert pdata["blocks"][2]["status"] == "completed"
        assert pdata["blocks"][3]["status"] == "pending"
        assert pdata["analysis_status"] == "completed"
        assert pdata["export_summary"]["draft"] == 1

        resumed = client.post(
            f"/api/jobs/{job_id}/select-clips",
            json={"selected_clip_ids": ["clip_01"]},
        )
        assert resumed.status_code == 200
        rdata = resumed.json()
        assert rdata["status"] == "completed"
        assert rdata["job_config"]["selected_clip_ids"] == ["clip_01"]
        assert all(b["status"] == "completed" for b in rdata["blocks"])
        clip, = rdata["clips"]
        assert clip["latest_export"]["status"] == "exported"
        assert clip["head_revision_id"] == clip["exported_revision_id"] == clip["revision_id"]
        assert clip["has_unrendered_edits"] is False
        editor = client.get(f"/api/jobs/{job_id}/clips/clip_01/editor").json()
        assert editor["latest_export"] == clip["latest_export"]
        assert editor["analysis_status"] == "completed"

        res2 = client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://youtu.be/cancel_test",
            },
        )
        job2_id = res2.json()["job_id"]
        cancelled = client.post(f"/api/jobs/{job2_id}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
    finally:
        app.state.repo.close()


@pytest.mark.anyio
async def test_single_concurrency_lock_returns_409_and_async_mode_returns_202(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)

        res = client.post(
            "/api/jobs",
            json={"source_type": "uploaded_media", "source_uri": "video.mp4"},
        )
        job_id = res.json()["job_id"]

        await app.state.runner._lock.acquire()
        try:
            busy = client.post(f"/api/jobs/{job_id}/run/ingestor")
            assert busy.status_code == 409

            queued = client.post(f"/api/jobs/{job_id}/run-all?async_mode=true")
            assert queued.status_code == 202
        finally:
            app.state.runner._lock.release()
    finally:
        app.state.repo.close()


def test_static_web_workbench_served_without_local_file(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    try:
        client = TestClient(app)

        root = client.get("/")
        assert root.status_code == 200
        assert "Auto-Clipper" in root.text
        assert "Framing Mode" in root.text
        assert "local_file" not in root.text
        assert "review-selection-card" in root.text
        assert "media-file-input" in root.text

        css = client.get("/static/styles.css")
        assert css.status_code == 200

        js = client.get("/static/app.js")
        assert js.status_code == 200
        assert "select-clips" in js.text
        assert "upload-url" in js.text
        assert "/api/probe" in js.text
    finally:
        app.state.repo.close()


def test_probe_endpoint_returns_proportional_ranges_and_blocks_ssrf(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)

        # Direct duration probe (e.g. uploaded_media browser metadata) -> 200
        dur_res = client.post(
            "/api/probe",
            json={
                "duration_sec": 3600.0,
                "title": "One Hour Talk",
                "min_clip_sec": 30.0,
                "max_clip_sec": 75.0,
            },
        )
        assert dur_res.status_code == 200
        pdata = dur_res.json()
        assert pdata["duration_sec"] == 3600.0
        assert pdata["title"] == "One Hour Talk"
        opts = pdata["clip_range_options"]
        assert len(opts) >= 2
        assert any(o["max_clips"] > 20 for o in opts)

        # SSRF URL blocked immediately with 400
        ssrf_res = client.post(
            "/api/probe",
            json={"source_url": "http://127.0.0.1:8000/api/health"},
        )
        assert ssrf_res.status_code == 400
        assert "ssrf" in ssrf_res.json()["detail"].lower()
    finally:
        app.state.repo.close()


def test_cors_preflight_allows_configured_frontend_origin(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    try:
        client = TestClient(app)
        res = client.options(
            "/api/probe",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert res.status_code == 200
        assert res.headers.get("access-control-allow-origin") == "http://localhost:3000"
    finally:
        app.state.repo.close()


def test_cancel_invokes_compute_cancel_and_delete_rejects_active_async_job(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)
        res = client.post(
            "/api/jobs",
            json={
                "source_type": "uploaded_media",
                "source_uri": "temp/jobs/x/input.mp4",
                "title": "Async Delete Guard",
            },
        )
        job_id = res.json()["job_id"]

        for active_status in ("queued", "running"):
            app.state.repo.update_job_status(job_id, active_status)
            blocked = client.delete(f"/api/jobs/{job_id}")
            assert blocked.status_code == 409
            assert "cancel" in blocked.json()["detail"].lower()

        cancelled_ids: list[str] = []
        orig_cancel = app.state.runner.compute.cancel_job

        def _spy_cancel(jid: str) -> bool:
            cancelled_ids.append(jid)
            return orig_cancel(jid)

        app.state.runner.compute.cancel_job = _spy_cancel  # type: ignore[method-assign]
        cancel_res = client.post(f"/api/jobs/{job_id}/cancel")
        assert cancel_res.status_code == 200
        assert cancel_res.json()["status"] == "cancelled"
        assert cancelled_ids == [job_id]

        deleted = client.delete(f"/api/jobs/{job_id}")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
    finally:
        app.state.repo.close()


def test_heatmap_peak_and_reason_persisted_in_job_clips(tmp_path: Path) -> None:
    from app.tools.clipper.contracts.schemas import (
        ClipCandidate,
        ClipSpan,
        ClipsPlanArtifact,
        HeatmapPeak,
        MetaArtifact,
        RenderedClipItem,
        RenderManifestArtifact,
    )
    from app.platform.storage.workspace import JobWorkspace

    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)
        res = client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://youtu.be/heatmap",
                "title": "Heatmap Job",
            },
        )
        job_id = res.json()["job_id"]
        ws = JobWorkspace(app.state.runner.jobs_dir, job_id)
        ws.ensure_dirs()
        ws.write_json_artifact(
            "01_meta.json",
            MetaArtifact(
                job_id=job_id,
                source_type="youtube_url",
                source_uri="https://youtu.be/heatmap",
                title="Heatmap Job",
                duration_sec=120.0,
                ingest_mode="audio_first",
                heatmap_peaks=[HeatmapPeak(start_time=10.0, end_time=16.0, value=0.95)],
            ),
        )
        ws.write_json_artifact(
            "03_clips_plan.json",
            ClipsPlanArtifact(
                provider="gemini",
                model="gemini-flash-latest",
                clips=[
                    ClipCandidate(
                        clip_id="clip_01",
                        title="Peak Clip",
                        hook="Watch this peak",
                        reason="Overlaps top retention peak",
                        virality_score=94,
                        start=12.0,
                        end=20.0,
                        segment_ids=["S002"],
                        spans=[ClipSpan(start=12.0, end=20.0, segment_ids=["S002"])],
                    ),
                    ClipCandidate(
                        clip_id="clip_02",
                        title="Normal Clip",
                        hook="Solid point",
                        reason="Strong counterpoint",
                        virality_score=80,
                        start=40.0,
                        end=50.0,
                        segment_ids=["S005"],
                        spans=[ClipSpan(start=40.0, end=50.0, segment_ids=["S005"])],
                    ),
                ],
            ),
        )
        ws.write_json_artifact(
            "06_render_manifest.json",
            RenderManifestArtifact(
                renderer_adapter="ffmpeg_ass_renderer",
                outputs=[
                    RenderedClipItem(
                        clip_id="clip_01",
                        subtitle_path="clips_out/clip_01.ass",
                        output_path="clips_out/clip_01.mp4",
                        duration_sec=8.0,
                        file_size_bytes=1024,
                    ),
                    RenderedClipItem(
                        clip_id="clip_02",
                        subtitle_path="clips_out/clip_02.ass",
                        output_path="clips_out/clip_02.mp4",
                        duration_sec=10.0,
                        file_size_bytes=2048,
                    ),
                ],
            ),
        )
        job = app.state.repo.get_job(job_id)
        assert job is not None
        app.state.runner._persist_job_clips_summary(job)
        clips = {c["clip_id"]: c for c in app.state.repo.list_job_clips(job_id=job_id)}
        assert clips["clip_01"]["is_heatmap_peak"] is True
        assert clips["clip_01"]["reason"] == "Overlaps top retention peak"
        assert clips["clip_02"]["is_heatmap_peak"] is False
        assert clips["clip_02"]["reason"] == "Strong counterpoint"
        assert clips["clip_01"]["render_status"] == "ready"
        assert clips["clip_01"]["updated_at"]
    finally:
        app.state.repo.close()


def test_clip_polish_editor_patch_rerender_sse_and_failure_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import httpx

    from app.tools.clipper.routes import _has_rendering_clips
    from app.tools.clipper.contracts.schemas import (
        ClipCandidate,
        ClipCropPlan,
        ClipSpan,
        ClipsPlanArtifact,
        CropPlanArtifact,
        CropRegion,
        CropShot,
        HeatmapPeak,
        MetaArtifact,
        RawClipItem,
        RawClipsArtifact,
        RenderedClipItem,
        RenderManifestArtifact,
        TranscriptArtifact,
        TranscriptSegment,
        WordTimestamp,
    )
    from app.platform.storage.workspace import JobWorkspace

    async def _run() -> None:
        app = _make_app(tmp_path)
        try:
            cookies, _ = _issue_auth_cookies(app)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
                cookies=cookies,
            ) as client:
                res = await client.post(
                    "/api/jobs",
                    json={
                        "source_type": "uploaded_media",
                        "source_uri": "temp/jobs/polish/input.mp4",
                        "title": "Polish Studio Test",
                    },
                )
                job_id = res.json()["job_id"]
                ws = JobWorkspace(app.state.runner.jobs_dir, job_id)
                ws.ensure_dirs()
                ws.resolve_artifact_path("clips_out/clip_01.mp4").parent.mkdir(parents=True, exist_ok=True)
                ws.resolve_artifact_path("clips_raw/clip_01.mp4").write_bytes(b"raw-01")
                ws.resolve_artifact_path("clips_raw/clip_02.mp4").write_bytes(b"raw-02")
                ws.resolve_artifact_path("clips_out/clip_01.mp4").write_bytes(b"out-01-v1")
                ws.resolve_artifact_path("clips_out/clip_02.mp4").write_bytes(b"out-02-v1")

                ws.write_json_artifact(
                    "01_meta.json",
                    MetaArtifact(
                        job_id=job_id,
                        source_type="uploaded_media",
                        source_uri="temp/jobs/polish/input.mp4",
                        title="Polish Studio Test",
                        duration_sec=100.0,
                        ingest_mode="audio_first",
                        heatmap_peaks=[HeatmapPeak(start_time=10.5, end_time=12.5, value=0.9)],
                    ),
                )
                ws.write_json_artifact(
                    "02_transcript.json",
                    TranscriptArtifact(
                        provider="deepgram",
                        language="id",
                        stage="word_precise",
                        segments=[
                            TranscriptSegment(id="S001", start=2.0, end=8.0, text="Intro sebelum klip"),
                            TranscriptSegment(
                                id="S002",
                                start=10.0,
                                end=14.0,
                                text="Halo Klien",
                                speaker="speaker_0",
                                words=[
                                    WordTimestamp(word="Halo", start=10.2, end=10.7, speaker="speaker_0"),
                                    WordTimestamp(word="Klien", start=10.8, end=11.4, speaker="speaker_0"),
                                ],
                            ),
                            TranscriptSegment(id="S003", start=15.0, end=19.0, text="Filler tengah"),
                            TranscriptSegment(
                                id="S004",
                                start=20.0,
                                end=26.0,
                                text="Lanjut gas",
                                speaker="speaker_0",
                                words=[
                                    WordTimestamp(word="Lanjut", start=20.2, end=20.8, speaker="speaker_0"),
                                    WordTimestamp(word="gas", start=20.9, end=21.4, speaker="speaker_0"),
                                ],
                            ),
                            TranscriptSegment(id="S005", start=28.0, end=34.0, text="Context sesudah klip"),
                        ],
                    ),
                )
                ws.write_json_artifact(
                    "03_clips_plan.json",
                    ClipsPlanArtifact(
                        provider="gemini",
                        model="gemini-flash-latest",
                        clips=[
                            ClipCandidate(
                                clip_id="clip_01",
                                title="Multi-span Hook",
                                hook="Halo Klien",
                                reason="Peak + strong opener",
                                virality_score=92,
                                start=10.0,
                                end=26.0,
                                segment_ids=["S002", "S004"],
                                spans=[
                                    ClipSpan(start=10.0, end=14.0, segment_ids=["S002"]),
                                    ClipSpan(start=20.0, end=26.0, segment_ids=["S004"]),
                                ],
                            ),
                            ClipCandidate(
                                clip_id="clip_02",
                                title="Second Clip",
                                hook="Second",
                                reason="Closing point",
                                virality_score=81,
                                start=40.0,
                                end=50.0,
                                segment_ids=["S005"],
                                spans=[ClipSpan(start=40.0, end=50.0, segment_ids=["S005"])],
                            ),
                        ],
                    ),
                )
                ws.write_json_artifact(
                    "04_clips_raw.json",
                    RawClipsArtifact(
                        fetcher_adapter="ytdlp_ffmpeg_clip_fetcher",
                        clips=[
                            RawClipItem(
                                clip_id="clip_01",
                                raw_path="clips_raw/clip_01.mp4",
                                buffer_start_sec=10.0,
                                buffer_end_sec=26.0,
                                trim_start_sec=10.0,
                                trim_end_sec=26.0,
                                spans=[
                                    ClipSpan(start=10.0, end=14.0, segment_ids=["S002"]),
                                    ClipSpan(start=20.0, end=26.0, segment_ids=["S004"]),
                                ],
                            ),
                            RawClipItem(
                                clip_id="clip_02",
                                raw_path="clips_raw/clip_02.mp4",
                                buffer_start_sec=40.0,
                                buffer_end_sec=50.0,
                                trim_start_sec=40.0,
                                trim_end_sec=50.0,
                                spans=[ClipSpan(start=40.0, end=50.0, segment_ids=["S005"])],
                            ),
                        ],
                    ),
                )
                ws.write_json_artifact(
                    "04_crop_plan.json",
                    CropPlanArtifact(
                        reframer_adapter="scene_face_reframer",
                        plans=[
                            ClipCropPlan(
                                clip_id="clip_01",
                                source_width=1280,
                                source_height=720,
                                shots=[
                                    CropShot(
                                        start=0.0,
                                        end=10.0,
                                        layout="center_crop",
                                        regions=[CropRegion(x=0.25, y=0.0, width=0.5, height=1.0)],
                                    )
                                ],
                            ),
                            ClipCropPlan(
                                clip_id="clip_02",
                                source_width=1280,
                                source_height=720,
                                shots=[
                                    CropShot(
                                        start=0.0,
                                        end=10.0,
                                        layout="center_crop",
                                        regions=[CropRegion(x=0.25, y=0.0, width=0.5, height=1.0)],
                                    )
                                ],
                            ),
                        ],
                    ),
                )
                ws.write_json_artifact(
                    "06_render_manifest.json",
                    RenderManifestArtifact(
                        renderer_adapter="ffmpeg_ass_renderer",
                        outputs=[
                            RenderedClipItem(
                                clip_id="clip_01",
                                subtitle_path="clips_out/clip_01.ass",
                                output_path="clips_out/clip_01.mp4",
                                duration_sec=10.0,
                                file_size_bytes=500,
                            ),
                            RenderedClipItem(
                                clip_id="clip_02",
                                subtitle_path="clips_out/clip_02.ass",
                                output_path="clips_out/clip_02.mp4",
                                duration_sec=10.0,
                                file_size_bytes=600,
                            ),
                        ],
                    ),
                )
                app.state.repo.update_job_status(job_id, "completed")
                job = app.state.repo.get_job(job_id)
                assert job is not None
                app.state.runner._persist_job_clips_summary(job)

                # 404 for unknown clip
                assert (await client.get(f"/api/jobs/{job_id}/clips/clip_99/editor")).status_code == 404

                # Editor payload check
                ed_res = await client.get(f"/api/jobs/{job_id}/clips/clip_01/editor")
                assert ed_res.status_code == 200
                ed = ed_res.json()
                assert ed["can_fast_rerender"] is True
                assert ed["is_heatmap_peak"] is True
                assert ed["reason"] == "Peak + strong opener"
                assert [w["orig_word"] for w in ed["clip_words"]] == ["Halo", "Klien", "Lanjut", "gas"]
                assert ed["clip_words"][2]["clip_start_sec"] == 4.2
                assert [s["id"] for s in ed["context_before"]] == ["S001"]
                assert [s["id"] for s in ed["context_after"]] == ["S005"]
                assert ed["max_trim_start_sec"] == 13.0
                assert ed["min_trim_end_sec"] == 21.0

                # Invalid multi-span trim -> 400
                bad_trim = await client.patch(
                    f"/api/jobs/{job_id}/clips/clip_01",
                    json={"trim_start_sec": 13.5},
                )
                assert bad_trim.status_code == 400

                # Style + word_edits -> only ["renderer"]
                p1 = await client.patch(
                    f"/api/jobs/{job_id}/clips/clip_01",
                    json={
                        "subtitle_preset": "clean_karaoke",
                        "word_edits": [{"start_ms": 10800, "end_ms": 11400, "text": "KlienPro"}],
                    },
                )
                assert p1.status_code == 200
                assert p1.json()["required_blocks"] == ["renderer"]

                # Framing change -> ["reframer", "renderer"], preserving previous overrides
                p2 = await client.patch(
                    f"/api/jobs/{job_id}/clips/clip_01",
                    json={"framing_mode": "fit_blur"},
                )
                assert p2.status_code == 200
                assert p2.json()["required_blocks"] == ["reframer", "renderer"]
                assert p2.json()["overrides"]["subtitle_preset"] == "clean_karaoke"

                # Trim change -> ["clip_fetcher", "reframer", "renderer"]
                p3 = await client.patch(
                    f"/api/jobs/{job_id}/clips/clip_01",
                    json={"trim_start_sec": 9.0},
                )
                assert p3.status_code == 200
                assert p3.json()["required_blocks"] == ["clip_fetcher", "reframer", "renderer"]

                # Reset overrides cleanly to renderer-only before async rerender + SSE check
                p4 = await client.patch(
                    f"/api/jobs/{job_id}/clips/clip_01",
                    json={
                        "subtitle_preset": "boxed_highlight",
                        "framing_mode": None,
                        "trim_start_sec": None,
                        "trim_end_sec": None,
                        "word_edits": [{"start_ms": 10800, "end_ms": 11400, "text": "KlienV2"}],
                    },
                )
                assert p4.status_code == 200
                assert p4.json()["required_blocks"] == ["renderer"]

                gate = asyncio.Event()
                executed_calls: list[tuple[tuple[str, ...], str | None]] = []

                async def _controlled_media_batch(
                    block_names,
                    ctx,
                    registry,
                    storage,
                    *,
                    on_block_start=None,
                    on_block_complete=None,
                    cancel_check=None,
                ):
                    executed_calls.append((tuple(block_names), ctx.target_clip_id))
                    await gate.wait()
                    _stage_test_render(ctx, storage, size=999)

                app.state.runner.compute.execute_media_batch = _controlled_media_batch  # type: ignore[method-assign]

                sub_q = app.state.runner.subscribe(job_id)
                try:
                    rr = await client.post(
                        f"/api/jobs/{job_id}/clips/clip_01/rerender",
                        json={"subtitle_preset": "clean_karaoke"},
                    )
                    assert rr.status_code == 202
                    rr_body = rr.json()
                    assert rr_body["status"] == "running"
                    by_id = {c["clip_id"]: c for c in rr_body["clips"]}
                    assert by_id["clip_01"]["render_status"] == "rendering"
                    assert by_id["clip_02"]["render_status"] == "ready"
                    assert _has_rendering_clips(rr_body) is True

                    gate.set()
                    settled = None
                    for _ in range(15):
                        item = await asyncio.wait_for(sub_q.get(), timeout=2.0)
                        if not _has_rendering_clips(item) and any(
                            c["clip_id"] == "clip_01" and c["file_size_bytes"] == 999
                            for c in item["clips"]
                        ):
                            settled = item
                            break
                    assert settled is not None
                    assert settled["status"] == "completed"
                    settled_by_id = {c["clip_id"]: c for c in settled["clips"]}
                    assert settled_by_id["clip_01"]["render_status"] == "ready"
                    assert settled_by_id["clip_01"]["file_size_bytes"] == 999
                    assert settled_by_id["clip_02"]["render_status"] == "ready"
                    assert settled_by_id["clip_02"]["file_size_bytes"] == 600
                    assert executed_calls == [(("renderer",), "clip_01")]
                finally:
                    app.state.runner.unsubscribe(job_id, sub_q)

                # Verify SSE HTTP endpoint stays open when once=False & rendering, then closes on settle
                gate2 = asyncio.Event()

                async def _controlled_media_batch2(*args, **kwargs):
                    await gate2.wait()
                    _stage_test_render(args[1], args[3], size=999)

                app.state.runner.compute.execute_media_batch = _controlled_media_batch2  # type: ignore[method-assign]
                rr2 = await client.post(f"/api/jobs/{job_id}/clips/clip_01/rerender")
                assert rr2.status_code == 202

                orig_list_events = app.state.repo.list_job_events
                loop = asyncio.get_running_loop()

                def release_after_initial_frame(jid: str, after_id: int):
                    rows = orig_list_events(jid, after_id)
                    if not gate2.is_set():
                        loop.call_soon_threadsafe(gate2.set)
                    return rows

                sse_events = []
                with monkeypatch.context() as patch:
                    patch.setattr(app.state.repo, "list_job_events", release_after_initial_frame)
                    async with client.stream("GET", f"/api/jobs/{job_id}/events") as stream_res:
                        assert stream_res.status_code == 200
                        async for line in stream_res.aiter_lines():
                            if line.startswith("data: "):
                                sse_events.append(line[6:])
                assert len(sse_events) >= 2
                assert _has_rendering_clips(__import__("json").loads(sse_events[0])) is True
                assert _has_rendering_clips(__import__("json").loads(sse_events[-1])) is False

                # Verify failure isolation on single-clip re-render
                async def _failing_media_batch(*args, **kwargs):
                    raise RuntimeError("FFmpeg exited with code 1 during subtitle burn-in")

                app.state.runner.compute.execute_media_batch = _failing_media_batch  # type: ignore[method-assign]
                fail_res = await client.post(f"/api/jobs/{job_id}/clips/clip_01/rerender")
                assert fail_res.status_code == 202
                for _ in range(30):
                    await asyncio.sleep(0.05)
                    cur = (await client.get(f"/api/jobs/{job_id}")).json()
                    c1 = next(c for c in cur["clips"] if c["clip_id"] == "clip_01")
                    if c1["render_status"] == "failed":
                        break
                final_snap = (await client.get(f"/api/jobs/{job_id}")).json()
                assert final_snap["status"] == "completed"
                final_by_id = {c["clip_id"]: c for c in final_snap["clips"]}
                assert final_by_id["clip_01"]["render_status"] == "failed"
                assert "FFmpeg" in (final_by_id["clip_01"]["render_error"] or "")
                assert final_by_id["clip_01"]["error_code"] == "RENDER_FAILED"
                assert final_by_id["clip_02"]["render_status"] == "ready"
        finally:
            app.state.repo.close()

    asyncio.run(_run())


def test_public_job_endpoints_do_not_leak_skipped_clips_while_artifact_serves_them(
    tmp_path: Path,
) -> None:
    from app.tools.clipper.contracts.schemas import RawClipItem, RawClipsArtifact, SkippedClipItem
    from app.platform.storage.workspace import JobWorkspace

    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)
        res = client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://youtu.be/skipcheck",
                "title": "Skip Isolation Test",
            },
        )
        assert res.status_code == 201
        job_id = res.json()["job_id"]

        ws = JobWorkspace(app.state.runner.jobs_dir, job_id)
        ws.ensure_dirs()
        ws.write_json_artifact(
            "04_clips_raw.json",
            RawClipsArtifact(
                fetcher_adapter="ytdlp_ffmpeg_clip_fetcher",
                clips=[
                    RawClipItem(
                        clip_id="clip_01",
                        raw_path="clips_raw/clip_01.mp4",
                        buffer_start_sec=10.0,
                        buffer_end_sec=40.0,
                        trim_start_sec=10.0,
                        trim_end_sec=40.0,
                    )
                ],
                skipped_clips=[
                    SkippedClipItem(
                        clip_id="clip_02",
                        reason="ERROR: [youtube] Requested format is not available",
                    )
                ],
            ),
        )

        job_detail = client.get(f"/api/jobs/{job_id}")
        assert job_detail.status_code == 200
        detail_json = job_detail.json()
        assert "skipped_clips" not in detail_json
        assert "Requested format is not available" not in job_detail.text

        job_list = client.get("/api/jobs")
        assert job_list.status_code == 200
        assert "skipped_clips" not in job_list.text
        assert "Requested format is not available" not in job_list.text

        raw_art = client.get(f"/api/jobs/{job_id}/artifacts/04_clips_raw.json")
        assert raw_art.status_code == 200
        raw_payload = raw_art.json()
        assert len(raw_payload["skipped_clips"]) == 1
        assert raw_payload["skipped_clips"][0]["clip_id"] == "clip_02"
        assert "Requested format is not available" in raw_payload["skipped_clips"][0]["reason"]

        js_res = client.get("/static/app.js")
        assert js_res.status_code == 200
        assert "04_clips_raw.json" in js_res.text
        assert "skipped_clips" in js_res.text
    finally:
        app.state.repo.close()


def test_probe_endpoint_classifies_failures_without_infra_leakage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    from app.tools.clipper.blocks.ingestor import LiveIngestorAdapter

    app = _make_app(tmp_path)
    try:
        # Bypass real DNS resolution during unit test
        monkeypatch.setattr(
            "app.tools.clipper.routes.validate_safe_external_url",
            lambda url, **kw: url,
        )
        client, _ = _make_authed_client(app)
        cases = [
            (
                RuntimeError("ERROR: [youtube] IZAgVmowDOU: Sign in to confirm you\u2019re not a bot."),
                "source_blocked",
            ),
            (
                subprocess.TimeoutExpired(["yt-dlp", "https://youtu.be/abc"], 25),
                "probe_timeout",
            ),
            (
                RuntimeError("ERROR: [youtube] Private video. Sign in if you've been granted access"),
                "source_unavailable",
            ),
            (
                RuntimeError("Active livestreams are not supported by Auto-Clipper."),
                "unsupported_source",
            ),
        ]

        for exc, expected_code in cases:
            def _raising_probe(raw_url: str, err: Exception = exc) -> dict[str, object]:
                raise err

            fake_ingestor = LiveIngestorAdapter()
            fake_ingestor.probe_external_url = _raising_probe  # type: ignore[method-assign]
            app.state.runner.registry.register(fake_ingestor, activate=True)

            res = client.post(
                "/api/probe",
                json={"source_url": "https://youtu.be/IZAgVmowDOU"},
            )
            assert res.status_code == 422
            detail = res.json()["detail"]
            assert isinstance(detail, dict)
            assert detail["error_code"] == expected_code
            msg = str(detail["user_message"])
            assert len(msg) > 10
            low_msg = msg.lower()
            for forbidden in ("vps", "e2b", "yt-dlp", "sandbox"):
                assert forbidden not in low_msg
    finally:
        app.state.repo.close()


def test_create_job_deduplicates_active_source_without_user_id_and_allows_after_terminal(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)

        first = client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://www.youtube.com/watch?v=dedup123&list=PL999",
            },
        )
        assert first.status_code == 201
        first_body = first.json()
        first_id = first_body["job_id"]
        assert first_body["source_uri"] == "https://www.youtube.com/watch?v=dedup123"

        # Second submit with same normalized URL while first is active (created < 10 min) -> 200 deduplicated
        second = client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://www.youtube.com/watch?v=dedup123",
            },
        )
        assert second.status_code == 200
        second_body = second.json()
        assert second_body["job_id"] == first_id
        assert second_body["deduplicated"] is True

        # Still only 1 job row created
        jobs = client.get("/api/jobs").json()["jobs"]
        assert len(jobs) == 1

        # Once first job reaches a terminal state (e.g. cancelled / failed / completed), new submit creates 201
        app.state.repo.update_job_status(first_id, "cancelled")
        third = client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://www.youtube.com/watch?v=dedup123",
            },
        )
        assert third.status_code == 201
        assert third.json()["job_id"] != first_id
        assert third.json().get("deduplicated") is not True
    finally:
        app.state.repo.close()


def test_cancel_during_in_flight_run_all_returns_200_cancelled_and_releases_lock(
    tmp_path: Path,
) -> None:
    import asyncio
    import httpx

    async def _run() -> None:
        app = _make_app(tmp_path)
        try:
            started = asyncio.Event()
            aborted = asyncio.Event()

            class FakeSandboxKilledError(RuntimeError):
                pass

            async def _blocking_batch(
                block_names,
                ctx,
                registry,
                storage,
                on_block_start=None,
                on_block_complete=None,
                cancel_check=None,
            ) -> None:
                if on_block_start:
                    on_block_start(block_names[0])
                started.set()
                await aborted.wait()
                raise FakeSandboxKilledError(
                    "The sandbox was killed or reached its end of life while the request was in flight."
                )

            def _fake_cancel_job(jid: str) -> bool:
                aborted.set()
                return True

            app.state.runner.compute.execute_media_batch = _blocking_batch  # type: ignore[method-assign]
            app.state.runner.compute.cancel_job = _fake_cancel_job  # type: ignore[method-assign]

            transport = httpx.ASGITransport(app=app)
            cookies, _ = _issue_auth_cookies(app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test", cookies=cookies
            ) as client:
                created = await client.post(
                    "/api/jobs",
                    json={
                        "source_type": "youtube_url",
                        "source_uri": "https://youtu.be/cancel_run_all_test",
                    },
                )
                assert created.status_code == 201
                job_id = created.json()["job_id"]

                run_task = asyncio.create_task(client.post(f"/api/jobs/{job_id}/run-all"))
                await asyncio.wait_for(started.wait(), timeout=3.0)

                cancel_res = await client.post(f"/api/jobs/{job_id}/cancel")
                assert cancel_res.status_code == 200
                assert cancel_res.json()["status"] == "cancelled"

                run_res = await asyncio.wait_for(run_task, timeout=3.0)
                assert run_res.status_code == 200
                assert run_res.json()["status"] == "cancelled"

                health = await client.get("/api/health")
                assert health.status_code == 200
                assert health.json()["busy"] is False
                assert app.state.runner._lock.locked() is False
        finally:
            app.state.repo.close()

    asyncio.run(_run())


def test_created_job_never_enqueued_excluded_from_health_metrics_and_deletable(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)
        created = client.post(
            "/api/jobs",
            json={
                "source_type": "youtube_url",
                "source_uri": "https://youtu.be/draft_only_test",
                "title": "Draft Job",
            },
        )
        assert created.status_code == 201
        job = created.json()
        job_id = job["job_id"]
        assert job["status"] == "created"

        health = client.get("/api/health").json()
        assert health["busy"] is False
        assert health["active_jobs"] == 0
        assert health["queued_jobs"] == 0

        # Eligible for deletion without cancelling first
        deleted = client.delete(f"/api/jobs/{job_id}")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
    finally:
        app.state.repo.close()


def test_clip_poster_key_and_editor_poster_url_with_legacy_fallback(
    tmp_path: Path,
) -> None:
    from app.tools.clipper.contracts.schemas import (
        ClipCandidate,
        ClipSpan,
        ClipsPlanArtifact,
        MetaArtifact,
        RenderedClipItem,
        RenderManifestArtifact,
        TranscriptArtifact,
        TranscriptSegment,
    )
    from app.platform.storage.workspace import JobWorkspace

    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)
        created = client.post(
            "/api/jobs",
            json={
                "source_type": "uploaded_media",
                "source_uri": "temp/jobs/poster/input.mp4",
                "title": "Poster API Test",
            },
        )
        assert created.status_code == 201
        job_id = created.json()["job_id"]
        ws = JobWorkspace(app.state.runner.jobs_dir, job_id)
        ws.ensure_dirs()
        ws.resolve_artifact_path("output/clip_01.mp4").write_bytes(b"mp4-01")
        ws.resolve_artifact_path("output/clip_01.ass").write_text("ass", encoding="utf-8")
        ws.resolve_artifact_path("output/clip_01.jpg").write_bytes(b"\xff\xd8\xff\xe0jpg-01")
        ws.resolve_artifact_path("output/clip_02.mp4").write_bytes(b"mp4-02")
        ws.resolve_artifact_path("output/clip_02.ass").write_text("ass", encoding="utf-8")

        ws.write_json_artifact(
            "01_meta.json",
            MetaArtifact(
                job_id=job_id,
                source_type="uploaded_media",
                source_uri="temp/jobs/poster/input.mp4",
                title="Poster API Test",
                duration_sec=60.0,
                ingest_mode="audio_first",
            ),
        )
        ws.write_json_artifact(
            "02_transcript.json",
            TranscriptArtifact(
                provider="deepgram",
                language="en",
                stage="word_precise",
                segments=[
                    TranscriptSegment(id="S001", start=0.0, end=12.0, text="Clip one"),
                    TranscriptSegment(id="S002", start=20.0, end=32.0, text="Clip two"),
                ],
            ),
        )
        ws.write_json_artifact(
            "03_clips_plan.json",
            ClipsPlanArtifact(
                provider="gemini",
                model="gemini-flash-latest",
                clips=[
                    ClipCandidate(
                        clip_id="clip_01",
                        title="With Poster",
                        hook="Hook 1",
                        virality_score=90,
                        start=0.0,
                        end=12.0,
                        segment_ids=["S001"],
                        spans=[ClipSpan(start=0.0, end=12.0, segment_ids=["S001"])],
                    ),
                    ClipCandidate(
                        clip_id="clip_02",
                        title="Legacy Without Poster",
                        hook="Hook 2",
                        virality_score=80,
                        start=20.0,
                        end=32.0,
                        segment_ids=["S002"],
                        spans=[ClipSpan(start=20.0, end=32.0, segment_ids=["S002"])],
                    ),
                ],
            ),
        )
        ws.write_json_artifact(
            "06_render_manifest.json",
            RenderManifestArtifact(
                renderer_adapter="ffmpeg_ass_renderer",
                outputs=[
                    RenderedClipItem(
                        clip_id="clip_01",
                        subtitle_path="output/clip_01.ass",
                        output_path="output/clip_01.mp4",
                        poster_path="output/clip_01.jpg",
                        duration_sec=12.0,
                        file_size_bytes=1234,
                    ),
                    RenderedClipItem(
                        clip_id="clip_02",
                        subtitle_path="output/clip_02.ass",
                        output_path="output/clip_02.mp4",
                        poster_path=None,
                        duration_sec=12.0,
                        file_size_bytes=1000,
                    ),
                ],
            ),
        )
        app.state.repo.update_job_status(job_id, "completed")
        job = app.state.repo.get_job(job_id)
        assert job is not None
        app.state.runner._persist_job_clips_summary(job)

        job_res = client.get(f"/api/jobs/{job_id}")
        assert job_res.status_code == 200
        clips = job_res.json()["clips"]
        assert clips[0]["poster_key"] == "output/clip_01.jpg"
        assert clips[1]["poster_key"] is None

        all_clips_res = client.get("/api/clips")
        assert all_clips_res.status_code == 200
        by_id = {c["clip_id"]: c for c in all_clips_res.json()["clips"]}
        assert by_id["clip_01"]["poster_key"] == "output/clip_01.jpg"
        assert by_id["clip_02"]["poster_key"] is None

        ed1 = client.get(f"/api/jobs/{job_id}/clips/clip_01/editor")
        assert ed1.status_code == 200
        assert ed1.json()["poster_url"] == f"/api/jobs/{job_id}/artifacts/output/clip_01.jpg"

        ed2 = client.get(f"/api/jobs/{job_id}/clips/clip_02/editor")
        assert ed2.status_code == 200
        assert ed2.json()["poster_url"] is None

        poster_art = client.get(ed1.json()["poster_url"])
        assert poster_art.status_code == 200
        assert poster_art.headers["content-type"].startswith("image/jpeg")
    finally:
        app.state.repo.close()


def test_probe_endpoint_delegates_to_compute_adapter_and_handles_ssrf_and_errors(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)
        compute_calls: list[tuple[str, int | None]] = []

        async def _fake_probe_external_url(
            raw_url: str, *, ingestor: object, timeout_sec: int | None = None
        ) -> dict[str, object]:
            del ingestor
            compute_calls.append((raw_url, timeout_sec))
            return {
                "title": "Compute Probed Video",
                "duration": 399.0,
                "thumbnail": "https://img.example.com/v.jpg",
                "channel": "DemoChannel",
            }

        app.state.runner.compute.probe_external_url = _fake_probe_external_url  # type: ignore[method-assign]

        # 1. SSRF URL must fail on host BEFORE compute.probe_external_url is called
        ssrf_res = client.post(
            "/api/probe",
            json={"source_url": "http://169.254.169.254/latest/meta-data/"},
        )
        assert ssrf_res.status_code == 400
        assert compute_calls == []

        # 2. Valid URL delegates to compute adapter and returns clip_range_options
        ok_res = client.post(
            "/api/probe",
            json={
                "source_url": "https://www.youtube.com/watch?v=V9On6L74Drk",
                "min_clip_sec": 30.0,
                "max_clip_sec": 75.0,
            },
        )
        assert ok_res.status_code == 200
        body = ok_res.json()
        assert body["title"] == "Compute Probed Video"
        assert body["duration_sec"] == 399.0
        assert body["channel"] == "DemoChannel"
        assert len(body["clip_range_options"]) >= 1
        assert len(compute_calls) == 1

        # 3. Compute timeout/runtime error classifies to 422 without leaking infra words
        async def _timeout_probe(
            raw_url: str, *, ingestor: object, timeout_sec: int | None = None
        ) -> dict[str, object]:
            del raw_url, ingestor, timeout_sec
            raise TimeoutError("Sandbox probe timed out after 25s")

        app.state.runner.compute.probe_external_url = _timeout_probe  # type: ignore[method-assign]
        err_res = client.post(
            "/api/probe",
            json={"source_url": "https://youtu.be/IZAgVmowDOU"},
        )
        assert err_res.status_code == 422
        detail = err_res.json()["detail"]
        assert detail["error_code"] == "probe_timeout"
        low_msg = str(detail["user_message"]).lower()
        for forbidden in ("vps", "e2b", "yt-dlp", "sandbox"):
            assert forbidden not in low_msg
    finally:
        app.state.repo.close()


@pytest.fixture
def atomic_api_job(tmp_path):
    app = _make_app(tmp_path)
    repo = app.state.repo
    runner = app.state.runner
    job_id = "job_api_atomic"
    try:
        cookies, user = _issue_auth_cookies(app, email="atomic@example.com", name="Atomic")
        app.state._test_auth_cookies = cookies
        repo.create_job(
            job_id=job_id,
            source_type="uploaded_media",
            source_uri="input.mp4",
            title="Atomic API Job",
            block_defaults=[],
            user_id=user.user_id,
        )
        repo.update_job_status(job_id, "completed")
        repo.save_job_clips(job_id, user.user_id, [{
            "clip_id": "clip_01",
            "video_key": "clips_out/clip_01.mp4",
            "subtitle_key": "clips_out/clip_01.ass",
            "overrides": {"subtitle_preset": "viral_pop", "trim_end_sec": 14.0},
        }])
        runner.storage.write_json(job_id, "01_meta.json", {
            "job_id": job_id,
            "source_type": "uploaded_media",
            "source_uri": "input.mp4",
            "title": "Atomic API Job",
            "duration_sec": 60.0,
            "ingest_mode": "audio_first",
        })
        runner.storage.write_json(job_id, "03_clips_plan.json", {
            "provider": "test",
            "model": "test",
            "clips": [
                {
                    "clip_id": clip_id,
                    "title": clip_id,
                    "hook": "A clip",
                    "virality_score": 80,
                    "start": 10.0,
                    "end": 20.0,
                    "segment_ids": ["S001"],
                }
                for clip_id in ("clip_01", "clip_02")
            ],
        })
        yield app, runner, job_id
    finally:
        try:
            repo.delete_job(job_id)
        finally:
            repo.close()


def test_delete_rejects_invalid_id_before_database_or_storage():
    app = FastAPI()
    repo, storage = Mock(), Mock()
    app.state.runner = SimpleNamespace(repo=repo, storage=storage)
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        user_id="usr_unit",
        email="unit@example.com",
        name="Unit",
        avatar_url=None,
        auth_providers=("email",),
    )
    app.include_router(router)
    response = TestClient(app).delete("/api/jobs/job.invalid")
    assert response.status_code == 400
    assert "Invalid job_id" in response.json()["detail"]
    assert repo.mock_calls == storage.mock_calls == []


@pytest.mark.parametrize("activity", ["queue", "rendering", "in_memory"])
def test_delete_rejects_active_work_without_deleting_storage(atomic_api_job, monkeypatch, activity):
    app, runner, job_id = atomic_api_job
    if activity == "queue":
        runner.repo.enqueue_job(job_id, preserve_job_status=True)
    elif activity == "rendering":
        runner.repo.update_job_clip_render_state(job_id, "clip_01", render_status="rendering")
    else:
        runner._live_job_counts[job_id] = 1

    delete_storage = Mock()
    monkeypatch.setattr(runner.storage, "delete_job_storage", delete_storage)
    response = TestClient(app, cookies=app.state._test_auth_cookies).delete(f"/api/jobs/{job_id}")
    assert response.status_code == 409
    assert "cancel it first" in response.json()["detail"]
    assert runner.repo.get_job(job_id)["status"] == "completed"
    assert runner.storage.exists(job_id, "01_meta.json")
    delete_storage.assert_not_called()


def test_delete_commits_before_storage_and_racing_enqueue_returns_404(atomic_api_job, monkeypatch):
    app, runner, job_id = atomic_api_job
    passed_enqueue_precheck = threading.Event()
    allow_enqueue_lock = threading.Event()
    register_activity = runner.job_activity
    delete_job_storage = runner.storage.delete_job_storage

    def pause_enqueue(*args, **kwargs):
        passed_enqueue_precheck.set()
        assert allow_enqueue_lock.wait(10)
        return register_activity(*args, **kwargs)

    def check_delete_committed(deleted_id):
        assert deleted_id == job_id
        assert runner.repo.get_job(job_id) is None
        assert runner.repo.get_job_clip(job_id, "clip_01") is None
        assert runner.storage.exists(job_id, "01_meta.json")
        return delete_job_storage(deleted_id)

    monkeypatch.setattr(runner, "job_activity", pause_enqueue)
    monkeypatch.setattr(runner.storage, "delete_job_storage", check_delete_committed)
    url = f"/api/jobs/{job_id}"
    cookies = app.state._test_auth_cookies
    with ThreadPoolExecutor(max_workers=1) as requests:
        enqueue = requests.submit(TestClient(app, cookies=cookies).post, f"{url}/enqueue")
        try:
            assert passed_enqueue_precheck.wait(10)
            delete = TestClient(app, cookies=cookies).delete(url)
            assert delete.status_code == 200
            assert delete.json() == {"deleted": True, "job_id": job_id}
        finally:
            allow_enqueue_lock.set()
        response = enqueue.result(timeout=10)
    assert response.status_code == 404
    assert "Job not found" in response.json()["detail"]
    assert not runner.storage.exists(job_id, "01_meta.json")


def test_patch_preserves_disjoint_concurrent_edits(atomic_api_job, monkeypatch):
    app, runner, job_id = atomic_api_job
    loaded_context = threading.Barrier(2, timeout=10)
    load_artifacts = runner.load_clip_rerender_artifacts

    def load_together(*args):
        artifacts = load_artifacts(*args)
        loaded_context.wait()
        return artifacts

    monkeypatch.setattr(runner, "load_clip_rerender_artifacts", load_together)
    url = f"/api/jobs/{job_id}/clips/clip_01"
    cookies = app.state._test_auth_cookies
    with ThreadPoolExecutor(max_workers=2) as requests:
        subtitle = requests.submit(TestClient(app, cookies=cookies).patch, url, json={"subtitle_preset": "clean_karaoke"})
        framing = requests.submit(TestClient(app, cookies=cookies).patch, url, json={"framing_mode": "fit_blur"})
        assert subtitle.result(timeout=15).status_code == 200
        assert framing.result(timeout=15).status_code == 200

    overrides = runner.repo.get_job_clip(job_id, "clip_01")["overrides"]
    assert overrides["subtitle_preset"] == "clean_karaoke"
    assert overrides["framing_mode"] == "fit_blur"
    assert overrides["trim_end_sec"] == 14.0


def test_patch_preserves_render_error_updated_after_editor_context(atomic_api_job, monkeypatch):
    app, runner, job_id = atomic_api_job
    context_loaded = threading.Event()
    allow_patch = threading.Event()
    load_artifacts = runner.load_clip_rerender_artifacts

    def pause_after_context(*args):
        artifacts = load_artifacts(*args)
        context_loaded.set()
        assert allow_patch.wait(10)
        return artifacts

    monkeypatch.setattr(runner, "load_clip_rerender_artifacts", pause_after_context)
    url = f"/api/jobs/{job_id}/clips/clip_01"
    cookies = app.state._test_auth_cookies
    with ThreadPoolExecutor(max_workers=1) as requests:
        patch = requests.submit(TestClient(app, cookies=cookies).patch, url, json={"framing_mode": "fit_blur"})
        try:
            assert context_loaded.wait(10)
            runner.repo.update_job_clip_render_state(
                job_id, "clip_01", render_status="failed", render_error="worker failed",
            )
        finally:
            allow_patch.set()
        assert patch.result(timeout=10).status_code == 200
    clip = runner.repo.get_job_clip(job_id, "clip_01")
    assert clip["render_status"] == "failed"
    assert clip["render_error"] == "worker failed"
    assert clip["overrides"]["framing_mode"] == "fit_blur"


@pytest.mark.parametrize("trim_start,detail", [(15.0, "strictly greater"), (13.5, "at least 1.0s")])
def test_patch_invalid_merged_trim_does_not_change_row(atomic_api_job, trim_start, detail):
    app, runner, job_id = atomic_api_job
    original = runner.repo.get_job_clip(job_id, "clip_01")
    response = TestClient(app, cookies=app.state._test_auth_cookies).patch(
        f"/api/jobs/{job_id}/clips/clip_01", json={"trim_start_sec": trim_start},
    )
    assert response.status_code == 400
    assert detail in response.json()["detail"]
    assert runner.repo.get_job_clip(job_id, "clip_01") == original


def test_patch_supports_plan_only_clip(atomic_api_job):
    app, runner, job_id = atomic_api_job
    response = TestClient(app, cookies=app.state._test_auth_cookies).patch(
        f"/api/jobs/{job_id}/clips/clip_02", json={"trim_start_sec": 11.0},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["job_id"] == job_id
    assert body["clip_id"] == "clip_02"
    assert body["revision_id"]
    assert body["overrides"]["trim_start_sec"] == 11.0
    assert "expected_head_revision_id" not in body["overrides"]
    assert body["required_blocks"] == ["clip_fetcher", "reframer", "renderer"]
    persisted = runner.repo.get_job_clip(job_id, "clip_02")
    assert persisted is not None
    assert persisted["overrides"]["trim_start_sec"] == 11.0
    assert persisted["revision_id"] == body["revision_id"]


@pytest.mark.parametrize("clip_id", ["clip_01", "clip_02"])
def test_patch_returns_404_if_job_deleted_after_loading_context(atomic_api_job, monkeypatch, clip_id):
    app, runner, job_id = atomic_api_job
    load_artifacts = runner.load_clip_rerender_artifacts

    def delete_after_loading(*args):
        artifacts = load_artifacts(*args)
        assert runner.repo.delete_job_if_inactive(job_id)
        return artifacts

    monkeypatch.setattr(runner, "load_clip_rerender_artifacts", delete_after_loading)
    response = TestClient(app, cookies=app.state._test_auth_cookies).patch(
        f"/api/jobs/{job_id}/clips/{clip_id}", json={"framing_mode": "fit_blur"},
    )
    assert response.status_code == 404
    assert "Job not found" in response.json()["detail"]


def test_rerender_rolls_back_when_enqueue_fails(atomic_api_job, monkeypatch):
    app, runner, job_id = atomic_api_job
    repo = runner.repo
    repo.update_job_clip_render_state(job_id, "clip_01", render_status="failed", render_error="old error")
    original = repo.get_job_clip(job_id, "clip_01")
    enqueue = repo._enqueue_in_tx

    def fail_enqueue(conn, **kwargs):
        enqueue(conn, **kwargs)
        raise RuntimeError("queue insert failed")

    monkeypatch.setattr(repo, "_enqueue_in_tx", fail_enqueue)
    with pytest.raises(RuntimeError, match="queue insert failed"):
        TestClient(app, cookies=app.state._test_auth_cookies).post(f"/api/jobs/{job_id}/clips/clip_01/rerender", json={"framing_mode": "fit_blur"})
    assert repo.get_job_clip(job_id, "clip_01") == original
    assert repo.get_job(job_id)["status"] == "completed"
    assert repo.count_queue_metrics() == {"queued_jobs": 0, "active_jobs": 0}


def test_rerender_rechecks_completed_status_after_locking_job(atomic_api_job, monkeypatch):
    app, runner, job_id = atomic_api_job
    precheck_done = threading.Event()
    original = runner.repo.get_job_clip(job_id, "clip_01")
    lock_job = runner.repo.locked_job

    def notify_before_lock(*args, **kwargs):
        precheck_done.set()
        return lock_job(*args, **kwargs)

    monkeypatch.setattr(runner.repo, "locked_job", notify_before_lock)
    with ThreadPoolExecutor(max_workers=1) as requests:
        with runner.repo._connect() as conn:
            conn.execute("UPDATE jobs SET status = 'running' WHERE job_id = %s", (job_id,))
            rerender = requests.submit(TestClient(app, cookies=app.state._test_auth_cookies).post, f"/api/jobs/{job_id}/clips/clip_01/rerender")
            assert precheck_done.wait(10)
        response = rerender.result(timeout=10)
    assert response.status_code == 409
    assert "requires completed source analysis" in response.json()["detail"]
    assert runner.repo.get_job_clip(job_id, "clip_01") == original
    assert runner.repo.count_queue_metrics() == {"queued_jobs": 0, "active_jobs": 0}


@pytest.mark.parametrize("missing", ["job", "clip", "job_after_precheck"])
def test_rerender_returns_404_for_missing_job_or_clip(atomic_api_job, monkeypatch, missing):
    app, runner, job_id = atomic_api_job
    clip_id = "clip_02" if missing == "clip" else "clip_01"
    if missing == "job":
        job_id = f"{job_id}_missing"
        load = Mock()
        monkeypatch.setattr(runner, "load_clip_rerender_artifacts", load)
    elif missing == "job_after_precheck":
        load_artifacts = runner.load_clip_rerender_artifacts

        def delete_after_loading(*args):
            artifacts = load_artifacts(*args)
            assert runner.repo.delete_job_if_inactive(job_id)
            return artifacts

        monkeypatch.setattr(runner, "load_clip_rerender_artifacts", delete_after_loading)

    response = TestClient(app, cookies=app.state._test_auth_cookies).post(f"/api/jobs/{job_id}/clips/{clip_id}/rerender")
    assert response.status_code == 404
    assert ("no persisted clip record" if missing == "clip" else "Job not found") in response.json()["detail"]
    if missing == "job":
        load.assert_not_called()


def test_rerender_loads_artifacts_before_transaction_and_drains_after_commit(atomic_api_job, monkeypatch):
    app, runner, job_id = atomic_api_job
    accessed = set()
    in_transaction = False
    exists = runner.storage.exists
    read_json = runner.storage.read_json
    enqueue = runner.repo.enqueue_clip_rerender_atomic

    def check_exists(jid, name):
        assert not in_transaction
        accessed.add(name)
        return exists(jid, name)

    def check_read(jid, name):
        assert not in_transaction
        return read_json(jid, name)

    def check_enqueue(*args):
        nonlocal in_transaction
        assert accessed == {
            "clips_raw/clip_01.mp4", "01_meta.json", "03_clips_plan.json", "04_clips_raw.json", "04_crop_plan.json",
        }
        in_transaction = True
        try:
            return enqueue(*args)
        finally:
            in_transaction = False

    drained = Mock()

    async def check_drained():
        assert not in_transaction
        assert runner.repo.get_job_clip(job_id, "clip_01")["render_status"] == "rendering"
        assert runner.repo.count_queue_metrics()["queued_jobs"] == 1
        drained()

    monkeypatch.setattr(runner.storage, "exists", check_exists)
    monkeypatch.setattr(runner.storage, "read_json", check_read)
    monkeypatch.setattr(runner.repo, "enqueue_clip_rerender_atomic", check_enqueue)
    monkeypatch.setattr(runner, "_ensure_dispatcher_awake", Mock())
    monkeypatch.setattr(runner, "drain_queue_once", check_drained)
    response = TestClient(app, cookies=app.state._test_auth_cookies).post(f"/api/jobs/{job_id}/clips/clip_01/rerender", json={"framing_mode": "fit_blur"})
    assert response.status_code == 202
    assert response.json()["status"] == "running"
    assert response.json()["clips"][0]["render_status"] == "rendering"
    assert response.json()["clips"][0]["overrides"]["framing_mode"] == "fit_blur"
    drained.assert_called_once_with()


def _render_manifest(clip_id):
    return {
        "renderer_adapter": "test",
        "outputs": [{
            "clip_id": clip_id,
            "subtitle_path": f"output/{clip_id}.ass",
            "output_path": f"output/{clip_id}.mp4",
            "duration_sec": 4.0,
            "file_size_bytes": 128,
        }],
    }


def _stage_test_render(ctx, storage, *, size=128):
    manifest = _render_manifest(ctx.target_clip_id)
    output = manifest["outputs"][0]
    output["file_size_bytes"] = size
    for key in ("output_path", "subtitle_path"):
        rel = output[key]
        path = ctx.workspace.resolve_artifact_path(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"rendered clip")
        storage.save_file(ctx.job_id, rel, path)
    storage.write_json(ctx.job_id, "06_render_manifest.json", manifest)


def _job_queue_rows(repo, job_id):
    with repo._connect() as conn:
        return conn.execute(
            "SELECT * FROM job_queue WHERE job_id = %s ORDER BY created_at, queue_id", (job_id,),
        ).fetchall()


@pytest.mark.parametrize("manifest, message", [
    ("missing", "missing after exporting clip 'clip_01'"),
    ("corrupt", "Invalid manifest '06_render_manifest.json' for clip 'clip_01'"),
    ("other", "missing output entry for clip 'clip_01'"),
])
def test_rerender_manifest_failure_is_persisted_and_broadcast(atomic_api_job, monkeypatch, manifest, message):
    _, runner, job_id = atomic_api_job
    name = "06_render_manifest.json"

    async def compute(_blocks, ctx, _registry, storage, **_kwargs):
        if manifest == "corrupt":
            path = ctx.workspace.resolve_artifact_path(name)
            path.write_text("{", encoding="utf-8")
            storage.save_file(job_id, name, path)
        elif manifest == "other":
            storage.write_json(job_id, name, _render_manifest("clip_02"))

    monkeypatch.setattr(runner.compute, "execute_media_batch", compute)

    async def run():
        events = runner.subscribe(job_id)
        runner.request_clip_rerender(job_id, "clip_01", lambda job, clip: (clip["overrides"], "renderer"))
        assert await runner.drain_queue_once() == 1
        await asyncio.gather(*runner._active_tasks)
        snapshots = []
        while not events.empty():
            snapshots.append(events.get_nowait())
        clip = snapshots[-1]["clips"][0]
        assert snapshots[-1]["status"] == "completed"
        assert clip["render_status"] == "failed"
        assert message in clip["render_error"] and name in clip["render_error"]
        queue, = _job_queue_rows(runner.repo, job_id)
        assert queue["status"] == "failed"
        assert queue["error_message"] == clip["render_error"]

    asyncio.run(run())


def test_patch_and_followup_during_inflight_rerender(atomic_api_job, monkeypatch):
    app, runner, job_id = atomic_api_job
    url = f"/api/jobs/{job_id}/clips/clip_01"

    async def run():
        started = [asyncio.Event(), asyncio.Event()]
        release = [asyncio.Event(), asyncio.Event()]
        presets = []

        async def render(block_names, ctx, registry, storage, **kwargs):
            index = len(presets)
            presets.append(ctx.clip_overrides.subtitle_preset)
            started[index].set()
            await release[index].wait()
            _stage_test_render(ctx, storage)

        monkeypatch.setattr(runner, "_prepare_clip_attempt", lambda *_args: (("renderer",), False))
        monkeypatch.setattr(runner.compute, "execute_media_batch", render)
        events = runner.subscribe(job_id)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            cookies=app.state._test_auth_cookies,
        ) as client:
            assert (await client.post(f"{url}/rerender", json={})).status_code == 202
            await asyncio.wait_for(started[0].wait(), 5)
            edit = await client.patch(url, json={"subtitle_preset": "clean_karaoke"})
            assert edit.status_code == 200
            assert (await client.post(f"{url}/rerender", json={})).status_code == 202
            assert [r["status"] for r in _job_queue_rows(runner.repo, job_id)] == ["claimed", "queued"]
            release[0].set()
            await asyncio.wait_for(started[1].wait(), 5)
            assert presets == ["viral_pop", "clean_karaoke"]
            while not events.empty():
                assert events.get_nowait()["clips"][0]["render_status"] == "rendering"
            assert [r["status"] for r in _job_queue_rows(runner.repo, job_id)] == ["completed", "claimed"]
            # Commit one more edit while the follow-up renders its frozen revision.
            edited = await client.patch(url, json={"framing_mode": "fit_blur"})
            assert edited.status_code == 200
            release[1].set()
            await asyncio.gather(*runner._active_tasks)
        clip = runner.repo.get_job_clip(job_id, "clip_01")
        assert clip["render_status"] == "ready"
        assert clip["overrides"]["subtitle_preset"] == "clean_karaoke"
        assert clip["overrides"]["framing_mode"] == "fit_blur"
        assert clip["has_unrendered_edits"] is True
        assert [r["status"] for r in _job_queue_rows(runner.repo, job_id)] == ["completed", "completed"]

    asyncio.run(run())


def test_missing_block_prerequisite_sync_and_queued(tmp_path):
    app = _make_app(tmp_path)
    runner = app.state.runner

    async def run():
        cookies, _ = _issue_auth_cookies(app)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            cookies=cookies,
        ) as client:
            created = await client.post("/api/jobs", json={
                "source_type": "youtube_url", "source_uri": "https://youtu.be/missing_transcript",
            })
            assert created.status_code == 201
            job_id = created.json()["job_id"]
            url = f"/api/jobs/{job_id}/run/curator"
            original = runner.repo.get_job(job_id)
            assert original["status"] == "created"
            response = await client.post(url)
            assert response.status_code == 400 and "02_transcript.json" in response.text
            assert runner.repo.get_job(job_id) == original
            assert _job_queue_rows(runner.repo, job_id) == []

            assert (await client.post(url, params={"async_mode": "true"})).status_code == 202
            await asyncio.gather(*runner._active_tasks)
            job = runner.repo.get_job(job_id)
            block = next(b for b in job["blocks"] if b["block_name"] == "curator")
            queue, = _job_queue_rows(runner.repo, job_id)
            assert (queue["status"], block["status"], job["status"]) == ("failed", "failed", "failed")
            assert "02_transcript.json" in queue["error_message"]
            assert queue["error_message"] == block["error_message"]
            assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 200

    try:
        asyncio.run(run())
    finally:
        runner.repo.close()


@pytest.mark.parametrize("method", ["run_all", "run_block"])
@pytest.mark.parametrize("fail", [False, True])
def test_sync_execution_wakes_dispatcher_after_unlock(atomic_api_job, monkeypatch, method, fail):
    _, runner, job_id = atomic_api_job
    other = "job_sync"
    runner.repo.create_job(job_id=other, source_type="uploaded_media", source_uri="other.mp4",
                           title="Sync", block_defaults=runner.registry.list_blocks(),
                           job_config={"process_mode": "review"})

    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def compute(blocks, ctx, registry, storage, **kwargs):
            if ctx.job_id == other:
                started.set()
                await release.wait()
                if fail:
                    raise RuntimeError("sync compute failed")
                if method == "run_all":
                    from app.tools.clipper.blocks.stubs import StubIngestorAdapter, StubTranscriberAdapter

                    StubIngestorAdapter().run(ctx)
                    StubTranscriberAdapter().run(ctx)
                    plan = StubCuratorAdapter().run(ctx)
                    storage.write_json(ctx.job_id, "03_clips_plan.json", plan)
                    kwargs["on_block_start"]("curator")
                    kwargs["on_block_complete"]("curator")
            else:
                assert not runner._lock.locked()
                assert other not in runner._live_job_counts
                _stage_test_render(ctx, storage)

        monkeypatch.setattr(runner, "_prepare_clip_attempt", lambda *_args: (("renderer",), False))
        monkeypatch.setattr(runner.compute, "execute_media_batch", compute)
        monkeypatch.setattr(runner.compute, "execute_block", compute)
        work = runner.run_block(other, "ingestor") if method == "run_block" else runner.run_all(other)
        task = asyncio.create_task(work)
        await asyncio.wait_for(started.wait(), 5)
        runner.request_clip_rerender(job_id, "clip_01", lambda job, clip: (clip["overrides"], "renderer"))
        assert await runner._dispatcher_task == 0
        with pytest.raises(WorkerBusyError):
            await runner.run_block(job_id, "ingestor")
        with pytest.raises(WorkerBusyError):
            await runner.run_all(job_id)
        with pytest.raises(JobNotFoundError):
            await runner.run_all("missing_job")
        with pytest.raises(UnknownBlockError):
            await runner.run_block(job_id, "unknown")
        with monkeypatch.context() as patch:
            patch.setattr(runner, "_enforce_user_active_limit", Mock(side_effect=UserActiveJobLimitError()))
            with pytest.raises(UserActiveJobLimitError):
                await runner.run_all(job_id)
        assert runner._live_job_counts == {other: 1}
        assert [r["status"] for r in _job_queue_rows(runner.repo, job_id)] == ["queued"]
        release.set()
        if fail:
            with pytest.raises(RuntimeError, match="sync compute failed"):
                await task
        else:
            await task
        await runner._dispatcher_task
        await asyncio.gather(*runner._active_tasks)
        assert [r["status"] for r in _job_queue_rows(runner.repo, job_id)] == ["completed"]
        assert runner._live_job_counts == {}

    try:
        asyncio.run(run())
    finally:
        runner.repo.delete_job(other)


@pytest.mark.parametrize("capacity,external,locked", [
    (1, 0, False), (2, 0, False), (2, 1, False), (2, 0, True), (1, 0, True),
])
def test_queue_reservations_track_backlog_and_compute_entry(tmp_path, monkeypatch, capacity, external, locked):
    repo = Mock()
    jobs = {f"job_{i}": {
        "job_id": f"job_{i}", "status": "queued", "title": "queued job",
        "source_type": "uploaded_media", "source_uri": "input.mp4", "blocks": [],
        "job_config": {"process_mode": "review"},
    } for i in range(4)}
    backlog = [{"job_id": jid, "queue_id": f"q_{jid}"} for jid in jobs]
    repo.claim_next_queue_item.side_effect = lambda: backlog.pop(0) if backlog else None
    repo.get_job.side_effect = jobs.get
    repo.locked_job.side_effect = lambda jid, **_: nullcontext((Mock(), jobs[jid]))
    repo.queue_claim_is_current.return_value = True
    compute = SimpleNamespace(backend_name="test", max_sandboxes=capacity, active_sandboxes=external)
    runner = JobRunner(repo, create_default_registry(), tmp_path, compute=compute)
    wake = Mock()
    monkeypatch.setattr(runner, "_ensure_dispatcher_awake", wake)

    async def run():
        finish = asyncio.Event()

        async def compute_batch(*args, **kwargs):
            compute.active_sandboxes += 1
            try:
                await finish.wait()
                ctx, storage = args[1], args[3]
                storage.write_json(ctx.job_id, "03_clips_plan.json", {
                    "provider": "stub",
                    "model": "stub",
                    "clips": [{
                        "clip_id": "clip_01", "title": "Clip 1", "hook": "Hook",
                        "start": 0.0, "end": 10.0, "segment_ids": ["S001"],
                        "virality_score": 90,
                        "spans": [{"start": 0.0, "end": 10.0, "segment_ids": ["S001"]}],
                    }]
                })
            finally:
                compute.active_sandboxes -= 1

        compute.execute_media_batch = compute_batch
        if locked:
            await runner._lock.acquire()
        free = capacity - external - int(locked)
        assert await runner.drain_queue_once() == free
        assert repo.claim_next_queue_item.call_count == free
        assert runner._reserved_slots == runner._pending_compute_slots == free
        assert runner.is_busy
        assert await runner.drain_queue_once() == 0
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert compute.active_sandboxes == external + free
        assert runner._pending_compute_slots == 0
        assert runner._occupied_slots == capacity

        if locked:
            runner._lock.release()
        compute.active_sandboxes -= external
        assert await runner.drain_queue_once() == capacity - free
        assert runner._occupied_slots == capacity
        assert len(backlog) == 4 - capacity
        finish.set()
        await asyncio.gather(*runner._active_tasks)
        assert runner._reserved_slots == runner._pending_compute_slots == 0
        assert not runner.is_busy
        assert wake.call_count == capacity
        assert repo.complete_queue_item.call_count == capacity
        assert all(call.kwargs == {"status": "completed"} for call in repo.complete_queue_item.call_args_list)

    asyncio.run(run())


def test_queue_reservations_release_on_empty_claim_error_and_task_creation_error(tmp_path, monkeypatch):
    repo = Mock()
    runner = JobRunner(repo, create_default_registry(), tmp_path)

    def claim_error():
        assert runner.is_busy
        raise RuntimeError("claim failed")

    async def run():
        repo.claim_next_queue_item.return_value = None
        assert await runner.drain_queue_once() == 0
        assert (runner._reserved_slots, runner._pending_compute_slots) == (0, 0)
        repo.claim_next_queue_item.side_effect = claim_error
        with pytest.raises(RuntimeError, match="claim failed"):
            await runner.drain_queue_once()
        assert (runner._reserved_slots, runner._pending_compute_slots) == (0, 0)
        repo.claim_next_queue_item.side_effect = None
        repo.claim_next_queue_item.return_value = {"queue_id": "q1", "job_id": "job_1"}
        with monkeypatch.context() as patch:
            patch.setattr(asyncio, "create_task", Mock(side_effect=RuntimeError("spawn failed")))
            with pytest.raises(RuntimeError, match="spawn failed"):
                await runner.drain_queue_once()
        assert (runner._reserved_slots, runner._pending_compute_slots) == (0, 0)
        assert not runner.is_busy and not runner._active_tasks

    asyncio.run(run())


@pytest.mark.parametrize("before_start", [False, True])
def test_queue_task_cancellation_releases_reserved_slot(tmp_path, monkeypatch, before_start):
    repo = Mock()
    repo.claim_next_queue_item.return_value = {"job_id": "job_cancel", "queue_id": "q_cancel"}
    repo.locked_job.return_value = nullcontext((Mock(), {"job_id": "job_cancel"}))
    repo.queue_claim_is_current.return_value = True
    runner = JobRunner(repo, create_default_registry(), tmp_path)
    monkeypatch.setattr(runner, "_broadcast", Mock())

    async def run():
        entered = asyncio.Event()

        async def pipeline(job_id, *, start_from, on_compute_enter):
            on_compute_enter()
            on_compute_enter()
            entered.set()
            await asyncio.Event().wait()

        wake_states = []
        monkeypatch.setattr(runner, "_run_pipeline_internal", pipeline)
        monkeypatch.setattr(runner, "_ensure_dispatcher_awake", lambda: wake_states.append(runner.is_busy))
        assert await runner.drain_queue_once() == 1
        task, = runner._active_tasks
        if not before_start:
            await asyncio.wait_for(entered.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not runner._active_tasks
        assert runner._reserved_slots == runner._pending_compute_slots == 0
        assert not runner._live_job_counts
        assert not runner.is_busy
        if not before_start:
            repo.complete_queue_item.assert_called_once_with("q_cancel", status="cancelled")
            assert wake_states == [False]

    asyncio.run(run())


def _delete_account(client):
    return client.request("DELETE", "/api/account", json={"confirmation": "DELETE"})


@pytest.mark.parametrize("create_wins", [False, True])
def test_account_erase_serializes_with_job_creation(tmp_path, monkeypatch, create_wins):
    app = _make_app(tmp_path)
    client, user = _make_authed_client(app)
    runner = app.state.runner
    peer, _ = app.state.auth_repo.create_session(user.user_id)
    eraser = TestClient(app, cookies={"kizoven_session": peer})
    entered, release = threading.Event(), threading.Event()

    if create_wins:
        real_create = runner.repo.create_job

        def pause_create(*args, **kwargs):
            entered.set()
            assert release.wait(5)
            return real_create(*args, **kwargs)

        monkeypatch.setattr(runner.repo, "create_job", pause_create)
    else:
        from app.platform.identity.dependencies import get_current_session_context
        from fastapi import Request

        def pause_after_auth(request: Request):
            context = get_current_session_context(request)
            if request.url.path == "/api/jobs":
                entered.set()
                assert release.wait(5)
            return context

        app.dependency_overrides[get_current_session_context] = pause_after_auth

    def submit_job():
        return client.post("/api/jobs", json={"source_type": "uploaded_media", "source_uri": "input.mp4"})

    try:
        with ThreadPoolExecutor() as pool:
            creation = pool.submit(submit_job)
            try:
                assert entered.wait(5)
                if create_wins:
                    erase = pool.submit(_delete_account, eraser)
                else:
                    assert _delete_account(eraser).status_code == 200
            finally:
                release.set()
            created = creation.result(5)
            assert created.status_code == (201 if create_wins else 401), created.text
            if create_wins:
                assert erase.result(5).status_code == 200
        assert runner.repo.list_jobs(user_id=user.user_id) == []
        assert list(runner.jobs_dir.iterdir()) == []
    finally:
        runner.repo.close()


def test_upload_body_finishing_after_erasure_cannot_recreate_workspace(tmp_path):
    app = _make_app(tmp_path)
    cookies, _user = _issue_auth_cookies(app)
    runner = app.state.runner

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", cookies=cookies,
        ) as client:
            created = await client.post("/api/jobs", json={
                "source_type": "uploaded_media", "source_uri": "input.mp4",
            })
            job_id = created.json()["job_id"]
            receiving, release = asyncio.Event(), asyncio.Event()

            async def body():
                receiving.set()
                yield b"first"
                await release.wait()
                yield b"last"

            upload = asyncio.create_task(client.put(f"/api/jobs/{job_id}/upload-local", content=body()))
            await asyncio.wait_for(receiving.wait(), 5)
            try:
                deleted = await client.request("DELETE", "/api/account", json={"confirmation": "DELETE"})
                assert deleted.status_code == 200
            finally:
                release.set()
            assert (await asyncio.wait_for(upload, 5)).status_code == 404
            assert runner.repo.get_job(job_id) is None
            assert not (runner.jobs_dir / job_id).exists()

    try:
        asyncio.run(run())
    finally:
        runner.repo.close()


def test_admitted_local_upload_blocks_account_erase_until_write_finishes(tmp_path, monkeypatch):
    app = _make_app(tmp_path)
    client, user = _make_authed_client(app)
    runner = app.state.runner
    peer, _ = app.state.auth_repo.create_session(user.user_id)
    eraser = TestClient(app, cookies={"kizoven_session": peer})
    created = client.post("/api/jobs", json={"source_type": "uploaded_media", "source_uri": "input.mp4"})
    job_id = created.json()["job_id"]
    target = runner.jobs_dir / job_id / "uploads" / "input.mp4"
    entered, release = threading.Event(), threading.Event()
    write_bytes = Path.write_bytes

    def pause_write(path, content):
        if path == target:
            entered.set()
            assert release.wait(5)
        return write_bytes(path, content)

    monkeypatch.setattr(Path, "write_bytes", pause_write)
    try:
        with ThreadPoolExecutor() as pool:
            upload = pool.submit(client.put, f"/api/jobs/{job_id}/upload-local", content=b"upload")
            try:
                assert entered.wait(5)
                conflict = _delete_account(eraser)
                assert conflict.status_code == 409
                assert conflict.json() == {"detail": "account_has_active_jobs"}
            finally:
                release.set()
            assert upload.result(5).status_code == 200
        assert target.read_bytes() == b"upload"
        assert _delete_account(eraser).status_code == 200
        assert not target.exists()
    finally:
        runner.repo.close()


@pytest.mark.parametrize("action", ["grant", "enqueue", "run"])
def test_stale_admission_cannot_do_work_after_erase(tmp_path, monkeypatch, action):
    app = _make_app(tmp_path)
    client, user = _make_authed_client(app)
    runner = app.state.runner
    peer, _ = app.state.auth_repo.create_session(user.user_id)
    eraser = TestClient(app, cookies={"kizoven_session": peer})
    created = client.post("/api/jobs", json={"source_type": "uploaded_media", "source_uri": "input.mp4"})
    job_id = created.json()["job_id"]
    entered, release = threading.Event(), threading.Event()
    original_lock = runner.repo.locked_job
    fake_s3 = FakeS3Client()
    runner.storage = R2StorageAdapter(
        account_id="test", access_key_id="", secret_access_key="", bucket_name="test",
        s3_client=fake_s3, jobs_dir=runner.jobs_dir,
    )
    signer = Mock(wraps=fake_s3.generate_presigned_url)
    monkeypatch.setattr(fake_s3, "generate_presigned_url", signer)

    @contextmanager
    def delayed_lock(jid, **kwargs):
        entered.set()
        assert release.wait(5)
        with original_lock(jid, **kwargs) as locked:
            yield locked

    monkeypatch.setattr(runner.repo, "locked_job", delayed_lock)
    path = {"grant": "upload-url", "enqueue": "enqueue", "run": "run/ingestor"}[action]
    try:
        with ThreadPoolExecutor() as pool:
            stale = pool.submit(client.post, f"/api/jobs/{job_id}/{path}", json={})
            try:
                assert entered.wait(5)
                assert _delete_account(eraser).status_code == 200
            finally:
                release.set()
            assert stale.result(5).status_code == 404
        signer.assert_not_called()
        assert not fake_s3.objects
        assert runner.repo.get_job(job_id) is None
        assert not _job_queue_rows(runner.repo, job_id)
        with runner.repo._connect() as conn:
            assert not conn.execute("SELECT 1 FROM credit_ledger WHERE job_id = %s", (job_id,)).fetchone()
    finally:
        runner.repo.close()


def test_cancelled_claim_cannot_start_after_erase(tmp_path, monkeypatch):
    app = _make_app(tmp_path)
    client, _user = _make_authed_client(app)
    runner = app.state.runner
    created = client.post("/api/jobs", json={"source_type": "uploaded_media", "source_uri": "input.mp4"})
    job_id = created.json()["job_id"]
    worker = AsyncMock()
    monkeypatch.setattr(runner, "_run_pipeline_internal", worker)
    try:
        runner.repo.enqueue_job(job_id)
        claim = runner.repo.claim_next_queue_item()
        assert not runner.is_job_live(job_id)
        assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
        asyncio.run(runner._process_queue_item(claim))
        assert _delete_account(client).status_code == 200
        asyncio.run(runner._process_queue_item(claim))
        worker.assert_not_called()
        assert not runner.is_job_live(job_id)
        assert not (runner.jobs_dir / job_id).exists()
    finally:
        runner.repo.close()


def test_completed_rerender_remains_live_during_attempt_cleanup(atomic_api_job, monkeypatch):
    app, runner, job_id = atomic_api_job
    cookies = app.state._test_auth_cookies
    client = TestClient(app, cookies=cookies)
    entered, release = threading.Event(), threading.Event()
    original = runner.storage.cleanup_attempt_artifacts

    def cleanup_barrier(jid, *args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(jid, *args, **kwargs)

    async def compute(_blocks, ctx, _registry, storage, **_kwargs):
        _stage_test_render(ctx, storage)

    monkeypatch.setattr(runner, "_prepare_clip_attempt", lambda *_args: (("renderer",), False))
    monkeypatch.setattr(runner.compute, "execute_media_batch", compute)
    monkeypatch.setattr(runner.storage, "cleanup_attempt_artifacts", cleanup_barrier)
    runner.request_clip_rerender(job_id, "clip_01", lambda _job, clip: (clip["overrides"], "renderer"))
    claim = runner.repo.claim_next_queue_item()
    with ThreadPoolExecutor() as pool:
        work = pool.submit(lambda: asyncio.run(runner._process_queue_item(claim)))
        try:
            assert entered.wait(5)
            assert runner.repo.get_job(job_id)["status"] == "completed"
            response = _delete_account(client)
            assert response.status_code == 409
            assert response.json() == {"detail": "account_has_active_jobs"}
        finally:
            release.set()
        work.result(5)
    assert _delete_account(client).status_code == 200


def test_single_job_handoff_survives_overlapping_account_erasure(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.tools.clipper.worker import _sweep_media_cleanup

    app = _make_app(tmp_path)
    client, user = _make_authed_client(app)
    runner = app.state.runner
    peer, _ = app.state.auth_repo.create_session(user.user_id)
    eraser = TestClient(app, cookies={"kizoven_session": peer})
    created = client.post("/api/jobs", json={"source_type": "uploaded_media", "source_uri": "input.mp4"})
    job_id = created.json()["job_id"]
    runner.storage.write_json(job_id, "output/result.json", {"clip": "ready"})
    charge_key = runner.repo.charge_analysis(job_id, 2)
    assert charge_key is not None
    entered, release = threading.Event(), threading.Event()

    def fail_cleanup(jid):
        entered.set()
        assert release.wait(5)
        raise OSError("injected storage outage")

    try:
        with ThreadPoolExecutor() as pool:
            with monkeypatch.context() as faults:
                faults.setattr(runner.storage, "delete_job_storage", fail_cleanup)
                deletion = pool.submit(client.delete, f"/api/jobs/{job_id}")
                try:
                    assert entered.wait(5)
                    assert runner.repo.get_job(job_id) is None
                    assert runner.repo.media_cleanup_pending([job_id])
                    entries, _ = app.state.billing.list_ledger(user.user_id, limit=10)
                    assert [(entry["entry_type"], entry["amount"]) for entry in entries if entry["job_id"] == job_id] == [
                        ("refund", 2), ("charge", -2)
                    ]
                    assert _delete_account(eraser).status_code == 200
                finally:
                    release.set()
                assert deletion.result(5).json() == {"deleted": True, "job_id": job_id}
        assert runner.repo.media_cleanup_pending([job_id])
        assert runner.storage.exists(job_id, "output/result.json")
        retry_clock = lambda: datetime.now(timezone.utc) + timedelta(minutes=10)
        assert not _sweep_media_cleanup(
            runner.repo, runner.storage, runner.jobs_dir, job_ids=[job_id], clock=retry_clock
        )
        assert not runner.storage.exists(job_id, "output/result.json")
    finally:
        runner.repo.close()


def test_open_sse_discards_buffered_events_after_erasure(tmp_path):
    from starlette.requests import Request

    from app.tools.clipper.routes import job_events

    app = _make_app(tmp_path)
    client, user = _make_authed_client(app)
    runner = app.state.runner
    created = client.post("/api/jobs", json={"source_type": "uploaded_media", "source_uri": "input.mp4"})
    job_id = created.json()["job_id"]
    token = client.cookies["kizoven_session"]

    async def run():
        async def receive():
            await asyncio.Event().wait()

        request = Request({
            "type": "http", "method": "GET", "app": app,
            "headers": [(b"cookie", f"kizoven_session={token}".encode())],
        }, receive)
        response = await job_events(job_id, request, once=False, current_user=user)
        iterator = response.body_iterator
        assert "event: job_update" in await anext(iterator)
        runner._broadcast(job_id)
        assert await asyncio.to_thread(lambda: _delete_account(client).status_code) == 200
        with pytest.raises(StopAsyncIteration):
            await anext(iterator)
        assert job_id not in runner._subscribers

    try:
        asyncio.run(run())
    finally:
        runner.repo.close()


def test_synchronous_run_blocks_erasure_through_cancelled_worker_exit(tmp_path, monkeypatch):
    app = _make_app(tmp_path)
    client, user = _make_authed_client(app)
    runner = app.state.runner
    peer, _ = app.state.auth_repo.create_session(user.user_id)
    eraser = TestClient(app, cookies={"kizoven_session": peer})
    created = client.post("/api/jobs", json={"source_type": "uploaded_media", "source_uri": "input.mp4"})
    job_id = created.json()["job_id"]

    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def compute(block, ctx, _registry, storage, *, on_block_start, on_block_complete):
            # Exercise admission before any block status can protect the job.
            started.set()
            await release.wait()
            storage.write_json(ctx.job_id, "late.json", {"finished": True})
            on_block_complete(block)

        monkeypatch.setattr(runner.compute, "execute_block", compute)
        task = asyncio.create_task(runner.run_block(job_id, "ingestor", user_id=user.user_id))
        await asyncio.wait_for(started.wait(), 5)
        try:
            assert runner.repo.get_job(job_id)["status"] == "created"
            assert (await asyncio.to_thread(_delete_account, eraser)).status_code == 409
            cancelled = await asyncio.to_thread(client.post, f"/api/jobs/{job_id}/cancel")
            assert cancelled.json()["status"] == "cancelled"
            assert (await asyncio.to_thread(_delete_account, eraser)).status_code == 409
        finally:
            release.set()
        await asyncio.wait_for(task, 5)
        assert runner.storage.exists(job_id, "late.json")
        assert (await asyncio.to_thread(_delete_account, eraser)).status_code == 200
        assert not runner.storage.exists(job_id, "late.json")

    try:
        asyncio.run(run())
    finally:
        runner.repo.close()


def test_uploaded_media_anti_collision_and_fingerprint_dedup(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)

        first = client.post(
            "/api/jobs",
            json={"source_type": "uploaded_media", "source_uri": "clip.mp4"},
        )
        assert first.status_code == 201
        first_body = first.json()
        assert first_body.get("deduplicated") is not True

        second = client.post(
            "/api/jobs",
            json={"source_type": "uploaded_media", "source_uri": "clip.mp4"},
        )
        assert second.status_code == 201
        second_body = second.json()
        assert second_body.get("deduplicated") is not True
        assert second_body["job_id"] != first_body["job_id"]

        fp_first = client.post(
            "/api/jobs",
            json={
                "source_type": "uploaded_media",
                "source_uri": "clip.mp4",
                "upload_fingerprint": "sha256:clip-v1",
            },
        )
        assert fp_first.status_code == 201
        fp_job_id = fp_first.json()["job_id"]
        assert fp_job_id not in {first_body["job_id"], second_body["job_id"]}

        fp_dup = client.post(
            "/api/jobs",
            json={
                "source_type": "uploaded_media",
                "source_uri": "clip.mp4",
                "upload_fingerprint": "sha256:clip-v1",
            },
        )
        assert fp_dup.status_code == 200
        assert fp_dup.json()["job_id"] == fp_job_id
        assert fp_dup.json()["deduplicated"] is True

        fp_other = client.post(
            "/api/jobs",
            json={
                "source_type": "uploaded_media",
                "source_uri": "clip.mp4",
                "upload_fingerprint": "sha256:clip-v2",
            },
        )
        assert fp_other.status_code == 201
        assert fp_other.json()["job_id"] != fp_job_id
        assert fp_other.json().get("deduplicated") is not True
    finally:
        app.state.repo.close()


def test_patch_plan_only_review_clip_persists_reloads_and_guards_revision(
    tmp_path: Path,
) -> None:
    from app.tools.clipper.contracts.schemas import (
        ClipCandidate,
        ClipSpan,
        ClipsPlanArtifact,
        MetaArtifact,
        TranscriptArtifact,
        TranscriptSegment,
        WordTimestamp,
    )
    from app.platform.storage.workspace import JobWorkspace

    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)
        created = client.post(
            "/api/jobs",
            json={
                "source_type": "uploaded_media",
                "source_uri": "review_draft.mp4",
                "job_config": {"process_mode": "review"},
            },
        )
        assert created.status_code == 201
        job_id = created.json()["job_id"]

        ws = JobWorkspace(app.state.runner.jobs_dir, job_id)
        ws.ensure_dirs()
        ws.write_json_artifact(
            "01_meta.json",
            MetaArtifact(
                job_id=job_id,
                source_type="uploaded_media",
                source_uri="uploads/review_draft.mp4",
                title="Review Draft",
                duration_sec=60.0,
                ingest_mode="audio_first",
            ),
        )
        ws.write_json_artifact(
            "02_transcript.json",
            TranscriptArtifact(
                provider="deepgram",
                language="en",
                stage="word_precise",
                segments=[
                    TranscriptSegment(
                        id="S001",
                        start=10.0,
                        end=20.0,
                        text="Hello world",
                        speaker="speaker_0",
                        words=[
                            WordTimestamp(word="Hello", start=11.2, end=11.7, speaker="speaker_0"),
                            WordTimestamp(word="world", start=11.8, end=12.3, speaker="speaker_0"),
                        ],
                    )
                ],
            ),
        )
        ws.write_json_artifact(
            "03_clips_plan.json",
            ClipsPlanArtifact(
                provider="gemini",
                model="gemini-flash-latest",
                clips=[
                    ClipCandidate(
                        clip_id="clip_01",
                        title="Draft Review Clip",
                        hook="Hook opener",
                        reason="Great insight",
                        virality_score=91,
                        start=10.0,
                        end=20.0,
                        segment_ids=["S001"],
                        spans=[ClipSpan(start=10.0, end=20.0, segment_ids=["S001"])],
                        social_caption="Draft caption",
                        hashtags=["#kizoven"],
                    )
                ],
            ),
        )
        app.state.repo.update_job_status(job_id, "awaiting_selection")
        assert app.state.repo.get_job_clip(job_id, "clip_01") is None

        before = client.get(f"/api/jobs/{job_id}/clips/clip_01/editor")
        assert before.status_code == 200
        assert before.json()["revision_id"] is None

        p1 = client.patch(
            f"/api/jobs/{job_id}/clips/clip_01",
            json={
                "subtitle_preset": "clean_karaoke",
                "trim_start_sec": 11.0,
                "word_edits": [{"start_ms": 11200, "end_ms": 11700, "text": "Fixed"}],
            },
        )
        assert p1.status_code == 200
        p1_body = p1.json()
        rev1 = p1_body["revision_id"]
        assert isinstance(rev1, str) and rev1
        assert "expected_head_revision_id" not in p1_body["overrides"]
        assert p1_body["overrides"]["subtitle_preset"] == "clean_karaoke"
        assert p1_body["overrides"]["trim_start_sec"] == 11.0

        persisted = app.state.repo.get_job_clip(job_id, "clip_01")
        assert persisted is not None
        assert persisted["revision_id"] == rev1
        assert persisted["title"] == "Draft Review Clip"
        assert persisted["overrides"]["subtitle_preset"] == "clean_karaoke"

        reloaded = client.get(f"/api/jobs/{job_id}/clips/clip_01/editor")
        assert reloaded.status_code == 200
        ed = reloaded.json()
        assert ed["revision_id"] == rev1
        assert ed["overrides"]["subtitle_preset"] == "clean_karaoke"
        assert ed["overrides"]["trim_start_sec"] == 11.0
        edited_word = next(w for w in ed["clip_words"] if w["start_ms"] == 11200)
        assert edited_word["text"] == "Fixed"

        p2 = client.patch(
            f"/api/jobs/{job_id}/clips/clip_01",
            json={
                "framing_mode": "fit_blur",
                "expected_head_revision_id": rev1,
            },
        )
        assert p2.status_code == 200
        p2_body = p2.json()
        rev2 = p2_body["revision_id"]
        assert isinstance(rev2, str) and rev2 and rev2 != rev1
        assert "expected_head_revision_id" not in p2_body["overrides"]
        assert p2_body["overrides"]["subtitle_preset"] == "clean_karaoke"
        assert p2_body["overrides"]["framing_mode"] == "fit_blur"

        stale = client.patch(
            f"/api/jobs/{job_id}/clips/clip_01",
            json={
                "subtitle_preset": "boxed_highlight",
                "expected_head_revision_id": rev1,
            },
        )
        assert stale.status_code == 409
        assert "revision conflict" in stale.json()["detail"].lower()

        after_stale = app.state.repo.get_job_clip(job_id, "clip_01")
        assert after_stale is not None
        assert after_stale["revision_id"] == rev2
        assert after_stale["overrides"]["subtitle_preset"] == "clean_karaoke"
    finally:
        app.state.repo.close()


def test_clip_editor_includes_boundary_crossing_words_matching_renderer(
    tmp_path: Path,
) -> None:
    from app.tools.clipper.contracts.schemas import (
        ClipCandidate,
        ClipSpan,
        ClipsPlanArtifact,
        MetaArtifact,
        TranscriptArtifact,
        TranscriptSegment,
        WordTimestamp,
        map_global_interval_to_clip_spans,
    )
    from app.platform.storage.workspace import JobWorkspace

    app = _make_app(tmp_path)
    try:
        client, _ = _make_authed_client(app)
        created = client.post(
            "/api/jobs",
            json={"source_type": "uploaded_media", "source_uri": "boundary.mp4"},
        )
        assert created.status_code == 201
        job_id = created.json()["job_id"]

        spans = [
            ClipSpan(start=10.0, end=14.0, segment_ids=["S001"]),
            ClipSpan(start=20.0, end=24.0, segment_ids=["S002"]),
        ]
        words_s1 = [
            WordTimestamp(word="Before", start=8.0, end=9.0, speaker="speaker_0"),
            WordTimestamp(word="EdgeStart", start=9.7, end=10.4, speaker="speaker_0"),
            WordTimestamp(word="InsideOne", start=11.0, end=11.5, speaker="speaker_0"),
            WordTimestamp(word="EdgeGap", start=13.6, end=14.3, speaker="speaker_0"),
            WordTimestamp(word="InGap", start=15.0, end=16.0, speaker="speaker_0"),
        ]
        words_s2 = [
            WordTimestamp(word="EdgeSpan2", start=19.8, end=20.3, speaker="speaker_1"),
            WordTimestamp(word="EdgeEnd", start=23.5, end=24.4, speaker="speaker_1"),
            WordTimestamp(word="After", start=25.0, end=26.0, speaker="speaker_1"),
        ]

        ws = JobWorkspace(app.state.runner.jobs_dir, job_id)
        ws.ensure_dirs()
        ws.write_json_artifact(
            "01_meta.json",
            MetaArtifact(
                job_id=job_id,
                source_type="uploaded_media",
                source_uri="uploads/boundary.mp4",
                title="Boundary Test",
                duration_sec=60.0,
                ingest_mode="audio_first",
            ),
        )
        ws.write_json_artifact(
            "02_transcript.json",
            TranscriptArtifact(
                provider="deepgram",
                language="en",
                stage="word_precise",
                segments=[
                    TranscriptSegment(
                        id="S001",
                        start=8.0,
                        end=16.0,
                        text="Before EdgeStart InsideOne EdgeGap InGap",
                        speaker="speaker_0",
                        words=words_s1,
                    ),
                    TranscriptSegment(
                        id="S002",
                        start=19.8,
                        end=26.0,
                        text="EdgeSpan2 EdgeEnd After",
                        speaker="speaker_1",
                        words=words_s2,
                    ),
                ],
            ),
        )
        ws.write_json_artifact(
            "03_clips_plan.json",
            ClipsPlanArtifact(
                provider="gemini",
                model="gemini-flash-latest",
                clips=[
                    ClipCandidate(
                        clip_id="clip_01",
                        title="Boundary Clip",
                        hook="EdgeStart",
                        virality_score=88,
                        start=10.0,
                        end=24.0,
                        segment_ids=["S001", "S002"],
                        spans=spans,
                    )
                ],
            ),
        )

        res = client.get(f"/api/jobs/{job_id}/clips/clip_01/editor")
        assert res.status_code == 200
        clip_words = res.json()["clip_words"]
        assert [w["orig_word"] for w in clip_words] == [
            "EdgeStart",
            "InsideOne",
            "EdgeGap",
            "EdgeSpan2",
            "EdgeEnd",
        ]

        expected = []
        for w in [*words_s1, *words_s2]:
            mapped = map_global_interval_to_clip_spans(
                w.start,
                w.end,
                spans,
                clip_dur=8.0,
                allow_point=True,
                coalesce_contiguous=True,
            )
            if mapped:
                s, e = max(mapped, key=lambda iv: iv[1] - iv[0])
                expected.append((w.word, s, e))

        actual = [
            (w["orig_word"], w["clip_start_sec"], w["clip_end_sec"])
            for w in clip_words
        ]
        assert actual == expected
    finally:
        app.state.repo.close()


def test_enqueue_with_known_duration_enforces_full_duration_credit_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.tools.clipper.pricing import analysis_cost

    app = _make_app(tmp_path)
    try:
        one_min_credits = analysis_cost(60.0, app.state.settings)
        ten_min_credits = analysis_cost(600.0, app.state.settings)
        assert ten_min_credits > one_min_credits

        cookies, user = _issue_auth_cookies(
            app, email="preflight@example.com", credits=one_min_credits
        )
        client = TestClient(app, cookies=cookies)
        monkeypatch.setattr(app.state.runner, "drain_queue_once", AsyncMock())
        monkeypatch.setattr(app.state.runner, "_ensure_dispatcher_awake", Mock())

        created = client.post(
            "/api/jobs",
            json={
                "source_type": "uploaded_media",
                "source_uri": "ten_min.mp4",
                "duration_sec": 600.0,
            },
        )
        assert created.status_code == 201
        job_id = created.json()["job_id"]

        blocked = client.post(f"/api/jobs/{job_id}/enqueue")
        assert blocked.status_code == 402
        assert blocked.json() == {"code": "insufficient_credits"}
        assert app.state.repo.get_job(job_id)["status"] == "created"

        app.state.billing.grant(
            user.user_id,
            ten_min_credits - one_min_credits,
            reason="topup",
            idempotency_key=f"topup:{job_id}",
        )
        allowed = client.post(f"/api/jobs/{job_id}/enqueue")
        assert allowed.status_code == 202
        assert allowed.json()["status"] == "queued"
    finally:
        app.state.repo.close()
