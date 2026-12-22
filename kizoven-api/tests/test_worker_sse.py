"""Integration coverage for split workers and durable SSE."""

import asyncio
import json
import os
import signal
import sys
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.tools.clipper.routes import job_events
from app.platform.config import Settings
from app.main import create_app
from app.tools.clipper.runner import JobRunner
from app.tools.clipper.db import JOB_EVENTS_CHANNEL, JOB_QUEUE_CHANNEL, JobRepository
from tests.test_api import TEST_POSTGRES_URL, _create_sample_mp4, _issue_auth_cookies, _job_queue_rows


@pytest.fixture
def split_app(tmp_path):
    cfg = Settings(
        _env_file=None,
        database_url=f"{TEST_POSTGRES_URL}?application_name=wave_a1_api_{uuid4().hex}",
        data_dir=tmp_path / "data",
        jobs_dir=tmp_path / "jobs",
        storage_backend="local",
        compute_backend="local",
        embedded_worker=False,
        sse_poll_interval_sec=60,
    )
    app = create_app(cfg)
    repo = app.state.repo
    try:
        repo.clear_all()
        app.state.auth_repo.clear_all()
        yield app
    finally:
        repo.close()


def _create_job(client):
    response = client.post("/api/jobs", json={"source_type": "uploaded_media", "source_uri": "input.mp4"})
    assert response.status_code == 201, response.text
    return response.json()["job_id"]


def _frames(body):
    return [int(line.removeprefix("id: ")) for line in body.splitlines() if line.startswith("id: ")]


async def _stream(app, job_id, cookies, user):
    async def receive():
        await asyncio.Event().wait()

    cookie = "; ".join(f"{key}={value}" for key, value in cookies.items())
    request = Request({
        "type": "http", "method": "GET", "app": app,
        "headers": [(b"cookie", cookie.encode())],
    }, receive)
    response = await job_events(job_id, request, once=False, current_user=user)
    return response.body_iterator


def _all_listener_connections(repo, application_name):
    with repo._connect() as conn:
        rows = conn.execute(
            """
            SELECT pid FROM pg_stat_activity
            WHERE application_name = %s AND query = 'LISTEN kizoven_job_queue'
            """,
            (application_name,),
        ).fetchall()
        return [row["pid"] for row in rows]


async def _wait_for_listener(repo, application_name):
    async with asyncio.timeout(10):
        while not (pids := _all_listener_connections(repo, application_name)):
            await asyncio.sleep(0.02)
    assert len(pids) == 1
    return pids[0]


