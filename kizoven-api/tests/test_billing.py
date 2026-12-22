"""Credit accounting and Video Clipper billing against the isolated test database."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.platform.billing import grant
from app.platform.billing.errors import InsufficientCreditsError
from app.tools.clipper.pricing import analysis_cost, render_cost, rerender_cost
from app.tools.clipper.blocks.stubs import (
    StubClipFetcherAdapter,
    StubCuratorAdapter,
    StubIngestorAdapter,
    StubReframerAdapter,
    StubRendererAdapter,
    StubTranscriberAdapter,
)
from app.platform.config import Settings
from tests.test_api import TEST_POSTGRES_URL, _issue_auth_cookies, _make_app, _render_manifest


class MeasuredIngestor(StubIngestorAdapter):
    duration = 125.0

    def run(self, ctx):
        artifact = super().run(ctx)
        raw = artifact.model_dump()
        raw["duration_sec"] = self.duration
        ctx.workspace.resolve_artifact_path(self.output_artifact).write_text(
            json.dumps(raw), encoding="utf-8"
        )
        return artifact


class TwoClipCurator(StubCuratorAdapter):
    def run(self, ctx):
        plan = super().run(ctx)
        plan.clips.append(plan.clips[0].model_copy(update={"clip_id": "clip_02"}))
        ctx.workspace.write_json_artifact(self.output_artifact, plan)
        return plan


@pytest.fixture
def billing_app(tmp_path):
    app = _make_app(tmp_path)
    for adapter in (
        MeasuredIngestor(),
        StubTranscriberAdapter(),
        TwoClipCurator(),
        StubClipFetcherAdapter(),
        StubReframerAdapter(),
        StubRendererAdapter(),
    ):
        app.state.registry.register(adapter, activate=True)
    try:
        yield app
    finally:
        app.state.repo.close()


@pytest.fixture
def owner(billing_app):
    cookies, user = _issue_auth_cookies(billing_app, credits=0)
    return TestClient(billing_app, cookies=cookies), user


def _fund(app, user, amount, *, key="fund"):
    return app.state.billing.grant(user.user_id, amount, reason="test_funding", idempotency_key=key)


def _new_job(client, *, mode="auto", resolution="720p"):
    response = client.post("/api/jobs", json={
        "source_type": "youtube_url",
        "source_uri": "https://youtu.be/billing_test",
        "job_config": {"process_mode": mode, "output_resolution": resolution},
    })
    assert response.status_code == 201
    return f"/api/jobs/{response.json()['job_id']}"


def _entries(app, user):
    rows, cursor = app.state.billing.list_ledger(user.user_id, limit=100)
    assert cursor is None
    return list(reversed(rows))


def _accounting(app, user):
    entries = _entries(app, user)
    balance = 0
    for entry in entries:
        balance += entry["amount"]
        assert entry["balance_after"] == balance
        assert balance >= 0
    assert app.state.billing.get_balance(user.user_id) == balance
    return [(entry["entry_type"], entry["amount"], entry["clip_id"]) for entry in entries]


def test_rates_round_started_minutes_and_rerender_uses_render_price():
    cfg = Settings(_env_file=None)
    assert [analysis_cost(sec, cfg) for sec in (0.01, 60, 60.001, 125)] == [7, 7, 14, 21]
    assert (render_cost("720p", cfg), render_cost("1080p", cfg)) == (3, 4)
    assert rerender_cost("1080p", cfg) == render_cost("1080p", cfg)
    override = Settings(_env_file=None, credit_analysis_per_minute=10, credit_render_720p=9)
    assert analysis_cost(125, override) == 30
    assert rerender_cost("720p", override) == 9


@pytest.mark.parametrize("setting", ["CREDIT_ANALYSIS_PER_MINUTE", "CREDIT_RENDER_720P", "CREDIT_RENDER_1080P"])
@pytest.mark.parametrize("value", ["", "0", "-1", "1.5", "7.0", "invalid"])
def test_invalid_rate_overrides_prevent_startup(monkeypatch, setting, value):
    monkeypatch.setenv(setting, value)
    with pytest.raises(ValidationError, match=setting.lower()):
        Settings(_env_file=None)


def test_lazy_balance_idempotency_and_refund(billing_app, owner):
    _, user = owner
    store = billing_app.state.billing
    uid = user.user_id
    with billing_app.state.repo._connect() as conn:
        assert conn.execute("SELECT 1 FROM credit_accounts WHERE user_id = %s", (uid,)).fetchone() is None
    assert store.get_balance(uid) == 0
    with pytest.raises(InsufficientCreditsError):
        store.debit(uid, 1, reason="test", idempotency_key="unpaid")
    original = _fund(billing_app, user, 10)
    assert _fund(billing_app, user, 50) == original
    charge = store.debit(uid, 8, reason="render", idempotency_key="work", job_id="j", clip_id="c")
    assert store.debit(uid, 99, reason="render", idempotency_key="work") == charge
    refund = store.refund(uid, "work")
    assert store.refund(uid, "work") == refund
    assert (refund["job_id"], refund["clip_id"], refund["idempotency_key"]) == ("j", "c", "refund:work")
    assert _accounting(billing_app, user) == [("grant", 10, None), ("charge", -8, "c"), ("refund", 8, "c")]


def test_concurrent_debits_and_refunds(billing_app, owner):
    _, user = owner
    _fund(billing_app, user, 10)
    store = billing_app.state.billing

    def debit(key):
        gate.wait(timeout=10)
        try:
            return store.debit(user.user_id, 7, reason="test", idempotency_key=key)
        except InsufficientCreditsError:
            return None

    gate = Barrier(6)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(debit, ["shared"] * 5 + ["competing"]))
    charges = [entry for entry in results if entry is not None]
    assert len({entry["id"] for entry in charges}) == 1
    assert store.get_balance(user.user_id) == 3

    gate = Barrier(6)

    def refund(_):
        gate.wait(timeout=10)
        return store.refund(user.user_id, charges[0]["idempotency_key"])

    with ThreadPoolExecutor(max_workers=6) as pool:
        refunds = list(pool.map(refund, range(6)))
    assert len({entry["id"] for entry in refunds}) == 1
    assert _accounting(billing_app, user) == [("grant", 10, None), ("charge", -7, None), ("refund", 7, None)]


def test_billing_reads_require_session_and_paginate_owner_entries(billing_app, owner):
    client, user = owner
    for endpoint in ("balance", "ledger"):
        assert TestClient(billing_app).get(f"/api/billing/{endpoint}").status_code == 401
    balance = client.get("/api/billing/balance")
    assert balance.status_code == 200
    assert balance.json() == {
        "balance": 0,
        "rates": {"analysis_per_minute": 7, "render_per_clip": {"720p": 3, "1080p": 4}},
    }
    other_cookies, other = _issue_auth_cookies(billing_app, email="other@example.com", credits=0)
    other_client = TestClient(billing_app, cookies=other_cookies)
    _fund(billing_app, user, 1, key="one")
    _fund(billing_app, other, 99, key="other")
    _fund(billing_app, user, 2, key="two")
    _fund(billing_app, user, 3, key="three")

    response = client.get("/api/billing/ledger", params={"limit": 2, "user_id": other.user_id})
    assert response.status_code == 200
    first = response.json()
    assert [entry["amount"] for entry in first["entries"]] == [3, 2]
    assert set(first["entries"][0]) == {
        "entry_type", "amount", "balance_after", "reason", "job_id", "clip_id", "created_at",
    }
    assert first["next_cursor"]
    _fund(billing_app, user, 4, key="later")
    second = client.get("/api/billing/ledger", params={"limit": 2, "cursor": first["next_cursor"]}).json()
    assert [entry["amount"] for entry in second["entries"]] == [1]
    assert second["next_cursor"] is None
    assert [entry["amount"] for entry in other_client.get("/api/billing/ledger").json()["entries"]] == [99]
    assert other_client.get("/api/billing/balance").json()["balance"] == 99
    assert client.get("/api/billing/ledger?limit=101").status_code == 422
    assert client.get("/api/billing/ledger?cursor=invalid").status_code == 422


def test_operator_grant_cli(billing_app, owner, monkeypatch, capsys):
    _, user = owner
    monkeypatch.setattr(grant, "get_settings", lambda: Settings(_env_file=None, database_url=TEST_POSTGRES_URL))
    for email, amount, reason in ((user.email, "0", "preview"), ("unknown@example.com", "5", "preview"),
                                  (user.email, "5", " ")):
        with pytest.raises(SystemExit) as exc:
            grant.main(["--email", email, "--credits", amount, "--reason", reason])
        assert exc.value.code != 0
    assert _accounting(billing_app, user) == []
    grant.main(["--email", user.email.upper(), "--credits", "5", "--reason", "preview"])
    assert "Granted 5 credits" in capsys.readouterr().out
    assert _entries(billing_app, user)[0]["reason"] == "preview"
    assert _accounting(billing_app, user) == [("grant", 5, None)]


@pytest.mark.parametrize("suffix", [
    "/enqueue", "/run/ingestor", "/run/ingestor?async_mode=true", "/run-all", "/run-all?async_mode=true",
])
def test_preflight_402_starts_nothing(billing_app, owner, monkeypatch, suffix):
    client, user = owner
    _fund(billing_app, user, 6)
    url = _new_job(client)
    job_id = url.rsplit("/", 1)[-1]
    ingest = Mock()
    monkeypatch.setattr(billing_app.state.registry.get_active("ingestor"), "run", ingest)
    response = client.post(url + suffix)
    assert response.status_code == 402
    assert response.json() == {"code": "insufficient_credits"}
    assert client.get(url).json()["status"] == "created"
    assert billing_app.state.repo.get_queue_position(job_id) is None
    assert _accounting(billing_app, user) == [("grant", 6, None)]
    ingest.assert_not_called()


@pytest.mark.parametrize("mode", ["auto", "review"])
def test_analysis_measures_duration_once_before_transcriber(billing_app, owner, monkeypatch, mode):
    client, user = owner
    _fund(billing_app, user, 100)
    url = _new_job(client, mode=mode)
    adapter = billing_app.state.registry.get_active("transcriber")
    run = adapter.run

    def check_charge_then_transcribe(ctx):
        assert _entries(billing_app, user)[1]["amount"] == -21
        return run(ctx)

    monkeypatch.setattr(adapter, "run", check_charge_then_transcribe)
    response = client.post(url + "/run-all")
    assert response.status_code == 200
    expected = [("grant", 100, None), ("charge", -21, None)]
    if mode == "auto":
        assert response.json()["status"] == "completed"
        expected += [("charge", -3, "clip_01"), ("charge", -3, "clip_02")]
    else:
        assert response.json()["status"] == "awaiting_selection"
    assert _accounting(billing_app, user) == expected
    assert client.post(url + "/run-all").status_code == 200
    assert sum(row["reason"] == "analysis" for row in _entries(billing_app, user)) == 1


def test_analysis_402_after_ingest_and_retry(billing_app, owner, monkeypatch):
    client, user = owner
    _fund(billing_app, user, 7)
    url = _new_job(client, mode="review")
    adapter = billing_app.state.registry.get_active("transcriber")
    with monkeypatch.context() as patch:
        transcribe = Mock()
        patch.setattr(adapter, "run", transcribe)
        response = client.post(url + "/run-all")
        assert response.status_code == 402
        transcribe.assert_not_called()
    assert client.get(url).json()["error_code"] == "insufficient_credits"
    assert _accounting(billing_app, user) == [("grant", 7, None)]
    _fund(billing_app, user, 14, key="topup")
    assert client.post(url + "/run-all").json()["status"] == "awaiting_selection"
    assert _accounting(billing_app, user)[-1] == ("charge", -21, None)


@pytest.mark.parametrize("duration", [0, -1, None, True, "125", float("inf"), float("nan")])
def test_invalid_measured_duration_fails_without_charge(billing_app, owner, monkeypatch, duration):
    client, user = owner
    _fund(billing_app, user, 100)
    url = _new_job(client)
    monkeypatch.setattr(billing_app.state.registry.get_active("ingestor"), "duration", duration)
    transcribe = Mock()
    monkeypatch.setattr(billing_app.state.registry.get_active("transcriber"), "run", transcribe)
    with pytest.raises(ValueError, match="duration_sec"):
        client.post(url + "/run-all")
    assert client.get(url).json()["status"] == "failed"
    assert _accounting(billing_app, user) == [("grant", 100, None)]
    transcribe.assert_not_called()


@pytest.mark.parametrize("async_mode", [False, True])
def test_review_selection_charges_all_clips_or_none(billing_app, owner, monkeypatch, async_mode):
    client, user = owner
    _fund(billing_app, user, 28)
    url = _new_job(client, mode="review", resolution="1080p")
    assert client.post(url + "/run-all").json()["status"] == "awaiting_selection"
    before = client.get(url).json()
    payload = {"selected_clip_ids": ["clip_01", "clip_02", "clip_02"], "async_mode": async_mode}
    response = client.post(url + "/select-clips", json=payload)
    assert response.status_code == 402
    assert response.json() == {"code": "insufficient_credits"}
    assert client.get(url).json() == before
    assert _accounting(billing_app, user) == [("grant", 28, None), ("charge", -21, None)]

    _fund(billing_app, user, 1, key="topup")
    runner = billing_app.state.runner
    monkeypatch.setattr(runner, "_ensure_dispatcher_awake", Mock())
    monkeypatch.setattr(runner, "drain_queue_once", AsyncMock(return_value=0))
    response = client.post(url + "/select-clips", json=payload)
    assert response.status_code == (202 if async_mode else 200)
    assert response.json()["status"] == ("running" if async_mode else "completed")
    assert response.json()["job_config"]["selected_clip_ids"] == ["clip_01", "clip_02"]
    assert _accounting(billing_app, user)[-2:] == [("charge", -4, "clip_01"), ("charge", -4, "clip_02")]
    assert client.post(url + "/select-clips", json=payload).status_code == 409
    if async_mode:
        assert runner.startup_recover() == 0
        assert billing_app.state.billing.get_balance(user.user_id) == 0
        assert client.post(url + "/cancel").status_code == 200
        assert _accounting(billing_app, user)[-2:] == [("refund", 4, "clip_01"), ("refund", 4, "clip_02")]


def test_auto_402_keeps_analysis_and_starts_no_render(billing_app, owner, monkeypatch):
    client, user = owner
    _fund(billing_app, user, 26)
    url = _new_job(client)
    fetch = Mock()
    monkeypatch.setattr(billing_app.state.registry.get_active("clip_fetcher"), "run", fetch)
    response = client.post(url + "/run-all")
    assert response.status_code == 200
    paused = response.json()
    assert paused["status"] == "awaiting_selection"
    assert paused["analysis_status"] == "completed"
    assert paused["error_code"] == "insufficient_credits"
    assert paused["telemetry"]["auto_export_paused_reason"] == "insufficient_credits"
    assert [clip["render_status"] for clip in paused["clips"]] == ["draft", "draft"]
    assert all(clip["exports"] == [] for clip in paused["clips"])
    assert _accounting(billing_app, user) == [("grant", 26, None), ("charge", -21, None)]
    fetch.assert_not_called()


@pytest.mark.parametrize("block_name", ["transcriber", "curator"])
def test_failed_analysis_is_refunded_once_across_retry(billing_app, owner, monkeypatch, block_name):
    client, user = owner
    _fund(billing_app, user, 21)
    url = _new_job(client, mode="review")
    adapter = billing_app.state.registry.get_active(block_name)
    with monkeypatch.context() as patch:
        patch.setattr(adapter, "run", Mock(side_effect=RuntimeError("injected analysis failure")))
        with pytest.raises(RuntimeError, match="injected analysis failure"):
            client.post(url + "/run-all")
    assert client.get(url).json()["status"] == "failed"
    expected = [("grant", 21, None), ("charge", -21, None), ("refund", 21, None)]
    assert _accounting(billing_app, user) == expected
    assert client.post(url + "/run-all").json()["status"] == "awaiting_selection"
    assert billing_app.state.runner.startup_recover() == 0
    job_id = url.rsplit("/", 1)[-1]
    assert billing_app.state.repo.charge_analysis(job_id, 21) is None
    assert _accounting(billing_app, user) == [*expected, ("charge", -21, None)]


def test_partial_render_only_refunds_unfinished_clip(billing_app, owner, monkeypatch):
    client, user = owner
    _fund(billing_app, user, 27)
    url = _new_job(client)
    adapter = billing_app.state.registry.get_active("renderer")
    render = adapter.run

    def render_with_one_failure(ctx):
        if ctx.target_clip_id == "clip_02":
            raise RuntimeError("second clip failed")
        return render(ctx)

    monkeypatch.setattr(adapter, "run", render_with_one_failure)
    response = client.post(url + "/run-all")
    assert response.status_code == 200
    snapshot = response.json()
    assert snapshot["status"] == "completed"
    assert snapshot["export_summary"]["exported"] == snapshot["export_summary"]["failed"] == 1
    assert _accounting(billing_app, user) == [
        ("grant", 27, None), ("charge", -21, None), ("charge", -3, "clip_01"),
        ("charge", -3, "clip_02"), ("refund", 3, "clip_02"),
    ]


@pytest.mark.parametrize("analysis_output", [False, True])
def test_startup_recovery_uses_output_receipts_and_refunds_once(billing_app, owner, analysis_output):
    client, user = owner
    _fund(billing_app, user, 30)
    url = _new_job(client)
    job_id = url.rsplit("/", 1)[-1]
    runner = billing_app.state.runner
    repo = runner.repo
    repo.update_job_status(job_id, "running")
    analysis_key = repo.charge_analysis(job_id, 21)
    clip_keys = repo.charge_render_batch(job_id, ["clip_01", "clip_02"], 3)
    if analysis_output:
        workspace = runner._build_workspace(job_id)
        ctx = runner._build_context(repo.get_job(job_id), workspace)
        MeasuredIngestor().run(ctx)
        StubTranscriberAdapter().run(ctx)
        ctx.billing_keys[""] = analysis_key
        TwoClipCurator().run(ctx)
    manifest = _render_manifest("clip_01")
    manifest["outputs"][0]["billing_key"] = clip_keys["clip_01"]
    runner.storage.write_json(job_id, "06_render_manifest.json", manifest)
    assert runner.startup_recover() == 1
    assert runner.startup_recover() == 0
    assert client.get(url).json()["status"] == "failed"
    refunds = {row["clip_id"] for row in _entries(billing_app, user) if row["entry_type"] == "refund"}
    assert refunds == ({"clip_02"} if analysis_output else {None, "clip_02"})
    _accounting(billing_app, user)


def test_rerender_402_preserves_clip_and_failed_attempt_refunds_override_price(billing_app, owner, monkeypatch):
    client, user = owner
    _fund(billing_app, user, 30)
    url = _new_job(client)
    completed = client.post(url + "/run-all").json()
    original = completed["clips"][0]
    endpoint = url + "/clips/clip_01/rerender"
    response = client.post(endpoint, json={"output_resolution": "1080p"})
    assert response.status_code == 402
    assert response.json() == {"code": "insufficient_credits"}
    assert client.get(url).json()["clips"][0] == original

    _fund(billing_app, user, 1, key="topup")
    runner = billing_app.state.runner
    monkeypatch.setattr(runner.compute, "execute_media_batch", AsyncMock(side_effect=RuntimeError("rerender failed")))

    async def render():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=billing_app), base_url="http://test", cookies=client.cookies,
        ) as async_client:
            response = await async_client.post(endpoint, json={"output_resolution": "1080p"})
            assert response.status_code == 202
            await asyncio.gather(*runner._active_tasks)
            failed = (await async_client.get(url)).json()
            assert failed["status"] == "completed"
            assert failed["clips"][0]["render_status"] == "failed"

    asyncio.run(render())
    assert _accounting(billing_app, user)[-2:] == [("charge", -4, "clip_01"), ("refund", 4, "clip_01")]
    assert runner.startup_recover() == 0


def test_cancel_after_analysis_charge_refunds_unfinished_work(billing_app, owner, monkeypatch):
    client, user = owner
    _fund(billing_app, user, 30)
    url = _new_job(client, mode="review")
    runner = billing_app.state.runner

    async def cancel_work():
        charged = asyncio.Event()
        interrupted = asyncio.Event()

        async def stop_during_transcription(blocks, ctx, registry, storage, **kwargs):
            kwargs["on_block_start"]("ingestor")
            registry.get_active("ingestor").run(ctx)
            name = registry.get_active("ingestor").output_artifact
            storage.save_file(ctx.job_id, name, ctx.workspace.resolve_artifact_path(name))
            kwargs["on_block_complete"]("ingestor")
            kwargs["on_block_start"]("transcriber")
            charged.set()
            await interrupted.wait()
            raise RuntimeError("transcription interrupted")

        monkeypatch.setattr(runner.compute, "execute_media_batch", stop_during_transcription)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=billing_app), base_url="http://test", cookies=client.cookies,
        ) as async_client:
            task = asyncio.create_task(async_client.post(url + "/run-all"))
            await asyncio.wait_for(charged.wait(), 5)
            assert billing_app.state.billing.get_balance(user.user_id) == 9
            try:
                cancelled = await async_client.post(url + "/cancel")
                assert cancelled.json()["status"] == "cancelled"
            finally:
                interrupted.set()
            result = await asyncio.wait_for(task, 5)
            assert result.json()["status"] == "cancelled"
            assert (await async_client.post(url + "/cancel")).status_code == 200

    asyncio.run(cancel_work())
    assert _accounting(billing_app, user) == [
        ("grant", 30, None), ("charge", -21, None), ("refund", 21, None),
    ]


def test_auto_exports_planned_clips_and_preserves_unselected_drafts(billing_app, owner, monkeypatch):
    client, user = owner
    _fund(billing_app, user, 24)
    url = _new_job(client)
    curator = billing_app.state.registry.get_active("curator")
    curate = curator.run

    def plan_one_with_reserve(ctx):
        plan = curate(ctx)
        plan.target_max_clips = 1
        ctx.workspace.write_json_artifact(curator.output_artifact, plan)
        return plan

    monkeypatch.setattr(curator, "run", plan_one_with_reserve)
    completed = client.post(url + "/run-all").json()
    assert [(clip["clip_id"], clip["render_status"]) for clip in completed["clips"]] == [
        ("clip_01", "ready"), ("clip_02", "draft"),
    ]
    assert _accounting(billing_app, user)[-1] == ("charge", -3, "clip_01")


def test_review_can_enqueue_render_while_analysis_queue_is_still_claimed(billing_app, owner, monkeypatch):
    client, user = owner
    _fund(billing_app, user, 24)
    url = _new_job(client, mode="review")
    repo = billing_app.state.repo
    job_id = url.rsplit("/", 1)[-1]
    assert client.post(url + "/run-all").json()["status"] == "awaiting_selection"
    analysis = repo.enqueue_job(job_id, preserve_job_status=True)
    assert repo.claim_next_queue_item()["queue_id"] == analysis["queue_id"]
    runner = billing_app.state.runner
    monkeypatch.setattr(runner, "_ensure_dispatcher_awake", Mock())
    monkeypatch.setattr(runner, "drain_queue_once", AsyncMock(return_value=0))
    response = client.post(url + "/select-clips", json={"selected_clip_ids": ["clip_01"], "async_mode": True})
    assert response.status_code == 202
    assert repo.claim_next_queue_item() is None
    repo.complete_queue_item(analysis["queue_id"])
    render = repo.claim_next_queue_item()
    assert render["action"] == f"export_clip:clip_01:{render['export_id']}"
    assert _accounting(billing_app, user)[-1] == ("charge", -3, "clip_01")
