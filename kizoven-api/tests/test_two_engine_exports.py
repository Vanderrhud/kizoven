"""Integration tests for the independent analysis and export engines."""

import asyncio
import threading
from unittest.mock import Mock

import httpx
import pytest

from app.tools.clipper.compute.adapter import LocalComputeAdapter
from tests.test_billing import _accounting, _fund, _new_job, billing_app, owner


@pytest.mark.parametrize("auto", [False, True])
def test_fanout_parallel_exports_freeze_edits_and_merge_all_manifests(billing_app, owner, monkeypatch, auto):
    client, user = owner
    _fund(billing_app, user, 40)
    url = _new_job(client, mode="auto" if auto else "review")
    runner = billing_app.state.runner
    repo = runner.repo
    job_id = url.rsplit("/", 1)[-1]
    runner.compute = LocalComputeAdapter(max_concurrent=2)
    runner.compute.bind_erasure_repository(repo)
    runner.embedded_worker = False

    async def run():
        both_rendering = asyncio.Event()
        release = threading.Event()
        presets = {}
        loop = asyncio.get_running_loop()
        renderer = runner.registry.get_active("renderer")
        render = renderer.run

        def render_with_gate(ctx):
            presets[ctx.target_clip_id] = ctx.clip_overrides.subtitle_preset
            if len(presets) == 2:
                loop.call_soon_threadsafe(both_rendering.set)
            assert release.wait(10)
            manifest = render(ctx)
            ctx.workspace.output_dir.mkdir(parents=True, exist_ok=True)
            for out in manifest.outputs:
                ctx.workspace.resolve_artifact_path(out.output_path).write_bytes(ctx.target_clip_id.encode())
                ctx.workspace.resolve_artifact_path(out.subtitle_path).write_text("[Script Info]", encoding="utf-8")
            return manifest

        monkeypatch.setattr(renderer, "run", render_with_gate)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=billing_app), base_url="http://test", cookies=client.cookies,
        ) as api:
            clip_url = f"{url}/clips/clip_01"
            if auto:
                assert (await api.post(url + "/run-all?async_mode=true")).status_code == 202
                assert await runner.worker_drain_once() == 1
                await asyncio.gather(*runner._active_tasks)
            else:
                paused = (await api.post(url + "/run-all")).json()
                assert paused["analysis_status"] == "completed"
                assert paused["export_summary"]["draft"] == 2
                assert (await api.patch(clip_url, json={"subtitle_preset": "viral_pop"})).status_code == 200
                selected = await api.post(url + "/select-clips", json={
                    "selected_clip_ids": ["clip_01", "clip_02"], "async_mode": True,
                })
                assert selected.status_code == 202

            queued = (await api.get(url)).json()
            assert queued["status"] == "running"
            assert queued["analysis_status"] == "completed"
            assert queued["export_summary"]["queued"] == 2
            for clip in queued["clips"]:
                assert clip["latest_export"]["revision_id"] == clip["head_revision_id"]
            frozen_id = queued["clips"][0]["head_revision_id"]
            assert await runner.worker_drain_once() == 2
            tasks = tuple(runner._active_tasks)
            try:
                await asyncio.wait_for(both_rendering.wait(), 5)
                with repo._connect() as conn:
                    rows = conn.execute(
                        "SELECT lease_token FROM job_queue WHERE job_id = %s AND status = 'claimed'",
                        (job_id,),
                    ).fetchall()
                assert len({row["lease_token"] for row in rows}) == 2
                edit = await api.patch(clip_url, json={
                    "subtitle_preset": "clean_karaoke",
                    "subtitle_style": {"uppercase": True, "text_color": "#123456"},
                    "expected_head_revision_id": frozen_id,
                })
                assert edit.status_code == 200
                new_head = edit.json()["head_revision_id"]
            finally:
                release.set()
            await asyncio.gather(*tasks)

            result = (await api.get(url)).json()
            assert result["status"] == "completed"
            assert result["export_summary"]["exported"] == 2
            first, second = result["clips"]
            assert presets["clip_01"] == (None if auto else "viral_pop")
            assert first["head_revision_id"] == new_head != frozen_id
            assert first["exported_revision_id"] == frozen_id
            assert first["has_unrendered_edits"] is True
            assert second["head_revision_id"] == second["exported_revision_id"]
            assert second["has_unrendered_edits"] is False
            for rel, field in [
                ("04_clips_raw.json", "clips"), ("04_crop_plan.json", "plans"),
                ("06_render_manifest.json", "outputs"),
            ]:
                manifest = runner.storage.read_json(job_id, rel)
                assert {entry["clip_id"] for entry in manifest[field]} == {"clip_01", "clip_02"}
            assert runner.storage.exists(job_id, first["video_key"])
            assert runner.storage.exists(job_id, second["video_key"])

    asyncio.run(run())


