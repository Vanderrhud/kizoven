"""Video Clipper hooks for the platform tool registry."""

from collections.abc import Sequence
from typing import Any

from fastapi import APIRouter

from app.platform.billing.store import Connection
from app.platform.config import Settings
from app.tools.clipper.pricing import render_cost
from app.tools.clipper.routes import router
from app.tools.clipper.runner import JobRunner


class ClipperTool:
    name = "clipper"

    def __init__(self, runner: JobRunner) -> None:
        self._runner = runner

    def routers(self) -> Sequence[APIRouter]:
        return (router,)

    def rates(self, settings: Settings) -> dict[str, Any]:
        return {
            "analysis_per_minute": settings.credit_analysis_per_minute,
            "render_per_clip": {
                "720p": render_cost("720p", settings),
                "1080p": render_cost("1080p", settings),
            },
        }

    def erase_user_data(self, conn: Connection, user_id: str) -> Sequence[str]:
        runner = self._runner
        return runner.repo.erase_owned_jobs(
            conn,
            user_id,
            is_live=runner.is_job_live,
            cleanup_location=runner.storage.cleanup_location(runner.jobs_dir),
            r2=runner.storage.backend_name == "r2",
        )
