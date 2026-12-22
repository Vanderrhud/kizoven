"""FastAPI application entry point serving REST API and static Web Workbench."""

import asyncio
import logging
import secrets
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.platform.billing.errors import InsufficientCreditsError
from app.platform.billing.routes import router as billing_router
from app.platform.config import Settings, get_settings
from app.platform.identity.account_routes import router as account_router
from app.platform.identity.routes import router as auth_router
from app.platform.storage.media_grants import MediaCORSMiddleware
from app.platform.work.registry import ToolRegistry
from app.tools.clipper.tool import ClipperTool
from app.tools.clipper.worker import (
    _MEDIA_REQUEST_BUDGET,
    _sweep_media_cleanup,
    create_job_runtime,
    reconcile_loop,
)


logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and wire the Auto-Clipper FastAPI application."""
    cfg = settings or get_settings()
    runner, auth_repo = create_job_runtime(cfg, embedded_worker=cfg.embedded_worker)
    repo = runner.repo
    tools = ToolRegistry(cfg)
    tools.register(ClipperTool(runner))
    if cfg.embedded_worker:
        runner.startup_recover()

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
        background: list[asyncio.Task[None]] = []
        try:
            if cfg.embedded_worker:
                runner.startup_recover()
                if repo.unresolved_erasure_guards():
                    logger.warning("Job erasure guards survived restart and await writer quiescence")
                await runner.drain_queue_once()
                background.append(asyncio.create_task(reconcile_loop(runner, cfg)))
                background.append(asyncio.create_task(_cleanup_loop()))
            yield
        finally:
            for task in background:
                task.cancel()
            for task in background:
                with suppress(asyncio.CancelledError):
                    await task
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
    app.add_middleware(MediaCORSMiddleware, origins=origins)
    app.state.settings = cfg
    app.state.media_grant_key = cfg.media_grant_secret.encode() or secrets.token_bytes(32)
    app.state.repo = repo
    app.state.auth_repo = auth_repo
    app.state.billing = runner.billing
    app.state.registry = runner.registry
    app.state.storage = runner.storage
    app.state.compute = runner.compute
    app.state.runner = runner
    app.state.tools = tools
    app.state.attempt_media_cleanup = attempt_media_cleanup

    app.include_router(auth_router)
    app.include_router(account_router)
    for router in tools.routers():
        app.include_router(router)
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
