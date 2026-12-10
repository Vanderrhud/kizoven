"""FastAPI application entry point serving REST API and static Web Workbench."""

import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import AsyncIterator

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
from app.storage.adapter import create_storage_adapter
from app.storage.db import JobRepository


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
    # Perform immediate startup crash recovery for any orphaned running jobs/blocks
    runner.startup_recover()

    async def _reconcile_loop() -> None:
        while True:
            await asyncio.sleep(60)
            try:
                runner.reconcile_stale_jobs()
            except Exception:
                pass

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        runner.startup_recover()
        await runner.drain_queue_once()
        reconciler_task = asyncio.create_task(_reconcile_loop())
        try:
            yield
        finally:
            reconciler_task.cancel()
            with suppress(asyncio.CancelledError):
                await reconciler_task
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
