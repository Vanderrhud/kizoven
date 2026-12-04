"""Unit tests for pure PostgreSQL JobRepository: pooling, indexes, `job_clips`, `user_id` isolation, and queue."""

import pytest

from app.blocks.stubs import create_default_registry
from app.contracts.schemas import JobConfig
from app.storage.db import JobRepository

TEST_POSTGRES_URL = "postgresql://autoclipper:autoclipper@127.0.0.1:5432/autoclipper_test"


def test_repository_rejects_non_postgres_url() -> None:
    with pytest.raises(ValueError):
        JobRepository(database_url="sqlite:///legacy.db")


def test_postgres_repository_pool_indexes_user_isolation_and_job_clips() -> None:
    repo = JobRepository(database_url=TEST_POSTGRES_URL, pool_min=1, pool_max=4)
    try:
        repo.clear_all()
        assert repo.backend_name == "postgres"
        assert repo.pool_min == 1
        assert repo.pool_max == 4

        # Verify all 5 required PostgreSQL indexes exist
        with repo._connect() as conn:
            idx_rows = conn.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
            ).fetchall()
            idx_names = {r["indexname"] for r in idx_rows}
        for expected in (
            "idx_jobs_user_created",
            "idx_jobs_status_created",
            "idx_job_queue_status_created",
            "idx_job_clips_job_id",
            "idx_job_clips_user_created",
        ):
            assert expected in idx_names

        reg = create_default_registry()
        blocks = reg.list_blocks()

        # 1. Create jobs for two different users with expires_at
        j1 = repo.create_job(
            job_id="pg_job_alpha",
            source_type="youtube_url",
            source_uri="https://youtu.be/test123",
            title="Alpha Job",
            block_defaults=blocks,
            user_id="user_alpha",
            job_config=JobConfig(
                process_mode="review",
                max_clips=4,
                min_clip_sec=20.0,
                max_clip_sec=60.0,
                framing_mode="fit_blur",
                subtitle_preset="clean_karaoke",
            ),
        )
        repo.create_job(
            job_id="pg_job_beta",
            source_type="youtube_url",
            source_uri="https://youtu.be/other456",
            title="Beta Job",
            block_defaults=blocks,
            user_id="user_beta",
        )
        assert j1["expires_at"] is not None
        assert j1["user_id"] == "user_alpha"

        # user_id filtering
        alpha_jobs = repo.list_jobs(user_id="user_alpha")
        assert len(alpha_jobs) == 1
        assert alpha_jobs[0]["job_id"] == "pg_job_alpha"

        # 2. Enqueue & active user limit + duplicate guard
        q_item = repo.enqueue_job("pg_job_alpha", action="run_all")
        assert q_item["status"] == "queued"
        assert repo.has_active_job_for_user("user_alpha", exclude_job_id="pg_job_alpha_2") is True
        assert repo.has_active_job_for_user("user_alpha", exclude_job_id="pg_job_alpha") is False
        assert repo.has_active_duplicate_submission("user_alpha", "https://youtu.be/test123") is True
        assert repo.get_queue_position("pg_job_alpha") == 1

        claimed = repo.claim_next_queue_item(worker_id="worker-test")
        assert claimed is not None
        assert claimed["job_id"] == "pg_job_alpha"

        # 3. job_clips summary persistence & telemetry + non-destructive upsert
        saved_clips = repo.save_job_clips(
            "pg_job_alpha",
            "user_alpha",
            [
                {
                    "clip_id": "clip_01",
                    "title": "Hook Mantap",
                    "hook": "Ini rahasianya",
                    "reason": "Pembuka kuat",
                    "virality_score": 92,
                    "is_heatmap_peak": True,
                    "duration_sec": 34.5,
                    "video_key": "outputs/jobs/pg_job_alpha/output/clip_01.mp4",
                    "subtitle_key": "outputs/jobs/pg_job_alpha/output/clip_01.ass",
                    "poster_key": "outputs/jobs/pg_job_alpha/output/clip_01.jpg",
                    "social_caption": "Caption demo",
                    "hashtags": ["#clipper", "#viral"],
                    "file_size_bytes": 123456,
                },
                {
                    "clip_id": "clip_02",
                    "title": "Clip Kedua",
                    "hook": "Penjelasan detail",
                    "reason": "Insight jelas",
                    "virality_score": 84,
                    "is_heatmap_peak": False,
                    "duration_sec": 28.0,
                    "video_key": "outputs/jobs/pg_job_alpha/output/clip_02.mp4",
                    "subtitle_key": "outputs/jobs/pg_job_alpha/output/clip_02.ass",
                    "social_caption": "Caption 2",
                    "hashtags": ["#edukasi"],
                    "file_size_bytes": 99000,
                },
            ],
        )
        assert len(saved_clips) == 2
        assert saved_clips[0]["hashtags"] == ["#clipper", "#viral"]
        assert saved_clips[0]["is_heatmap_peak"] is True
        assert saved_clips[0]["render_status"] == "ready"
        assert saved_clips[0]["poster_key"] == "outputs/jobs/pg_job_alpha/output/clip_01.jpg"
        assert saved_clips[1]["poster_key"] is None

        # Single-clip upsert updates clip_02 without touching clip_01
        repo.update_job_clip_render_state(
            "pg_job_alpha",
            "clip_02",
            render_status="rendering",
            overrides={"subtitle_preset": "boxed_highlight"},
        )
        clip2_rendering = repo.get_job_clip("pg_job_alpha", "clip_02")
        assert clip2_rendering is not None
        assert clip2_rendering["render_status"] == "rendering"
        assert clip2_rendering["overrides"] == {"subtitle_preset": "boxed_highlight"}

        repo.upsert_job_clip(
            "pg_job_alpha",
            "user_alpha",
            {
                "clip_id": "clip_02",
                "title": "Clip Kedua",
                "hook": "Penjelasan detail",
                "virality_score": 84,
                "duration_sec": 29.0,
                "video_key": "outputs/jobs/pg_job_alpha/output/clip_02.mp4",
                "subtitle_key": "outputs/jobs/pg_job_alpha/output/clip_02.ass",
                "poster_key": "outputs/jobs/pg_job_alpha/output/clip_02.jpg",
                "file_size_bytes": 102000,
                "render_status": "ready",
                "render_error": None,
            },
        )
        all_alpha_clips = repo.list_job_clips(job_id="pg_job_alpha")
        assert len(all_alpha_clips) == 2
        assert all_alpha_clips[0]["clip_id"] == "clip_01"
        assert all_alpha_clips[0]["title"] == "Hook Mantap"
        assert all_alpha_clips[1]["duration_sec"] == 29.0
        assert all_alpha_clips[1]["render_status"] == "ready"
        assert all_alpha_clips[1]["poster_key"] == "outputs/jobs/pg_job_alpha/output/clip_02.jpg"

        user_clips = repo.list_job_clips(user_id="user_alpha")
        assert len(user_clips) == 2
        assert {c["clip_id"] for c in user_clips} == {"clip_01", "clip_02"}

        repo.update_job_telemetry("pg_job_alpha", {"stt_provider": "deepgram", "llm_model": "gemini-flash-latest"})
        hydrated = repo.get_job("pg_job_alpha")
        assert hydrated is not None
        assert hydrated["telemetry"]["stt_provider"] == "deepgram"
        assert len(hydrated["clips"]) == 2

        # 4. Simulate interrupted running state -> Startup Crash Recovery
        repo.update_job_status("pg_job_alpha", "running")
        repo.update_block_state(job_id="pg_job_alpha", block_name="ingestor", status="running", duration_ms=420)
        recovered_count = repo.recover_orphaned_jobs("Server rebooted")
        assert recovered_count == 1
        after_recovery = repo.get_job("pg_job_alpha")
        assert after_recovery is not None
        assert after_recovery["status"] == "failed"
        assert after_recovery["blocks"][0]["duration_ms"] == 420

        # 5. Re-enqueue and Cancel
        repo.enqueue_job("pg_job_alpha", action="run_all")
        cancelled = repo.cancel_job("pg_job_alpha")
        assert cancelled is not None
        assert cancelled["status"] == "cancelled"

        assert repo.delete_job("pg_job_alpha") is True
        assert repo.delete_job("pg_job_beta") is True
    finally:
        repo.close()