def test_failed_clip_retry_charges_once_and_preserves_sibling_receipt(billing_app, owner, monkeypatch):
    client, user = owner
    _fund(billing_app, user, 27)
    url = _new_job(client)
    runner = billing_app.state.runner
    renderer = runner.registry.get_active("renderer")
    render = renderer.run

    def fail_second(ctx):
        if ctx.target_clip_id == "clip_02":
            raise RuntimeError("FFmpeg rejected the clip")
        return render(ctx)

    monkeypatch.setattr(renderer, "run", fail_second)
    completed = client.post(url + "/run-all").json()
    first, second = completed["clips"]
    assert first["latest_export"]["status"] == "exported"
    assert second["latest_export"]["status"] == "failed"
    failed_id = second["latest_export"]["export_id"]
    assert _accounting(billing_app, user)[-2:] == [
        ("charge", -3, "clip_02"), ("refund", 3, "clip_02"),
    ]
    monkeypatch.setattr(renderer, "run", render)
    monkeypatch.setattr(runner, "_ensure_dispatcher_awake", Mock())

    async def retry():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=billing_app), base_url="http://test", cookies=client.cookies,
        ) as api:
            response = await api.post(url + "/clips/clip_02/rerender")
            assert response.status_code == 202
            await asyncio.gather(*runner._active_tasks)
            return (await api.get(url)).json()

    settled = asyncio.run(retry())
    unchanged, retried = settled["clips"]
    assert unchanged == first
    assert [entry["status"] for entry in retried["exports"]] == ["exported", "failed"]
    assert retried["exports"][1]["export_id"] == failed_id
    assert settled["analysis_status"] == "completed"
    assert settled["export_summary"]["exported"] == 2
    assert _accounting(billing_app, user)[-2:] == [
        ("refund", 3, "clip_02"), ("charge", -3, "clip_02"),
    ]



def test_expired_clip_refunds_once_while_healthy_sibling_keeps_its_lease(billing_app, owner):
    client, user = owner
    _fund(billing_app, user, 27)
    url = _new_job(client, mode="review")
    runner = billing_app.state.runner
    runner.embedded_worker = False
    repo = runner.repo
    assert client.post(url + "/run-all").json()["status"] == "awaiting_selection"
    assert client.post(url + "/select-clips", json={
        "selected_clip_ids": ["clip_01", "clip_02"], "async_mode": True,
    }).status_code == 202
    expired = repo.claim_next_queue_item()
    sibling = repo.claim_next_queue_item()
    with repo._connect() as conn:
        conn.execute(
            "UPDATE job_queue SET lease_expires_at = clock_timestamp() - interval '1 second' WHERE queue_id = %s",
            (expired["queue_id"],),
        )
    assert runner.startup_recover() == 1
    assert runner.startup_recover() == 0
    assert repo.verify_queue_lease(sibling["queue_id"], sibling["lease_token"])
    assert _accounting(billing_app, user)[-1:] == [("refund", 3, expired["clip_id"])]
    assert sum(entry[0] == "refund" for entry in _accounting(billing_app, user)) == 1
    snapshot = client.get(url).json()
    assert snapshot["status"] == "running"
    assert snapshot["analysis_status"] == "completed"
    assert snapshot["export_summary"]["exporting"] == snapshot["export_summary"]["failed"] == 1
