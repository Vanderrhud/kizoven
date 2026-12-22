"""Video Clipper runtime and standalone worker loop."""

from __future__ import annotations

import asyncio
import logging
import signal
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import psycopg

from app.platform.billing.store import BillingStore
from app.platform.config import Settings, get_settings
from app.platform.identity.store import AuthRepository
from app.platform.storage.adapter import StorageAdapter, create_storage_adapter
from app.tools.clipper.blocks.stubs import create_default_registry
from app.tools.clipper.compute.adapter import create_compute_adapter
from app.tools.clipper.db import JOB_QUEUE_CHANNEL, JobRepository
from app.tools.clipper.runner import JobRunner


logger = logging.getLogger(__name__)

_SHUTDOWN_GRACE_SEC = 30.0

_MEDIA_REQUEST_BUDGET = 2.0


def _sweep_media_cleanup(
    repo: JobRepository,
    storage: StorageAdapter,
    jobs_dir: Path,
    *,
    job_ids: list[str] | None = None,
    clock: Callable[[], datetime] | None = None,
) -> bool:
    """Process due cleanup records off the event loop and outside parent transactions."""
    location = storage.cleanup_location(jobs_dir)
    deadline = time.monotonic() + _MEDIA_REQUEST_BUDGET if job_ids is not None else None
    for _ in range(16):
        if deadline is not None and time.monotonic() >= deadline:
            break
        claim = repo.claim_media_cleanup(job_ids=job_ids, now=clock() if clock is not None else None)
        if claim is None:
            break
        error = None
        if claim.location != location:
            error = "storage_location_unavailable"
        else:
            try:
                storage.delete_job_storage(claim.job_id)
            except Exception:
                error = "media_sweep_failed"
            else:
                # R2 validates the signature at request start. The deployment has
                # no verified upper bound for an already accepted PUT to finish.
                if claim.put_expires_at is not None:
                    error = "r2_put_quiescence_unknown"

        if error is None:
            repo.finish_media_cleanup(claim)
        else:
            if claim.attempts == 1 or claim.attempts % 10 == 0:
                logger.warning("Job media cleanup pending (%s), job_id=%s", error, claim.job_id)
            now = clock() if clock is not None else datetime.now(timezone.utc)
            retry_at = now + timedelta(seconds=min(300, 2 ** min(claim.attempts, 9)))
            if claim.put_expires_at is not None and now < claim.put_expires_at < retry_at:
                retry_at = claim.put_expires_at
            repo.finish_media_cleanup(claim, retry_at=retry_at, error_category=error)
    return job_ids is not None and repo.media_cleanup_pending(job_ids)


def create_job_runtime(cfg: Settings, *, embedded_worker: bool) -> tuple[JobRunner, AuthRepository]:
    """Build the job runtime shared by the API and worker."""
    if cfg.storage_backend == "local":
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        cfg.jobs_dir.mkdir(parents=True, exist_ok=True)

    repo = JobRepository(
        database_url=cfg.database_url,
        pool_min=cfg.db_pool_min,
        pool_max=cfg.db_pool_max,
        default_lease_ttl_sec=cfg.job_lease_ttl_sec,
    )
    try:
        auth_repo = AuthRepository(
            database_url=cfg.database_url,
            pool=repo._pool,
        )
        billing = BillingStore(connect=repo._connect)
        registry = create_default_registry(cfg)
        storage = create_storage_adapter(cfg)
        compute = create_compute_adapter(cfg)
        runner = JobRunner(
            repo=repo,
            registry=registry,
            jobs_dir=cfg.jobs_dir,
            storage=storage,
            compute=compute,
            billing=billing,
            settings=cfg,
            embedded_worker=embedded_worker,
            stale_after_sec=int(cfg.e2b_sandbox_timeout_sec) + 120,
        )
    except BaseException:
        repo.close()
        raise
    return runner, auth_repo


async def reconcile_loop(runner: JobRunner, cfg: Settings, *, interval: float | None = None) -> None:
    if interval is None:
        interval = max(10, min(60, int(cfg.job_lease_heartbeat_sec)))
    while True:
        await asyncio.sleep(interval)
        try:
            runner.reconcile_stale_jobs()
        except Exception:
            logger.exception("Job reconciliation failed")


async def _cleanup_loop(runner: JobRunner, *, interval: float) -> None:
    while True:
        sweep = asyncio.create_task(asyncio.to_thread(
            _sweep_media_cleanup, runner.repo, runner.storage, runner.jobs_dir
        ))
        try:
            await asyncio.shield(sweep)
        except asyncio.CancelledError:
            # Finish the storage operation before its database pool closes.
            await asyncio.gather(sweep, return_exceptions=True)
            raise
        except Exception:
            logger.exception("Job media cleanup failed")
        await asyncio.sleep(interval)


async def run_worker(
    settings: Settings | None = None,
    *,
    once: bool = False,
    poll_interval: float | None = None,
    reconcile_interval: float | None = None,
    cleanup_interval: float = 2.0,
) -> None:
    cfg = settings or get_settings()
    if poll_interval is None:
        poll_interval = cfg.worker_poll_interval_sec
    # Only the standalone loop dispatches work, even if EMBEDDED_WORKER is true.
    runner, _ = create_job_runtime(cfg, embedded_worker=False)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals = (signal.SIGTERM, signal.SIGINT)
    background: list[asyncio.Task[None]] = []
    try:
        with runner.repo.notifications.watch(JOB_QUEUE_CHANNEL) as wake:
            def request_stop() -> None:
                stop.set()
                wake.set()

            for sig in signals:
                loop.add_signal_handler(sig, request_stop)
            runner.startup_recover()

            if once:
                await runner.worker_drain_once()
                tasks = asyncio.create_task(runner.wait_for_dispatched_tasks())
                stopping = asyncio.create_task(stop.wait())
                try:
                    await asyncio.wait((tasks, stopping), return_when=asyncio.FIRST_COMPLETED)
                finally:
                    stopping.cancel()
                    # If signaled, the outer shutdown applies the grace period.
                    if not tasks.done():
                        tasks.cancel()
                    await asyncio.gather(tasks, stopping, return_exceptions=True)
                return

            background = [
                asyncio.create_task(reconcile_loop(runner, cfg, interval=reconcile_interval)),
                asyncio.create_task(_cleanup_loop(runner, interval=cleanup_interval)),
            ]
            while not stop.is_set():
                wake.clear()
                try:
                    await runner.worker_drain_once(on_slot_available=wake.set)
                except psycopg.Error:
                    logger.exception("Job queue drain failed")
                try:
                    await asyncio.wait_for(wake.wait(), timeout=poll_interval)
                except TimeoutError:
                    pass
    finally:
        for task in background:
            task.cancel()
        try:
            await asyncio.gather(
                runner.wait_for_dispatched_tasks(grace_sec=_SHUTDOWN_GRACE_SEC),
                *background,
                return_exceptions=True,
            )
        finally:
            for sig in signals:
                loop.remove_signal_handler(sig)
            runner.repo.close()
