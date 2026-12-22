"""Unit tests for pure PostgreSQL JobRepository: pooling, indexes, `job_clips`, `user_id` isolation, and queue."""

import threading
from concurrent.futures import Future
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from time import monotonic
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from app.platform.identity.store import AuthRepository
from app.platform.billing.store import BillingStore
from app.tools.clipper.blocks.stubs import create_default_registry
from app.platform.config import Settings
from app.tools.clipper.contracts.schemas import JobConfig
from app.tools.clipper.db import (
    JOB_EVENTS_CHANNEL,
    JOB_QUEUE_CHANNEL,
    ClipRecordNotFoundError,
    JobActiveError,
    JobLeaseLostError,
    JobRecordNotFoundError,
    JobRepository,
    JobStateConflictError,
    RevisionConflictError,
)

TEST_POSTGRES_URL = "postgresql://autoclipper:autoclipper@127.0.0.1:5432/autoclipper_test"


def test_repository_rejects_non_postgres_url() -> None:
    with pytest.raises(ValueError):
        JobRepository(database_url="sqlite:///legacy.db")


def test_worker_and_sse_settings(monkeypatch):
    for name in ("EMBEDDED_WORKER", "WORKER_POLL_INTERVAL_SEC", "SSE_POLL_INTERVAL_SEC"):
        monkeypatch.delenv(name, raising=False)
    defaults = Settings(_env_file=None)
    assert (defaults.embedded_worker, defaults.worker_poll_interval_sec, defaults.sse_poll_interval_sec) == (
        True, 1.0, 0.5
    )

    monkeypatch.setenv("EMBEDDED_WORKER", "false")
    monkeypatch.setenv("WORKER_POLL_INTERVAL_SEC", "2.25")
    monkeypatch.setenv("SSE_POLL_INTERVAL_SEC", "1.25")
    settings = Settings(_env_file=None)
    assert (settings.embedded_worker, settings.worker_poll_interval_sec, settings.sse_poll_interval_sec) == (
        False, 2.25, 1.25
    )


