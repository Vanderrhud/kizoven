"""FastAPI application entry point serving REST API and static Web Workbench."""

import asyncio
import logging
import time
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AsyncIterator, Callable

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router as api_router
from app.auth.account_routes import router as account_router
from app.auth.routes import router as auth_router
from app.auth.store import AuthRepository
from app.billing.errors import InsufficientCreditsError
from app.billing.routes import router as billing_router
from app.billing.store import BillingStore
from app.blocks.stubs import create_default_registry
from app.compute.adapter import create_compute_adapter
from app.config import Settings, get_settings
from app.orchestrator.runner import JobRunner
from app.storage.adapter import StorageAdapter, create_storage_adapter
from app.storage.db import JobRepository


logger = logging.getLogger(__name__)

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


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and wire the Auto-Clipper FastAPI application."""
    cfg = settings or get_settings()
    if cfg.storage_backend == "local":
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        cfg.jobs_dir.mkdir(parents=True, exist_ok=True)

    repo = JobRepository(
        database_url=cfg.database_url,
        pool_min=cfg.db_pool_min,
        pool_max=cfg.db_pool_max,
        default_lease_ttl_sec=cfg.job_lease_ttl_sec,
    )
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
        stale_after_sec=int(cfg.e2b_sandbox_timeout_sec) + 120,
    )
    # Perform immediate lease-aware startup crash recovery for expired/orphaned jobs
    runner.startup_recover()

    reconcile_interval_sec = max(10, min(60, int(cfg.job_lease_heartbeat_sec)))

    async def _reconcile_loop() -> None:
        while True:
            await asyncio.sleep(reconcile_interval_sec)
            try:
                runner.reconcile_stale_jobs()
            except Exception:
                pass

    cleanup_tasks: set[asyncio.Task[bool]] = set()
    active_cleanup: asyncio.Task[bool] | None = None

    async def _run_cleanup(job_ids: list[str] | None = None) -> bool:
        try:
            return await asyncio.to_thread(
                _sweep_media_cleanup, repo, runner.storage, runner.jobs_dir, job_ids=job_ids
            )
        except Exception:
            logger.error("Job media cleanup could not update its durable queue")
            return True

    def _start_cleanup(job_ids: list[str] | None = None) -> asyncio.Task[bool]:
        nonlocal active_cleanup
        task = asyncio.create_task(_run_cleanup(job_ids))
        active_cleanup = task
        cleanup_tasks.add(task)
        task.add_done_callback(cleanup_tasks.discard)
        return task

    async def attempt_media_cleanup(job_ids: list[str]) -> bool:
        if not job_ids:
            return False
        deadline = time.monotonic() + _MEDIA_REQUEST_BUDGET
        if active_cleanup is not None and not active_cleanup.done():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            try:
                await asyncio.wait_for(asyncio.shield(active_cleanup), remaining)
            except asyncio.TimeoutError:
                return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return await asyncio.to_thread(repo.media_cleanup_pending, job_ids)
        task = _start_cleanup(job_ids)
        try:
            return await asyncio.wait_for(asyncio.shield(task), remaining)
        except asyncio.TimeoutError:
            return True

    async def _cleanup_loop() -> None:
        while True:
            if active_cleanup is None or active_cleanup.done():
                await asyncio.shield(_start_cleanup())
            await asyncio.sleep(2)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        runner.startup_recover()
        if repo.unresolved_erasure_guards():
            logger.warning("Job erasure guards survived restart and await writer quiescence")
        await runner.drain_queue_once()
        reconciler_task = asyncio.create_task(_reconcile_loop())
        cleanup_task = asyncio.create_task(_cleanup_loop())
        try:
            yield
        finally:
            reconciler_task.cancel()
            cleanup_task.cancel()
            with suppress(asyncio.CancelledError):
                await reconciler_task
            with suppress(asyncio.CancelledError):
                await cleanup_task
            if cleanup_tasks:
                await asyncio.gather(*cleanup_tasks)
            repo.close()

    app = FastAPI(
        title="Auto-Clipper Workbench",
        version="0.2.0",
        description="Modular 6-block Lego video clipping engine (Hybrid Control-Plane Workbench).",
        lifespan=lifespan,
    )
    origins = [
        o.strip()
        for o in str(getattr(cfg, "cors_allow_origins", "") or "").split(",")
        if o.strip()
    ]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials="*" not in origins,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.state.settings = cfg
    app.state.repo = repo
    app.state.auth_repo = auth_repo
    app.state.billing = billing
    app.state.registry = registry
    app.state.storage = storage
    app.state.compute = compute
    app.state.runner = runner
    app.state.attempt_media_cleanup = attempt_media_cleanup

    app.include_router(auth_router)
    app.include_router(account_router)
    app.include_router(api_router)
    app.include_router(billing_router)

    @app.exception_handler(InsufficientCreditsError)
    async def insufficient_credits(_request: Request, exc: InsufficientCreditsError) -> JSONResponse:
        return JSONResponse(status_code=402, content={"code": exc.code})

    static_dir = Path(cfg.static_dir)
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

        @app.get("/", include_in_schema=False)
        def serve_workbench() -> FileResponse:
            return FileResponse(static_dir / "index.html")

    return app


app = create_app()