def test_reconcile_stale_jobs_marks_aged_orphans_failed_and_skips_live_jobs() -> None:
    from datetime import datetime, timedelta, timezone

    repo = JobRepository(database_url=TEST_POSTGRES_URL, pool_min=1, pool_max=4)
    try:
        repo.clear_all()
        defaults = create_default_registry().list_blocks()
        for jid in ("pg_stale_job", "pg_live_job", "pg_fresh_job"):
            repo.create_job(
                job_id=jid,
                source_type="youtube_url",
                source_uri=f"https://youtu.be/{jid}",
                title=jid,
                min_clip_sec=30.0,
                max_clip_sec=75.0,
                block_defaults=defaults,
            )
            repo.enqueue_job(jid, action="run_all")
            repo.claim_next_queue_item(worker_id="worker-reconcile")
            repo.update_job_status(jid, "running")
            repo.update_block_state(job_id=jid, block_name="ingestor", status="running")

        # Age pg_stale_job and pg_live_job back by 2 hours
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        with repo._connect() as conn:
            for jid in ("pg_stale_job", "pg_live_job"):
                conn.execute(
                    "UPDATE jobs SET updated_at = %s WHERE job_id = %s", (old_ts, jid)
                )
                conn.execute(
                    "UPDATE job_blocks SET updated_at = %s WHERE job_id = %s", (old_ts, jid)
                )
                conn.execute(
                    "UPDATE job_queue SET updated_at = %s WHERE job_id = %s", (old_ts, jid)
                )

        reconciled = repo.reconcile_stale_jobs(
            stale_after_sec=600,
            exclude_job_ids={"pg_live_job"},
        )
        assert reconciled == ["pg_stale_job"]

        stale_after = repo.get_job("pg_stale_job")
        assert stale_after is not None
        assert stale_after["status"] == "failed"
        ing_blk = next(b for b in stale_after["blocks"] if b["block_name"] == "ingestor")
        assert ing_blk["status"] == "failed"
        assert "Interrupted" in (ing_blk["error_message"] or "")

        live_after = repo.get_job("pg_live_job")
        assert live_after is not None
        assert live_after["status"] == "running"

        fresh_after = repo.get_job("pg_fresh_job")
        assert fresh_after is not None
        assert fresh_after["status"] == "running"

        # Queue metrics should no longer count pg_stale_job as claimed/active
        metrics = repo.count_queue_metrics()
        assert metrics["active_jobs"] == 2
    finally:
        repo.close()
