"""Concurrent credit accounting and upload/timeout regressions."""

import subprocess
import traceback
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest

from app.platform.billing.errors import InsufficientCreditsError
from app.platform.billing.store import Charge
from app.tools.clipper.blocks.clip_fetcher import LiveClipFetcherAdapter
from tests.test_billing import _accounting, _fund, billing_app, owner


def test_concurrent_debit_many_never_overspends(billing_app, owner):
    _, user = owner
    initial_balance = 16
    _fund(billing_app, user, initial_balance)
    store = billing_app.state.billing
    repo = billing_app.state.repo
    gate = Barrier(6)

    def debit_batch(attempt):
        charges = [
            Charge(3, "render", f"batch:{attempt}:first"),
            Charge(4, "render", f"batch:{attempt}:second"),
        ]
        gate.wait(timeout=10)
        try:
            with repo._connect() as conn:
                return store.debit_many(conn, user.user_id, charges)
        except InsufficientCreditsError:
            return None

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(debit_batch, range(6)))

    successful_batches = [batch for batch in results if batch is not None]
    assert len(successful_batches) == 2
    assert all([entry["amount"] for entry in batch] == [-3, -4] for batch in successful_batches)
    debits = [entry for batch in successful_batches for entry in batch]
    assert len({entry["idempotency_key"] for entry in debits}) == len(debits)
    assert store.get_balance(user.user_id) == initial_balance - sum(-entry["amount"] for entry in debits)
    assert _accounting(billing_app, user) == [
        ("grant", initial_balance, None),
        ("charge", -3, None),
        ("charge", -4, None),
        ("charge", -3, None),
        ("charge", -4, None),
    ]


def test_concurrent_refunds_apply_the_charge_key_only_once(billing_app, owner):
    _, user = owner
    _fund(billing_app, user, 10)
    store = billing_app.state.billing
    charge_key = "refund-race:charge"
    store.debit(user.user_id, 7, reason="analysis", idempotency_key=charge_key)
    gate = Barrier(6)

    def refund_charge(_attempt):
        gate.wait(timeout=10)
        return store.refund(user.user_id, charge_key)

    with ThreadPoolExecutor(max_workers=6) as pool:
        refunds = list(pool.map(refund_charge, range(6)))

    assert len({refund["id"] for refund in refunds}) == 1
    assert refunds[0]["idempotency_key"] == f"refund:{charge_key}"
    assert _accounting(billing_app, user) == [
        ("grant", 10, None), ("charge", -7, None), ("refund", 7, None),
    ]
    assert store.get_balance(user.user_id) == 10


def test_upload_endpoints_lock_after_created(billing_app, owner):
    client, _ = owner
    filename = "locked.mp4"
    created = client.post("/api/jobs", json={"source_type": "uploaded_media", "source_uri": filename})
    assert created.status_code == 201
    job_id = created.json()["job_id"]
    url = f"/api/jobs/{job_id}"
    assert client.post(f"{url}/upload-url", json={"filename": filename}).status_code == 200
    uploaded = client.put(f"{url}/upload-local", params={"filename": filename}, content=b"original")
    assert uploaded.status_code == 200

    for status in ("queued", "running", "in_progress", "awaiting_selection", "completed", "failed", "cancelled"):
        billing_app.state.repo.update_job_status(job_id, status)
        upload_url = client.post(f"{url}/upload-url", json={"filename": filename})
        upload_local = client.put(f"{url}/upload-local", params={"filename": filename}, content=b"replacement")
        for response in (upload_url, upload_local):
            assert response.status_code == 409, (status, response.text)
            assert response.json() == {"detail": "Upload is locked once job processing has started"}

    uploaded_file = billing_app.state.runner.jobs_dir / job_id / "uploads" / filename
    assert uploaded_file.read_bytes() == b"original"


def test_clip_fetcher_timeout_does_not_expose_proxy_credentials():
    proxy = "http://proxy-user:proxy-password@proxy.example:8888"
    cmd = ["yt-dlp", "--proxy", proxy]
    runner = Mock(side_effect=subprocess.TimeoutExpired(cmd, 2, stderr=proxy.encode()))
    adapter = LiveClipFetcherAdapter(ytdlp_bin="yt-dlp", cmd_runner=runner)

    with pytest.raises(RuntimeError) as exc:
        adapter._run_cmd(cmd, timeout=2, error_prefix="yt-dlp download failed")

    runner.assert_called_once_with(cmd, capture_output=True, text=True, timeout=2, check=False)
    assert str(exc.value) == "yt-dlp download failed: timed out after 2s"
    rendered_error = "".join(traceback.format_exception(exc.value))
    for sensitive in ("--proxy", proxy, "proxy-user", "proxy-password"):
        assert sensitive not in rendered_error