def test_split_api_skips_recovery_and_enqueues_without_claiming(split_app, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("The split API started worker execution or maintenance")

    monkeypatch.setattr(JobRunner, "startup_recover", unexpected)
    monkeypatch.setattr(JobRunner, "reconcile_stale_jobs", unexpected)
    monkeypatch.setattr(JobRunner, "worker_drain_once", unexpected)
    monkeypatch.setattr("app.main.reconcile_loop", unexpected)
    monkeypatch.setattr("app.main._sweep_media_cleanup", unexpected)
    app = create_app(split_app.state.settings)
    cookies, _ = _issue_auth_cookies(app)
    with TestClient(app, cookies=cookies) as client:
        job_id = _create_job(client)
        response = client.post(f"/api/jobs/{job_id}/enqueue")
        assert response.status_code == 202
        assert response.json()["status"] == "queued"
        queue, = _job_queue_rows(app.state.repo, job_id)
        assert queue["status"] == "queued"
        assert app.state.repo.get_job(job_id)["lease_token"] is None


def test_sse_replays_in_order_prefers_query_and_snapshots_on_fresh_connect(split_app):
    app = split_app
    runner = app.state.runner
    cookies, _ = _issue_auth_cookies(app)
    with TestClient(app, cookies=cookies) as client:
        job_id = _create_job(client)
        assert _frames(client.get(f"/api/jobs/{job_id}/events?once=true").text) == []
        for status in ("queued", "running", "completed"):
            runner.repo.update_job_status(job_id, status)
            assert runner._broadcast(job_id)["status"] == status
        first, second, third = [event["event_id"] for event in runner.repo.list_job_events(job_id, 0)]
        url = f"/api/jobs/{job_id}/events"
        assert _frames(client.get(url).text) == [third]
        assert _frames(client.get(url, headers={"Last-Event-ID": str(first)}).text) == [second, third]
        assert _frames(client.get(url, params={"after_event_id": second}, headers={
            "Last-Event-ID": str(first)
        }).text) == [third]
        assert _frames(client.get(url, params={"after_event_id": "bad", "once": True}, headers={
            "Last-Event-ID": str(first)
        }).text) == [third]
        assert _frames(client.get(url, params={"after_event_id": third, "once": True}).text) == [third]


def test_sse_polling_covers_snapshot_race_and_revocation(split_app, monkeypatch):
    async def _run():
        app = split_app
        repo = app.state.repo
        app.state.settings.sse_poll_interval_sec = 0.03
        cookies, user = _issue_auth_cookies(app)
        job_id = _create_job(TestClient(app, cookies=cookies))
        prior = repo.append_job_event(job_id, {"status": "queued"})
        connect = psycopg.connect
        listener_failed = asyncio.Event()
        loop = asyncio.get_running_loop()

        def unavailable_listener(*args, **kwargs):
            if kwargs.get("autocommit"):
                loop.call_soon_threadsafe(listener_failed.set)
                raise psycopg.OperationalError("Listener unavailable")
            return connect(*args, **kwargs)

        monkeypatch.setattr(psycopg, "connect", unavailable_listener)
        latest_event_id = repo.get_latest_job_event_id

        def read_cursor_then_publish(job_id):
            cursor = latest_event_id(job_id)
            repo.append_job_event(job_id, {"status": "running"})
            return cursor

        monkeypatch.setattr(repo, "get_latest_job_event_id", read_cursor_then_publish)
        stream = await _stream(app, job_id, cookies, user)
        try:
            assert _frames(await anext(stream)) == [prior]
            assert _frames(await asyncio.wait_for(anext(stream), 2)) == [latest_event_id(job_id)]
            await asyncio.wait_for(listener_failed.wait(), 2)
            pending = asyncio.create_task(anext(stream))
            await asyncio.sleep(0.06)
            polled = repo.append_job_event(job_id, {"status": "running", "progress": 1})
            assert _frames(await asyncio.wait_for(pending, 2)) == [polled]
            assert app.state.auth_repo.revoke_session_by_token(cookies["kizoven_session"])
            repo.append_job_event(job_id, {"status": "completed"})
            with pytest.raises(StopAsyncIteration):
                await asyncio.wait_for(anext(stream), 2)
        finally:
            await stream.aclose()

    asyncio.run(_run())


def test_shared_listener_reconnect_and_job_fanout(split_app):
    async def _run():
        repo = split_app.state.repo
        hub = repo.notifications
        app_name = repo.database_url.split("application_name=")[1]
        sibling = JobRepository(repo.database_url)
        try:
            assert sibling.notifications is hub
            with (
                hub.watch(JOB_EVENTS_CHANNEL, "job_a") as first,
                sibling.notifications.watch(JOB_EVENTS_CHANNEL, "job_a") as second,
                hub.watch(JOB_EVENTS_CHANNEL, "job_b") as other,
                hub.watch(JOB_QUEUE_CHANNEL) as queue,
            ):
                await asyncio.wait_for(asyncio.gather(
                    first.wait(), second.wait(), other.wait(), queue.wait()
                ), 3)
                pid = await _wait_for_listener(repo, app_name)
                for event in (first, second, other, queue):
                    event.clear()
                with repo._connect() as conn:
                    conn.execute("SELECT pg_notify(%s, %s)", (JOB_EVENTS_CHANNEL, "job_a:1"))
                await asyncio.wait_for(asyncio.gather(first.wait(), second.wait()), 3)
                assert not other.is_set()
                assert not queue.is_set()

                with repo._connect() as conn:
                    assert conn.execute("SELECT pg_terminate_backend(%s) AS closed", (pid,)).fetchone()["closed"]
                await asyncio.wait_for(asyncio.gather(other.wait(), queue.wait()), 3)
                assert await _wait_for_listener(repo, app_name) != pid
        finally:
            sibling.close()

    asyncio.run(_run())


@pytest.mark.parametrize("once", [True, False], ids=["once", "notify-and-sigterm"])
def test_standalone_worker_process_claims_and_streams(split_app, tmp_path, once):
    async def _run():
        app = split_app
        repo = app.state.repo
        cookies, user = _issue_auth_cookies(app)
        source = _create_sample_mp4(tmp_path / "input.mp4")
        job_id = _create_job(TestClient(app, cookies=cookies))
        environment = {
            **os.environ,
            "DATABASE_URL": f"{TEST_POSTGRES_URL}?application_name=wave_a1_worker_{uuid4().hex}",
            "DATA_DIR": str(app.state.settings.data_dir),
            "JOBS_DIR": str(app.state.settings.jobs_dir),
            "STORAGE_BACKEND": "local",
            "COMPUTE_BACKEND": "local",
            "EMBEDDED_WORKER": "false",
            "MIN_SOURCE_DURATION_SEC": "1",
            "WORKER_POLL_INTERVAL_SEC": "60",
        }
        worker_app_name = environment["DATABASE_URL"].split("application_name=")[1]
        api_app_name = repo.database_url.split("application_name=")[1]
        stream = await _stream(app, job_id, cookies, user)
        child = None
        try:
            assert '"status": "created"' in await anext(stream)
            await _wait_for_listener(repo, api_app_name)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test", cookies=cookies
            ) as client:
                async def enqueue():
                    response = await client.post(f"/api/jobs/{job_id}/enqueue", params={"action": "run_block:ingestor"})
                    assert response.status_code == 202, response.text

                uploaded = await client.put(
                    f"/api/jobs/{job_id}/upload-local", params={"filename": "input.mp4"}, content=source.read_bytes()
                )
                assert uploaded.status_code == 200, uploaded.text
                if once:
                    await enqueue()
                    assert _job_queue_rows(repo, job_id)[0]["status"] == "queued"
                child = await asyncio.create_subprocess_exec(
                    sys.executable, "-m", "app.worker", *(["--once"] if once else []),
                    env=environment, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
                if not once:
                    await _wait_for_listener(repo, worker_app_name)
                    await enqueue()

            event_ids = []
            saw_running = False
            async with asyncio.timeout(15):
                while True:
                    frame = await anext(stream)
                    event_ids.extend(_frames(frame))
                    payload = json.loads(next(line.removeprefix("data: ") for line in frame.splitlines()
                                              if line.startswith("data: ")))
                    ingestor = next(block for block in payload["blocks"] if block["block_name"] == "ingestor")
                    if ingestor["status"] == "running" and not saw_running:
                        saw_running = True
                        if not once:
                            child.send_signal(signal.SIGTERM)
                    if "01_meta.json" in payload["artifacts"] and ingestor["status"] == "completed":
                        break
            _, stderr = await asyncio.wait_for(child.communicate(), 10)
            assert child.returncode == 0, stderr.decode()
            assert saw_running
            assert len(event_ids) >= 2 and event_ids == sorted(set(event_ids))
            queue, = _job_queue_rows(repo, job_id)
            assert queue["status"] == "completed", queue
            assert repo.get_job(job_id)["lease_token"] is None
            assert not _all_listener_connections(repo, worker_app_name)
        finally:
            await stream.aclose()
            if child is not None and child.returncode is None:
                child.terminate()
                await asyncio.wait_for(child.communicate(), 10)

    asyncio.run(_run())