def test_durable_events_order_notifications_and_cascade(atomic_job):
    repo, job_id = atomic_job
    other = f"job_{uuid4().hex}"
    repo.create_job(
        job_id=other, source_type="uploaded_media", source_uri="other.mp4",
        title="Other Job", block_defaults=[],
    )
    try:
        with psycopg.connect(TEST_POSTGRES_URL, autocommit=True) as listener:
            listener.execute("LISTEN kizoven_job_queue")
            listener.execute("LISTEN kizoven_job_events")
            assert repo.get_latest_job_event_id(job_id) == 0
            queued = repo.enqueue_job(job_id)
            assert repo.enqueue_job(job_id) == queued
            first_id = repo.append_job_event(job_id, {"status": "queued"})
            other_id = repo.append_job_event(other, {"status": "created"})
            second_id = repo.append_job_event(job_id, {"status": "running"})
            assert first_id < other_id < second_id
            notices = list(listener.notifies(timeout=2.0, stop_after=4))
            assert [(n.channel, n.payload) for n in notices] == [
                (JOB_QUEUE_CHANNEL, job_id),
                (JOB_EVENTS_CHANNEL, f"{job_id}:{first_id}"),
                (JOB_EVENTS_CHANNEL, f"{other}:{other_id}"),
                (JOB_EVENTS_CHANNEL, f"{job_id}:{second_id}"),
            ]
        assert repo.get_latest_job_event_id(job_id) == second_id
        assert [row["event_id"] for row in repo.list_job_events(job_id, 0)] == [first_id, second_id]
        assert repo.list_job_events(job_id, first_id) == [
            {"event_id": second_id, "event_type": "job_update", "payload": {"status": "running"}}
        ]
        assert repo.delete_job(job_id)
        assert repo.list_job_events(job_id, 0) == []
        assert repo.append_job_event(job_id, {}) is None
        assert repo.get_latest_job_event_id(other) == other_id
    finally:
        repo.delete_job(other)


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

        # 4. Simulate interrupted running state -> Startup Crash Recovery (lease-aware)
        repo.update_job_status("pg_job_alpha", "running")
        repo.update_block_state(job_id="pg_job_alpha", block_name="ingestor", status="running", duration_ms=420)
        # Active unexpired lease is protected from startup crash recovery
        assert repo.recover_orphaned_jobs("Server rebooted") == 0
        with repo._connect() as conn:
            conn.execute(
                "UPDATE jobs SET lease_expires_at = clock_timestamp() - INTERVAL '5 seconds' WHERE job_id = %s",
                ("pg_job_alpha",),
            )
        recovered_count = repo.recover_orphaned_jobs("Server rebooted")
        assert recovered_count == 1
        after_recovery = repo.get_job("pg_job_alpha")
        assert after_recovery is not None
        assert after_recovery["status"] == "failed"
        assert after_recovery["lease_token"] is None
        assert after_recovery["lease_expires_at"] is None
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

        # Age pg_stale_job and pg_live_job (and their leases) back by 2 hours
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        with repo._connect() as conn:
            for jid in ("pg_stale_job", "pg_live_job"):
                conn.execute(
                    """
                    UPDATE jobs
                    SET updated_at = %s,
                        lease_expires_at = clock_timestamp() - INTERVAL '2 hours'
                    WHERE job_id = %s
                    """,
                    (old_ts, jid),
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


@pytest.fixture
def atomic_job():
    repo = JobRepository(database_url=TEST_POSTGRES_URL, pool_max=4)
    job_id = f"job_{uuid4().hex}"
    try:
        repo.create_job(
            job_id=job_id,
            source_type="youtube_url",
            source_uri="https://youtu.be/atomic",
            title="Atomic Job",
            block_defaults=[],
            job_config=JobConfig(framing_mode="fit_blur"),
        )
        repo.update_job_status(job_id, "completed")
        repo.save_job_clips(job_id, None, [{
            "clip_id": "clip_01",
            "video_key": "clip_01.mp4",
            "subtitle_key": "clip_01.ass",
            "overrides": {"subtitle_preset": "viral_pop"},
            "render_status": "failed",
            "render_error": "previous failure",
        }])
        yield repo, job_id
    finally:
        try:
            repo.delete_job(job_id)
        finally:
            repo.close()


@contextmanager
def _in_thread(call):
    result = Future()
    started = threading.Event()

    def run():
        started.set()
        try:
            result.set_result(call())
        except BaseException as exc:
            result.set_exception(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        assert started.wait(10)
        yield result
    finally:
        thread.join(timeout=10)
        assert not thread.is_alive()


def _wait_for_postgres_blocker(repo, blocker_pid):
    deadline = monotonic() + 5
    poll = threading.Event()
    with repo._connect() as conn:
        while monotonic() < deadline:
            conn.execute("SELECT pg_stat_clear_snapshot()")
            blocked = conn.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM pg_stat_activity WHERE %s = ANY(pg_blocking_pids(pid))
                ) AS blocked
                """,
                (blocker_pid,),
            ).fetchone()
            if blocked["blocked"]:
                return
            poll.wait(0.01)
    pytest.fail(f"No transaction waited on PostgreSQL backend {blocker_pid}")


def _queue_items(repo, job_id):
    with repo._connect() as conn:
        return conn.execute("SELECT * FROM job_queue WHERE job_id = %s", (job_id,)).fetchall()


def test_delete_waits_for_enqueue_to_commit(atomic_job):
    repo, job_id = atomic_job
    with ExitStack() as threads:
        with repo._connect() as conn:
            conn.execute("SELECT job_id FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,))
            deletion = threads.enter_context(_in_thread(lambda: repo.delete_job_if_inactive(job_id)))
            _wait_for_postgres_blocker(repo, conn.info.backend_pid)
            assert not deletion.done()
            repo._enqueue_in_tx(
                conn, job_id=job_id, action="run_all", preserve_job_status=False,
                now="2026-01-01T00:00:00+00:00",
            )
        with pytest.raises(JobActiveError, match="cancel it first"):
            deletion.result(timeout=10)
    assert repo.get_job(job_id)["status"] == "queued"
    assert _queue_items(repo, job_id)[0]["status"] == "queued"


def test_enqueue_reports_missing_job_after_committed_delete(atomic_job):
    repo, job_id = atomic_job
    delete_committed = threading.Event()

    def enqueue_after_delete():
        assert delete_committed.wait(10)
        return repo.enqueue_job(job_id)

    with _in_thread(enqueue_after_delete) as enqueue:
        try:
            assert repo.delete_job_if_inactive(job_id) is True
        finally:
            delete_committed.set()
        with pytest.raises(JobRecordNotFoundError, match=job_id):
            enqueue.result(timeout=10)
    assert _queue_items(repo, job_id) == []
    assert repo.delete_job_if_inactive(job_id, in_memory_active=True) is False


@pytest.mark.parametrize("activity", ["queued", "claimed", "rendering", "in_memory", "running_job"])
def test_delete_rejects_activity(atomic_job, activity):
    repo, job_id = atomic_job
    if activity in ("queued", "claimed"):
        item = repo.enqueue_job(job_id, preserve_job_status=True)
        if activity == "claimed":
            repo.complete_queue_item(item["queue_id"], status="claimed")
        assert repo.get_job(job_id)["status"] == "completed"
    elif activity == "rendering":
        repo.update_job_clip_render_state(job_id, "clip_01", render_status="rendering")
    elif activity == "running_job":
        repo.update_job_status(job_id, "running")

    with pytest.raises(JobActiveError, match="cancel it first"):
        repo.delete_job_if_inactive(job_id, in_memory_active=activity == "in_memory")
    assert repo.get_job(job_id) is not None


def test_patch_serializes_disjoint_edits(atomic_job, monkeypatch):
    repo, job_id = atomic_job
    first_locked = threading.Event()
    allow_first_commit = threading.Event()
    first_pid = None
    connect = repo._connect

    @contextmanager
    def record_connection():
        nonlocal first_pid
        with connect() as conn:
            if threading.current_thread().name == "first-clip-patch":
                first_pid = conn.info.backend_pid
            yield conn

    def patch_subtitles():
        threading.current_thread().name = "first-clip-patch"

        def merge(clip):
            first_locked.set()
            assert allow_first_commit.wait(10)
            return {**clip["overrides"], "subtitle_preset": "clean_karaoke"}

        return repo.patch_job_clip_overrides(job_id, "clip_01", merge)

    def patch_framing():
        return repo.patch_job_clip_overrides(
            job_id, "clip_01", lambda clip: {**clip["overrides"], "framing_mode": "fit_blur"},
        )

    monkeypatch.setattr(repo, "_connect", record_connection)
    with ExitStack() as threads:
        first = threads.enter_context(_in_thread(patch_subtitles))
        try:
            assert first_locked.wait(10)
            second = threads.enter_context(_in_thread(patch_framing))
            _wait_for_postgres_blocker(repo, first_pid)
        finally:
            allow_first_commit.set()
        first_prev, _ = first.result(timeout=10)
        second_prev, second_clip = second.result(timeout=10)

    assert first_prev == {"subtitle_preset": "viral_pop"}
    assert second_prev == {"subtitle_preset": "clean_karaoke"}
    assert second_clip["overrides"] == {"subtitle_preset": "clean_karaoke", "framing_mode": "fit_blur"}
    assert repo.get_job_clip(job_id, "clip_01") == second_clip


def test_patch_preserves_render_transition_that_precedes_clip_lock(atomic_job):
    repo, job_id = atomic_job
    with ExitStack() as threads:
        with repo._connect() as conn:
            conn.execute(
                """
                UPDATE job_clips SET render_status = 'ready', render_error = NULL
                WHERE job_id = %s AND clip_id = 'clip_01'
                """,
                (job_id,),
            )
            patch = threads.enter_context(_in_thread(lambda: repo.patch_job_clip_overrides(
                job_id, "clip_01", lambda clip: {**clip["overrides"], "framing_mode": "fit_blur"},
            )))
            _wait_for_postgres_blocker(repo, conn.info.backend_pid)
        _, updated = patch.result(timeout=10)
    assert updated["render_status"] == "ready"
    assert updated["render_error"] is None
    assert updated["overrides"]["framing_mode"] == "fit_blur"
    assert repo.get_job_clip(job_id, "clip_01") == updated


def test_patch_rolls_back_after_invalid_overrides(atomic_job):
    repo, job_id = atomic_job
    original = repo.get_job_clip(job_id, "clip_01")

    def reject(clip):
        clip["overrides"]["trim_start_sec"] = 10
        raise ValueError("invalid trim")

    with pytest.raises(ValueError, match="invalid trim"):
        repo.patch_job_clip_overrides(job_id, "clip_01", reject)
    assert repo.get_job_clip(job_id, "clip_01") == original


@pytest.mark.parametrize("fail_after_insert", [False, True])
def test_rerender_publishes_or_rolls_back_clip_and_queue_together(atomic_job, monkeypatch, fail_after_insert):
    repo, job_id = atomic_job
    original = repo.get_job_clip(job_id, "clip_01")
    enqueue_in_tx = repo._enqueue_in_tx
    inserted = threading.Event()
    release = threading.Event()

    def pause_after_insert(conn, **kwargs):
        item = enqueue_in_tx(conn, **kwargs)
        assert conn.execute(
            "SELECT render_status FROM job_clips WHERE job_id = %s AND clip_id = 'clip_01'",
            (job_id,),
        ).fetchone()["render_status"] == "rendering"
        inserted.set()
        assert release.wait(10)
        if fail_after_insert:
            raise RuntimeError("queue write failed")
        return item

    def prepare(job, clip):
        assert job["status"] == "completed"
        assert job["job_config"]["framing_mode"] == "fit_blur"
        assert clip == original
        return {**clip["overrides"], "subtitle_preset": "boxed_highlight"}, "renderer"

    monkeypatch.setattr(repo, "_enqueue_in_tx", pause_after_insert)
    with _in_thread(lambda: repo.enqueue_clip_rerender_atomic(job_id, "clip_01", prepare)) as rerender:
        try:
            assert inserted.wait(10)
            assert repo.get_job_clip(job_id, "clip_01") == original
            assert _queue_items(repo, job_id) == []
        finally:
            release.set()
        if fail_after_insert:
            with pytest.raises(RuntimeError, match="queue write failed"):
                rerender.result(timeout=10)
            assert repo.get_job_clip(job_id, "clip_01") == original
            assert _queue_items(repo, job_id) == []
        else:
            clip, item = rerender.result(timeout=10)
            assert clip["render_status"] == "rendering"
            assert clip["render_error"] is None
            assert clip["overrides"] == {"subtitle_preset": "boxed_highlight"}
            assert item["action"] == "rerender_clip:clip_01:renderer"
            assert item["status"] == "queued"
            assert repo.get_job_clip(job_id, "clip_01") == clip
            assert _queue_items(repo, job_id) == [item]
    assert repo.get_job(job_id)["status"] == ("completed" if fail_after_insert else "running")


def test_rerender_deduplicates_only_the_same_active_clip_action(atomic_job):
    repo, job_id = atomic_job

    def renderer(job, clip):
        return clip["overrides"], "renderer"

    _, first = repo.enqueue_clip_rerender_atomic(job_id, "clip_01", renderer)
    _, same = repo.enqueue_clip_rerender_atomic(job_id, "clip_01", renderer)
    _, other = repo.enqueue_clip_rerender_atomic(
        job_id, "clip_01", lambda job, clip: (clip["overrides"], "reframer"),
    )
    assert same == first
    assert other["queue_id"] != first["queue_id"]
    assert len(_queue_items(repo, job_id)) == 2


@pytest.mark.parametrize("failure", ["invalid_start", "job_state", "missing_clip", "missing_job"])
def test_rerender_rejects_invalid_requests_without_mutation(atomic_job, failure):
    repo, job_id = atomic_job
    original = repo.get_job_clip(job_id, "clip_01")
    if failure == "job_state":
        repo.update_job_status(job_id, "running")
    target_job = f"{job_id}_missing" if failure == "missing_job" else job_id
    target_clip = "clip_missing" if failure == "missing_clip" else "clip_01"
    error = {
        "invalid_start": ValueError,
        "job_state": JobStateConflictError,
        "missing_clip": ClipRecordNotFoundError,
        "missing_job": JobRecordNotFoundError,
    }[failure]

    def prepare(job, clip):
        assert failure == "invalid_start"
        return {"subtitle_preset": "boxed_highlight"}, "curator"

    with pytest.raises(error):
        repo.enqueue_clip_rerender_atomic(target_job, target_clip, prepare)
    assert repo.get_job_clip(job_id, "clip_01") == original
    assert _queue_items(repo, job_id) == []


def test_upsert_preserves_overrides_committed_while_waiting_for_clip(atomic_job):
    repo, job_id = atomic_job
    summary = {"clip_id": "clip_01", "video_key": "new.mp4", "subtitle_key": "new.ass"}
    with ExitStack() as threads:
        with repo._connect() as conn:
            conn.execute(
                """UPDATE job_clips SET overrides = '{"framing_mode":"fit_blur"}'::jsonb
                   WHERE job_id = %s AND clip_id = 'clip_01'""",
                (job_id,),
            )
            upsert = threads.enter_context(_in_thread(lambda: repo.upsert_job_clip(job_id, None, summary)))
            _wait_for_postgres_blocker(repo, conn.info.backend_pid)
        clip = upsert.result(timeout=10)
    assert clip["video_key"] == "new.mp4"
    assert clip["overrides"] == {"framing_mode": "fit_blur"}
    assert repo.upsert_job_clip(job_id, None, {**summary, "overrides": None})["overrides"] == clip["overrides"]
    assert repo.upsert_job_clip(job_id, None, {**summary, "overrides": {}})["overrides"] == {}


@pytest.mark.parametrize("method", ["upsert", "update"])
def test_clip_completion_preserves_rendering_only_for_exact_queued_clip(atomic_job, method):
    repo, job_id = atomic_job
    queue = repo.enqueue_job(job_id, "rerender_clip:clip_01:renderer")
    for sibling in ("clip_010", "clipX01"):
        repo.enqueue_job(job_id, f"rerender_clip:{sibling}:renderer")

    def finish():
        if method == "upsert":
            return repo.upsert_job_clip(job_id, None, {
                "clip_id": "clip_01", "video_key": "new.mp4", "subtitle_key": "new.ass",
            }, preserve_rendering_if_queued=True)
        return repo.update_job_clip_render_state(
            job_id, "clip_01", render_status="failed", render_error="render failed",
            preserve_rendering_if_queued=True,
        )

    clip = finish()
    assert (clip["render_status"], clip["render_error"]) == ("rendering", None)
    repo.complete_queue_item(queue["queue_id"], status="claimed")
    clip = finish()
    expected = ("ready", None) if method == "upsert" else ("failed", "render failed")
    assert (clip["render_status"], clip["render_error"]) == expected


def test_claim_skips_locked_and_claimed_jobs_then_dispatches_followup(atomic_job):
    repo, job_id = atomic_job
    other = f"job_{uuid4().hex}"
    repo.create_job(job_id=other, source_type="uploaded_media", source_uri="other.mp4",
                    title="Other", block_defaults=[])
    try:
        def enqueue():
            return repo.enqueue_clip_rerender_atomic(
                job_id, "clip_01", lambda job, clip: (clip["overrides"], "renderer"),
            )[1]["queue_id"]

        first = enqueue()
        with repo._connect() as conn:
            conn.execute("SELECT job_id FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,))
            with _in_thread(repo.claim_next_queue_item) as claim:
                assert claim.result(timeout=5) is None
        assert repo.claim_next_queue_item()["queue_id"] == first
        followup = enqueue()
        assert followup != first
        assert enqueue() == followup
        other_item = repo.enqueue_job(other)
        assert repo.claim_next_queue_item()["queue_id"] == other_item["queue_id"]
        assert repo.claim_next_queue_item() is None
        repo.complete_queue_item(first)
        assert repo.claim_next_queue_item()["queue_id"] == followup
    finally:
        repo.delete_job(other)


@pytest.mark.parametrize("startup", [True, False])
def test_recovery_of_completed_job_with_interrupted_clip_work(atomic_job, startup):
    repo, job_id = atomic_job
    # Startup recovery is database-wide. Recover any prior fixtures before measuring this job.
    repo.recover_orphaned_jobs()
    reason = "interrupted clip"
    pending = repo.enqueue_job(job_id, "rerender_clip:clip_010:renderer")
    for clip_id in ("clip_01", "clip_010"):
        repo.upsert_job_clip(job_id, None, {
            "clip_id": clip_id, "video_key": "old.mp4", "subtitle_key": "old.ass",
            "render_status": "rendering", "updated_at": "2000-01-01T00:00:00+00:00",
        })

    def recover():
        if startup:
            return repo.recover_orphaned_jobs(reason)
        return repo.reconcile_stale_jobs(stale_after_sec=60, reason=reason)

    assert recover() == (1 if startup else [job_id])
    failed = repo.get_job_clip(job_id, "clip_01")
    assert (failed["render_status"], failed["render_error"]) == ("failed", reason)
    pending_clip = repo.get_job_clip(job_id, "clip_010")
    assert (pending_clip["render_status"], pending_clip["render_error"]) == ("rendering", None)
    assert recover() == (0 if startup else [])

    # A claimed item alone also counts, even if the completed parent and clip are ready.
    repo.update_job_clip_render_state(job_id, "clip_010", render_status="ready")
    repo.complete_queue_item(pending["queue_id"], status="claimed")
    with repo._connect() as conn:
        conn.execute("UPDATE job_queue SET updated_at = %s WHERE queue_id = %s",
                     ("2000-01-01T00:00:00+00:00", pending["queue_id"]))
    assert recover() == (1 if startup else [job_id])
    assert _queue_items(repo, job_id)[0]["status"] == "failed"
    assert repo.get_job(job_id)["status"] == "completed"

def test_media_schema_upgrade_is_idempotent_on_isolated_schema():
    schema = f"erasure_{uuid4().hex}"
    with psycopg.connect(TEST_POSTGRES_URL, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            repo = JobRepository(database_url=f"{TEST_POSTGRES_URL}?options=-csearch_path%3D{schema}")
            try:
                repo.create_job(
                    job_id="legacy_upload", source_type="uploaded_media", source_uri="uploads/legacy.mp4",
                    title=None, block_defaults=[], user_id="legacy_owner",
                )
                repo.create_job(
                    job_id="unowned", source_type="youtube_url", source_uri="https://example.com/video",
                    title=None, block_defaults=[],
                )
                with repo._connect() as conn:
                    conn.execute("DROP TABLE job_media_cleanup, job_erasure_guards, media_cleanup_rollout")
                    conn.execute("ALTER TABLE jobs DROP COLUMN r2_put_expires_at")
                repo.init_db()
                with repo._connect() as conn:
                    rollout = conn.execute("SELECT started_at FROM media_cleanup_rollout").fetchone()
                repo.init_db()
                with repo._connect() as conn:
                    assert conn.execute("SELECT started_at FROM media_cleanup_rollout").fetchone() == rollout
                assert repo.delete_job_if_inactive(
                    "legacy_upload", user_id="legacy_owner", cleanup_location="r2-location", r2=True
                )
                claim = repo.claim_media_cleanup()
                assert claim.job_id == "legacy_upload"
                assert claim.put_expires_at == rollout["started_at"] + timedelta(hours=24)
                assert repo.get_job("unowned")["user_id"] is None
            finally:
                repo.close()
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_cleanup_claims_recover_after_restart_and_fence_stale_completion():
    repo = JobRepository(database_url=TEST_POSTGRES_URL)
    repo.clear_all()
    now = datetime.now(timezone.utc) + timedelta(seconds=1)
    try:
        repo.create_job(
            job_id="cleanup_claim", source_type="uploaded_media", source_uri="uploads/source.mp4",
            title=None, block_defaults=[],
        )
        with repo.locked_job("cleanup_claim") as (conn, _):
            repo.record_put_grant(conn, "cleanup_claim", 86400)
            repo.record_put_grant(conn, "cleanup_claim", 60)
        assert repo.delete_job_if_inactive("cleanup_claim", cleanup_location="test-r2", r2=True)
        first = repo.claim_media_cleanup(now=now)
        assert first.attempts == 1
        assert first.put_expires_at > now + timedelta(hours=23)
        assert repo.claim_media_cleanup(now=now + timedelta(seconds=119)) is None
    finally:
        repo.close()

    restarted = JobRepository(database_url=TEST_POSTGRES_URL)
    try:
        second = restarted.claim_media_cleanup(now=now + timedelta(minutes=3))
        assert second.job_id == first.job_id and second.token != first.token
        assert second.attempts == 2
        restarted.finish_media_cleanup(first)
        assert restarted.media_cleanup_pending([first.job_id])
        retry_time = now + timedelta(minutes=5)
        restarted.finish_media_cleanup(second, retry_at=retry_time, error_category="media_sweep_failed")
        assert restarted.claim_media_cleanup(now=retry_time - timedelta(seconds=1)) is None
        retry = restarted.claim_media_cleanup(now=retry_time)
        assert retry.attempts == 3
        restarted.finish_media_cleanup(retry)
        assert not restarted.media_cleanup_pending([first.job_id])
    finally:
        restarted.close()


def test_guard_survives_restart_and_status_recovery_until_writer_confirmation():
    repo = JobRepository(database_url=TEST_POSTGRES_URL)
    repo.clear_all()
    try:
        repo.create_job(
            job_id="detached_job", source_type="uploaded_media", source_uri="uploads/source.mp4",
            title=None, block_defaults=[],
        )
        repo.set_erasure_guard("detached_job", "writer", "e2b", lifetime_sec=60)
        repo.update_job_status("detached_job", "running")
    finally:
        repo.close()

    restarted = JobRepository(database_url=TEST_POSTGRES_URL)
    try:
        restarted.recover_orphaned_jobs("restart")
        assert restarted.get_job("detached_job")["status"] == "failed"
        with pytest.raises(JobActiveError):
            restarted.delete_job_if_inactive("detached_job")
        restarted.clear_erasure_guard("detached_job", "writer")
        assert restarted.delete_job_if_inactive("detached_job")
    finally:
        restarted.close()


def test_provider_deadline_releases_only_quiescent_erasure_guards():
    repo = JobRepository(database_url=TEST_POSTGRES_URL)
    try:
        repo.clear_all()
        for job_id in ("provider_idle", "provider_pending", "provider_unknown"):
            repo.create_job(
                job_id=job_id, source_type="youtube_url", source_uri="https://example.com/video",
                title=None, block_defaults=[],
            )
            repo.set_erasure_guard(job_id, "remote", "e2b", lifetime_sec=60)
            repo.confirm_writer_timeout(job_id, "remote")
        with repo._connect() as conn:
            conn.execute("UPDATE job_erasure_guards SET provider_deadline = NOW() - INTERVAL '1 second'")
        repo.set_writer_publication_pending("provider_pending", "remote", True)
        repo.set_erasure_guard("provider_unknown", "remote", "e2b", lifetime_sec=120)
        assert repo.delete_job_if_inactive("provider_idle")
        for job_id in ("provider_pending", "provider_unknown"):
            with pytest.raises(JobActiveError):
                repo.delete_job_if_inactive(job_id)
    finally:
        repo.close()


@pytest.mark.parametrize("via_reconcile", [False, True])
def test_job_lease_claim_protects_active_and_recovers_expired_with_billing(via_reconcile: bool) -> None:
    repo = JobRepository(database_url=TEST_POSTGRES_URL, pool_min=1, pool_max=4)
    try:
        repo.clear_all()
        billing = BillingStore(connect=repo._connect)
        repo.billing = billing
        auth = AuthRepository(database_url=TEST_POSTGRES_URL, pool=repo._pool)
        user_row = auth.create_email_user(
            email=f"lease_{uuid4().hex[:8]}@example.com",
            name="Lease User",
            password_hash="not-used-in-unit-test",
        )
        uid = user_row.user_id
        billing.grant(uid, 50, reason="test_seed", idempotency_key=f"seed:{uid}")

        # Verify partial lease expiry index exists
        with repo._connect() as conn:
            idx_rows = conn.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
            ).fetchall()
            assert "jobs_lease_expiry_idx" in {r["indexname"] for r in idx_rows}

        defaults = create_default_registry().list_blocks()
        job_id = f"lease_job_{uuid4().hex[:8]}"
        repo.create_job(
            job_id=job_id,
            source_type="youtube_url",
            source_uri=f"https://youtu.be/{job_id}",
            title="Lease Test",
            user_id=uid,
            block_defaults=defaults,
        )
        repo.enqueue_job(job_id, action="run_all")
        claimed = repo.claim_next_queue_item(worker_id="worker-lease", lease_ttl_sec=120)
        assert claimed is not None
        assert claimed["lease_token"]
        assert claimed["lease_expires_at"]

        repo.update_job_status(job_id, "running")
        repo.update_block_state(job_id=job_id, block_name="transcriber", status="running")
        charge_key = repo.charge_analysis(job_id, 21)
        assert charge_key is not None
        assert billing.get_balance(uid) == 29

        # Even if updated_at looks old, an unexpired lease MUST NOT be failed or reconciled
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
        with repo._connect() as conn:
            conn.execute("UPDATE jobs SET updated_at = %s WHERE job_id = %s", (old_ts, job_id))
            conn.execute("UPDATE job_queue SET updated_at = %s WHERE job_id = %s", (old_ts, job_id))

        assert repo.recover_orphaned_jobs("startup check") == 0
        assert repo.reconcile_stale_jobs(stale_after_sec=60) == []
        assert repo.get_job(job_id)["status"] == "running"
        assert repo.get_job(job_id)["lease_token"] == claimed["lease_token"]
        assert billing.get_balance(uid) == 29

        # Expire the lease -> recovery clears lease, fails running state, and refunds unsettled charge
        with repo._connect() as conn:
            conn.execute(
                "UPDATE jobs SET lease_expires_at = clock_timestamp() - INTERVAL '5 seconds' WHERE job_id = %s",
                (job_id,),
            )

        if via_reconcile:
            assert repo.reconcile_stale_jobs(
                stale_after_sec=600,
                completed_charges=lambda _jid: set(),
            ) == [job_id]
        else:
            assert repo.recover_orphaned_jobs(
                "expired lease",
                completed_charges=lambda _jid: set(),
            ) == 1

        after = repo.get_job(job_id)
        assert after is not None
        assert after["status"] == "failed"
        assert after["lease_token"] is None
        assert after["lease_expires_at"] is None
        tr_blk = next(b for b in after["blocks"] if b["block_name"] == "transcriber")
        assert tr_blk["status"] == "failed"
        assert _queue_items(repo, job_id)[0]["status"] == "failed"
        assert billing.get_balance(uid) == 50
    finally:
        repo.close()


def test_job_lease_lifecycle_renew_verify_release_and_fencing() -> None:
    repo = JobRepository(database_url=TEST_POSTGRES_URL, pool_min=1, pool_max=4)
    try:
        repo.clear_all()
        job_id = f"lease_life_{uuid4().hex[:8]}"
        repo.create_job(
            job_id=job_id,
            source_type="youtube_url",
            source_uri=f"https://youtu.be/{job_id}",
            title="Lease Lifecycle",
            user_id="owner_1",
            block_defaults=[],
        )

        # Acquire sync lease
        wrong_user_token = repo.acquire_job_lease(job_id, user_id="other_user", lease_ttl_sec=60)
        assert wrong_user_token is None

        token = repo.acquire_job_lease(job_id, user_id="owner_1", lease_ttl_sec=60)
        assert token is not None
        assert repo.verify_job_lease(job_id, token) is True
        assert repo.verify_job_lease(job_id, str(uuid4())) is False
        assert repo.verify_job_lease(job_id, "not-a-uuid") is False

        # Second acquire fails while held
        assert repo.acquire_job_lease(job_id, user_id="owner_1", lease_ttl_sec=60) is None

        # Active lease blocks deletion
        with pytest.raises(JobActiveError):
            repo.delete_job_if_inactive(job_id)

        # Renew succeeds for holder and fails for wrong token
        before_exp = repo.get_job(job_id)["lease_expires_at"]
        assert repo.renew_job_lease(job_id, str(uuid4()), lease_ttl_sec=180) is False
        assert repo.renew_job_lease(job_id, token, lease_ttl_sec=180) is True
        after_exp = repo.get_job(job_id)["lease_expires_at"]
        assert after_exp is not None and before_exp is not None and after_exp > before_exp

        # Fenced clip writes reject stale/wrong lease tokens and accept the active holder
        clip_payload = {
            "clip_id": "clip_01",
            "title": "Clip 1",
            "hook": "Hook",
            "video_key": "output/clip_01.mp4",
            "subtitle_key": "output/clip_01.ass",
        }
        with pytest.raises(JobLeaseLostError):
            repo.save_job_clips(job_id, "owner_1", [clip_payload], lease_token=str(uuid4()))
        with pytest.raises(JobLeaseLostError):
            repo.upsert_job_clip(job_id, "owner_1", clip_payload, lease_token=str(uuid4()))

        saved = repo.save_job_clips(job_id, "owner_1", [clip_payload], lease_token=token)
        assert len(saved) == 1 and saved[0]["revision_id"]

        # Release fails for wrong token, succeeds for holder
        assert repo.release_job_lease(job_id, str(uuid4())) is False
        assert repo.release_job_lease(job_id, token) is True
        assert repo.verify_job_lease(job_id, token) is False
        assert repo.get_job(job_id)["lease_token"] is None

        # Queued claim fencing + cancel_job clearing lease
        q_item = repo.enqueue_job(job_id, action="run_all")
        assert repo.acquire_job_lease(job_id, user_id="owner_1") is None
        claimed = repo.claim_next_queue_item(worker_id="worker-fence", lease_ttl_sec=90)
        assert claimed is not None and claimed["queue_id"] == q_item["queue_id"]
        assert repo.complete_queue_item(
            claimed["queue_id"], status="completed", lease_token=str(uuid4())
        ) is False
        assert repo.verify_job_lease(job_id, claimed["lease_token"]) is True

        cancelled = repo.cancel_job(job_id)
        assert cancelled is not None
        assert cancelled["status"] == "cancelled"
        assert cancelled["lease_token"] is None
        assert cancelled["lease_expires_at"] is None
        assert repo.verify_job_lease(job_id, claimed["lease_token"]) is False
    finally:
        repo.close()


def test_patch_job_clip_overrides_persistent_draft_and_revision_conflict() -> None:
    repo = JobRepository(database_url=TEST_POSTGRES_URL, pool_min=1, pool_max=4)
    try:
        repo.clear_all()
        job_id = f"draft_job_{uuid4().hex[:8]}"
        repo.create_job(
            job_id=job_id,
            source_type="youtube_url",
            source_uri=f"https://youtu.be/{job_id}",
            title="Draft Job",
            user_id="draft_owner",
            block_defaults=[],
        )

        # Missing clip with non-empty expected_head_revision_id -> RevisionConflictError
        with pytest.raises(RevisionConflictError):
            repo.patch_job_clip_overrides(
                job_id,
                "clip_01",
                lambda clip: {**clip["overrides"], "subtitle_preset": "clean_karaoke"},
                user_id="draft_owner",
                expected_head_revision_id="stale-rev",
                draft_defaults={"title": "Draft Clip 1", "hook": "Great hook", "virality_score": 88},
            )
        assert repo.get_job_clip(job_id, "clip_01") is None

        # Missing clip with draft_defaults creates persistent draft row with fresh revision_id
        prev, draft = repo.patch_job_clip_overrides(
            job_id,
            "clip_01",
            lambda clip: {**clip["overrides"], "subtitle_preset": "clean_karaoke"},
            user_id="draft_owner",
            draft_defaults={
                "title": "Draft Clip 1",
                "hook": "Great hook",
                "virality_score": 88,
                "duration_sec": 35.0,
            },
        )
        assert prev == {}
        assert draft["render_status"] == "draft"
        assert draft["video_key"] == ""
        assert draft["subtitle_key"] == ""
        assert draft["overrides"] == {"subtitle_preset": "clean_karaoke"}
        rev1 = draft["revision_id"]
        assert rev1

        # Matching expected_head_revision_id succeeds and rotates revision_id
        prev2, updated = repo.patch_job_clip_overrides(
            job_id,
            "clip_01",
            lambda clip: {**clip["overrides"], "framing_mode": "fit_blur"},
            user_id="draft_owner",
            expected_head_revision_id=rev1,
        )
        assert prev2 == {"subtitle_preset": "clean_karaoke"}
        assert updated["overrides"] == {
            "subtitle_preset": "clean_karaoke",
            "framing_mode": "fit_blur",
        }
        rev2 = updated["revision_id"]
        assert rev2 and rev2 != rev1

        # Stale expected_head_revision_id raises RevisionConflictError without modifying DB
        with pytest.raises(RevisionConflictError):
            repo.patch_job_clip_overrides(
                job_id,
                "clip_01",
                lambda clip: {**clip["overrides"], "output_resolution": "1080p"},
                user_id="draft_owner",
                expected_head_revision_id=rev1,
            )
        persisted = repo.get_job_clip(job_id, "clip_01")
        assert persisted is not None
        assert persisted["revision_id"] == rev2
        assert persisted["overrides"] == {
            "subtitle_preset": "clean_karaoke",
            "framing_mode": "fit_blur",
        }
    finally:
        repo.close()


def test_job_config_preserves_explicit_clip_range_and_upload_fingerprint_dedupe() -> None:
    repo = JobRepository(database_url=TEST_POSTGRES_URL, pool_min=1, pool_max=4)
    try:
        repo.clear_all()
        # Default JobConfig() -> explicit_clip_range stays False across DB save & hydrate
        j_default = repo.create_job(
            job_id=f"cfg_default_{uuid4().hex[:8]}",
            source_type="youtube_url",
            source_uri="https://youtu.be/cfg_default",
            title="Default Config",
            user_id="cfg_user",
            block_defaults=[],
            job_config=JobConfig(),
            source_duration_sec=185.5,
        )
        assert j_default["job_config"]["explicit_clip_range"] is False
        assert j_default["source_duration_sec"] == 185.5
        hydrated_default = repo.get_job(j_default["job_id"])
        assert hydrated_default is not None
        assert hydrated_default["job_config"]["explicit_clip_range"] is False
        assert hydrated_default["source_duration_sec"] == 185.5

        # Explicit max_clips -> explicit_clip_range is True across DB save & hydrate
        j_explicit = repo.create_job(
            job_id=f"cfg_explicit_{uuid4().hex[:8]}",
            source_type="youtube_url",
            source_uri="https://youtu.be/cfg_explicit",
            title="Explicit Config",
            user_id="cfg_user",
            block_defaults=[],
            job_config={"max_clips": 4},
        )
        assert j_explicit["job_config"]["explicit_clip_range"] is True
        hydrated_explicit = repo.get_job(j_explicit["job_id"])
        assert hydrated_explicit is not None
        assert hydrated_explicit["job_config"]["explicit_clip_range"] is True

        # uploaded_media only deduplicates when upload_fingerprint is explicitly provided and matches
        j_up1 = repo.create_job(
            job_id=f"upload_a_{uuid4().hex[:8]}",
            source_type="uploaded_media",
            source_uri="uploads/clip.mp4",
            title="Upload A",
            user_id="cfg_user",
            block_defaults=[],
            upload_fingerprint="sha256:aaa111",
        )
        assert j_up1["upload_fingerprint"] == "sha256:aaa111"

        # Same filename without fingerprint or with different fingerprint -> NO dedupe
        assert repo.find_active_job_by_source("uploads/clip.mp4", user_id="cfg_user") is None
        assert repo.find_active_job_by_source(
            "uploads/clip.mp4", user_id="cfg_user", upload_fingerprint="sha256:bbb222"
        ) is None

        # Same filename AND matching fingerprint -> deduplicates to j_up1
        matched = repo.find_active_job_by_source(
            "uploads/clip.mp4", user_id="cfg_user", upload_fingerprint="sha256:aaa111"
        )
        assert matched is not None
        assert matched["job_id"] == j_up1["job_id"]
    finally:
        repo.close()


@pytest.mark.parametrize("startup", [True, False])
def test_clip_leases_isolate_siblings_and_expire_independently(atomic_job, startup):
    repo, job_id = atomic_job
    repo.update_analysis_status(job_id, "completed")
    repo.upsert_job_clip(job_id, None, {
        "clip_id": "clip_02", "video_key": "", "subtitle_key": "", "render_status": "draft",
    })

    def enqueue(clip_id):
        return repo.enqueue_clip_rerender_atomic(
            job_id, clip_id, lambda job, clip: (clip["overrides"], "renderer")
        )[1]

    first = enqueue("clip_01")
    second = enqueue("clip_02")
    first_claim = repo.claim_next_queue_item()
    second_claim = repo.claim_next_queue_item()
    assert first_claim["queue_id"] == first["queue_id"]
    assert second_claim["queue_id"] == second["queue_id"]
    assert first_claim["lease_token"] != second_claim["lease_token"]
    assert repo.get_job(job_id)["lease_token"] is None

    followup = enqueue("clip_01")
    assert repo.claim_next_queue_item() is None
    with repo._connect() as conn:
        conn.execute(
            "UPDATE job_queue SET lease_expires_at = clock_timestamp() - interval '1 second' WHERE queue_id = %s",
            (first["queue_id"],),
        )
    if startup:
        repo.recover_orphaned_jobs()
    else:
        assert job_id in repo.reconcile_stale_jobs(stale_after_sec=60)

    assert not repo.verify_queue_lease(first["queue_id"], first_claim["lease_token"])
    assert not repo.renew_clip_lease(first["queue_id"], first_claim["lease_token"], 60)
    assert repo.renew_clip_lease(second["queue_id"], second_claim["lease_token"], 60)
    assert repo.get_export_inputs(first["export_id"])["error_code"] == "lease_expired"
    assert repo.get_export_inputs(second["export_id"])["status"] == "exporting"
    assert repo.get_job_clip(job_id, "clip_01")["render_status"] == "rendering"
    assert repo.get_job(job_id)["analysis_status"] == "completed"
    assert repo.claim_next_queue_item()["queue_id"] == followup["queue_id"]
