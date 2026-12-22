"""FastAPI REST API routes for Auto-Clipper Hybrid Control-Plane Workbench."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Iterator, Literal

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from app.platform.storage.media_grants import (
    STREAM_PREFIX,
    MediaGrant,
    content_disposition,
    local_media_response,
    media_content_type,
    resolve_local_media,
    safe_download_filename,
    sign_media_grant,
    validate_media_path,
    verify_media_grant,
)
from app.platform.identity.dependencies import SessionContext, get_current_user, session_is_current
from app.platform.identity.store import AuthenticatedUser, UserInactiveError
from app.platform.billing.store import Connection

from app.tools.clipper.blocks.base import MissingPrerequisiteError
from app.tools.clipper.blocks.curator import compute_dynamic_clip_ranges
from app.tools.clipper.blocks.ingestor import (
    LiveIngestorAdapter,
    normalize_external_url,
    validate_safe_external_url,
)
from app.tools.clipper.contracts.errors import classify_probe_error
from app.tools.clipper.contracts.schemas import (
    BLOCK_ORDER,
    MAX_UPLOAD_PARTS,
    AcknowledgeUploadPartRequest,
    ClipOverrides,
    ClipOverridesPatch,
    ClipsPlanArtifact,
    CompleteUploadSessionRequest,
    CreateUploadSessionRequest,
    JobConfig,
    MetaArtifact,
    RawClipsArtifact,
    SourceType,
    TranscriptArtifact,
    UploadPartGrant,
    UploadSessionReceipt,
    apply_clip_trim_overrides,
    compute_clip_trim_bounds,
    map_global_interval_to_clip_spans,
    total_spans_duration,
)
from app.platform.storage.workspace import (
    InvalidArtifactPathError,
    InvalidJobIdError,
    JobWorkspace,
    UPLOAD_STAGING_PREFIX,
    extract_upload_filename,
    is_private_job_path,
    validate_artifact_rel_path,
    validate_job_id,
    validate_upload_filename,
)
from app.tools.clipper.runner import (
    JobNotFoundError,
    JobRunner,
    UnknownBlockError,
    UserActiveJobLimitError,
    WorkerBusyError,
)
from app.platform.storage.adapter import LocalStorageAdapter, R2StorageAdapter, build_object_key
from app.tools.clipper.db import (
    JOB_EVENTS_CHANNEL,
    ClipRecordNotFoundError,
    InvalidPaginationCursorError,
    JobActiveError,
    JobRecordNotFoundError,
    JobRepository,
    JobStateConflictError,
    RevisionConflictError,
)

router = APIRouter(prefix="/api", tags=["autoclipper"])
logger = logging.getLogger(__name__)

TERMINAL_JOB_STATUSES: frozenset[str] = frozenset({"completed", "failed", "cancelled"})
PlaybackVariant = Literal["rendered", "clean", "poster"]
DownloadVariant = Literal["rendered", "clean"]


class CreateJobRequest(BaseModel):
    """Payload for POST /api/jobs."""

    source_type: SourceType
    source_uri: str = Field(min_length=1)
    title: str | None = None
    user_id: str | None = None
    duration_sec: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    upload_fingerprint: str | None = None
    min_clip_sec: float = Field(default=30.0, ge=5.0, le=300.0)
    max_clip_sec: float = Field(default=75.0, ge=10.0, le=600.0)
    job_config: dict[str, Any] | JobConfig | None = None

    @field_validator("source_uri")
    @classmethod
    def strip_source_uri(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("source_uri must not be empty")
        return cleaned

    @field_validator("title", "user_id", "upload_fingerprint")
    @classmethod
    def normalize_optional_str(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def validate_duration_range(self) -> "CreateJobRequest":
        if self.max_clip_sec <= self.min_clip_sec:
            raise ValueError("max_clip_sec must be strictly greater than min_clip_sec")
        if isinstance(self.job_config, dict):
            merged = dict(self.job_config)
            merged.setdefault("min_clip_sec", self.min_clip_sec)
            merged.setdefault("max_clip_sec", self.max_clip_sec)
            cfg = JobConfig.model_validate(merged)
            self.min_clip_sec = cfg.min_clip_sec
            self.max_clip_sec = cfg.max_clip_sec
            self.job_config = cfg
        elif isinstance(self.job_config, JobConfig):
            if "min_clip_sec" in self.model_fields_set and "min_clip_sec" not in self.job_config.model_fields_set:
                self.job_config.min_clip_sec = self.min_clip_sec
            if "max_clip_sec" in self.model_fields_set and "max_clip_sec" not in self.job_config.model_fields_set:
                self.job_config.max_clip_sec = self.max_clip_sec
            self.min_clip_sec = self.job_config.min_clip_sec
            self.max_clip_sec = self.job_config.max_clip_sec
        else:
            self.job_config = JobConfig(
                min_clip_sec=self.min_clip_sec,
                max_clip_sec=self.max_clip_sec,
            )
        return self


class SelectClipsRequest(BaseModel):
    """Payload for POST /api/jobs/{job_id}/select-clips (Review Mode resumption)."""

    selected_clip_ids: list[str] = Field(min_length=1)
    async_mode: bool = False


class PresignedUploadRequest(BaseModel):
    """Payload for POST /api/jobs/{job_id}/upload-url."""

    filename: str = "input.mp4"
    expires_sec: int = Field(default=3600, ge=60, le=86400)


class ProbeRequest(BaseModel):
    """Payload for POST /api/probe."""

    source_url: str | None = None
    source_uri: str | None = None
    duration_sec: float | None = Field(default=None, ge=0.0)
    title: str | None = None
    min_clip_sec: float = Field(default=30.0, ge=5.0, le=300.0)
    max_clip_sec: float = Field(default=75.0, ge=10.0, le=600.0)

    @model_validator(mode="after")
    def validate_probe_input(self) -> "ProbeRequest":
        if self.max_clip_sec <= self.min_clip_sec:
            raise ValueError("max_clip_sec must be strictly greater than min_clip_sec")
        if self.duration_sec is None and not (self.source_url or self.source_uri):
            raise ValueError("Either source_url or duration_sec must be provided")
        return self


def _get_runner(request: Request) -> JobRunner:
    return request.app.state.runner


def _require_owned_job(
    repo: JobRepository, job_id: str, current_user: AuthenticatedUser
) -> dict[str, Any]:
    """Fetch a job only if it is strictly owned by `current_user`, else raise 404."""
    job = repo.get_job_for_user(job_id, current_user.user_id)
    if job is None or job.get("user_id") != current_user.user_id:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    return job


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    """Return system status, backend modes, queue metrics, free VPS disk space, and busy state."""
    runner = _get_runner(request)
    usage = shutil.disk_usage(".")
    q_metrics = runner.repo.count_queue_metrics()
    return {
        "status": "ok",
        "db_backend": runner.repo.backend_name,
        "storage_backend": runner.storage.backend_name,
        "compute_backend": runner.compute.backend_name,
        "active_sandboxes": runner.compute.active_sandboxes,
        "max_sandboxes": runner.compute.max_sandboxes,
        "active_jobs": q_metrics["active_jobs"],
        "queued_jobs": q_metrics["queued_jobs"],
        "disk_free_mb": round(usage.free / (1024 * 1024), 1),
        "busy": runner.is_busy,
        "blocks_registered": len(BLOCK_ORDER),
    }


@router.get("/blocks")
def list_blocks(request: Request) -> dict[str, Any]:
    """Return all 6 ordered Lego blocks and their registered adapters."""
    runner = _get_runner(request)
    return {"blocks": runner.registry.list_blocks()}


@router.post("/probe")
async def probe_source(
    payload: ProbeRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Probe source video duration/metadata (with DNS Anti-SSRF) and return proportional clip range options."""
    del current_user
    runner = _get_runner(request)
    settings = getattr(request.app.state, "settings", None)
    min_dur = float(getattr(settings, "min_source_duration_sec", 10.0))
    max_dur = float(getattr(settings, "max_source_duration_sec", 10800.0))

    if payload.duration_sec is not None:
        dur = float(payload.duration_sec)
        if dur < min_dur or dur > max_dur:
            raise HTTPException(
                status_code=400,
                detail=f"Source duration ({dur:.1f}s) is outside allowed {min_dur:.0f}s..{max_dur:.0f}s bounds",
            )
        options = compute_dynamic_clip_ranges(
            dur, payload.min_clip_sec, payload.max_clip_sec
        )
        return {
            "title": payload.title,
            "duration_sec": dur,
            "thumbnail_url": None,
            "channel": None,
            "clip_range_options": options,
        }

    raw_url = (payload.source_url or payload.source_uri or "").strip()
    try:
        validate_safe_external_url(raw_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    active_ingestor = runner.registry.get_active("ingestor")
    probe_ingestor: Any = active_ingestor
    if not callable(getattr(active_ingestor, "probe_external_url", None)):
        probe_ingestor = LiveIngestorAdapter(
            cookies_path=getattr(settings, "ytdlp_cookies_path", None),
            proxy=str(getattr(settings, "ytdlp_proxy", "")),
            timeout_sec=int(getattr(settings, "ingestor_timeout_sec", 180)),
            probe_timeout_sec=int(getattr(settings, "probe_timeout_sec", 25)),
            min_duration_sec=min_dur,
            max_duration_sec=max_dur,
        )

    probe_timeout = int(getattr(settings, "probe_timeout_sec", 25))
    try:
        info = await runner.compute.probe_external_url(
            raw_url,
            ingestor=probe_ingestor,
            timeout_sec=probe_timeout,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired) as exc:
        error_code, user_message = classify_probe_error(str(exc))
        raise HTTPException(
            status_code=422,
            detail={
                "error_code": error_code,
                "user_message": user_message,
            },
        ) from exc

    dur = max(0.0, float(info.get("duration") or 0.0))
    options = compute_dynamic_clip_ranges(
        dur, payload.min_clip_sec, payload.max_clip_sec
    )
    return {
        "title": payload.title or info.get("title"),
        "duration_sec": dur,
        "thumbnail_url": info.get("thumbnail"),
        "channel": info.get("channel") or info.get("uploader"),
        "clip_range_options": options,
    }


@router.post("/jobs", status_code=status.HTTP_201_CREATED)
def create_job(
    payload: CreateJobRequest,
    request: Request,
    context: SessionContext,
) -> Any:
    """Create a job under the active owner lock, with lazy workspace creation."""
    runner = _get_runner(request)
    session, current_user = context
    owner_id = current_user.user_id
    is_url_source = payload.source_type in ("youtube_url", "external_url")
    if payload.source_type == "uploaded_media":
        try:
            safe_name = extract_upload_filename(payload.source_uri)
        except InvalidArtifactPathError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        normalized_uri = f"uploads/{safe_name}"
    else:
        normalized_uri = normalize_external_url(payload.source_uri)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    job_id = f"job_{stamp}_{uuid.uuid4().hex}"
    settings = request.app.state.settings
    auth = request.app.state.auth_repo
    try:
        with runner.repo._connect() as conn:
            auth._lock_active_user(conn, owner_id, session["session_id"])
            existing = None
            if is_url_source or payload.upload_fingerprint:
                existing = runner.repo.find_active_job_by_source(
                    normalized_uri,
                    user_id=owner_id,
                    created_window_sec=600,
                    normalizer=normalize_external_url if is_url_source else None,
                    conn=conn,
                    upload_fingerprint=payload.upload_fingerprint,
                )
            job = existing or runner.repo.create_job(
                job_id=job_id,
                source_type=payload.source_type,
                source_uri=normalized_uri,
                title=payload.title,
                user_id=owner_id,
                block_defaults=runner.registry.list_blocks(),
                min_clip_sec=payload.min_clip_sec,
                max_clip_sec=payload.max_clip_sec,
                job_config=payload.job_config,
                source_duration_sec=payload.duration_sec,
                upload_fingerprint=payload.upload_fingerprint,
                retention_hours=settings.output_retention_hours,
                conn=conn,
            )
    except UserInactiveError as exc:
        raise HTTPException(status_code=401, detail="Authentication required.") from exc
    enriched = runner.enrich_job(job)
    if existing is not None:
        enriched["deduplicated"] = True
        return JSONResponse(status_code=status.HTTP_200_OK, content=enriched)
    return enriched


@router.get("/jobs")
def list_jobs(
    request: Request,
    user_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """List a page of jobs owned by the authenticated user, newest first."""
    del user_id
    runner = _get_runner(request)
    try:
        page = runner.repo.list_jobs_page(user_id=current_user.user_id, limit=limit, cursor=cursor)
    except InvalidPaginationCursorError as exc:
        raise HTTPException(status_code=400, detail=str(exc) or "Invalid pagination cursor.") from exc
    return {
        "jobs": [runner.enrich_job(job) for job in page["jobs"]],
        "limit": page["limit"],
        "has_more": page["has_more"],
        "next_cursor": page["next_cursor"],
    }


@router.get("/clips")
def list_clips(
    request: Request,
    user_id: str | None = Query(default=None),
    job_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """List a page of clips owned by the authenticated user."""
    del user_id
    runner = _get_runner(request)
    try:
        page = runner.repo.list_job_clips_page(
            job_id=job_id, user_id=current_user.user_id, limit=limit, cursor=cursor
        )
    except InvalidPaginationCursorError as exc:
        raise HTTPException(status_code=400, detail=str(exc) or "Invalid pagination cursor.") from exc
    return {
        "clips": page["clips"],
        "limit": page["limit"],
        "has_more": page["has_more"],
        "next_cursor": page["next_cursor"],
    }


@router.get("/jobs/{job_id}")
def get_job(
    job_id: str,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Fetch a single job with its 6 block states, telemetry, clips, and cached artifacts."""
    runner = _get_runner(request)
    job = _require_owned_job(runner.repo, job_id, current_user)
    return runner.enrich_job(job)


@router.post("/jobs/{job_id}/enqueue", status_code=status.HTTP_202_ACCEPTED)
async def enqueue_job(
    job_id: str,
    request: Request,
    action: str = Query(default="run_all"),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Enqueue a job for non-blocking background execution (`202 Accepted`)."""
    runner = _get_runner(request)
    _require_owned_job(runner.repo, job_id, current_user)
    try:
        snapshot = runner.enqueue(job_id, action=action, user_id=current_user.user_id)
        await runner.drain_queue_once()
        refreshed = runner.repo.get_job_for_user(job_id, current_user.user_id)
        return runner.enrich_job(refreshed) if refreshed else snapshot
    except (UserActiveJobLimitError, JobStateConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (JobNotFoundError, UnknownBlockError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/cancel")
def cancel_job(
    job_id: str,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Cancel a queued, running, or awaiting_selection job."""
    runner = _get_runner(request)
    _require_owned_job(runner.repo, job_id, current_user)
    try:
        return runner.cancel(job_id, user_id=current_user.user_id)
    except JobNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/select-clips")
async def select_clips(
    job_id: str,
    payload: SelectClipsRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> Any:
    """Save `selected_clip_ids` in Review Mode and resume Blocks 4 -> 6."""
    runner = _get_runner(request)
    _require_owned_job(runner.repo, job_id, current_user)
    try:
        if payload.async_mode:
            snapshot = runner.select_clips_and_prepare(
                job_id, payload.selected_clip_ids, enqueue=True, user_id=current_user.user_id
            )
            await runner.drain_queue_once()
            return JSONResponse(
                status_code=status.HTTP_202_ACCEPTED, content=snapshot
            )
        return await runner.render_selected_clips(
            job_id, payload.selected_clip_ids, user_id=current_user.user_id
        )
    except (WorkerBusyError, UserActiveJobLimitError, JobStateConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except JobNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _validate_upload_job(job: dict[str, Any]) -> None:
    if job["status"] != "created":
        raise HTTPException(status_code=409, detail="Upload is locked once job processing has started")
    if job["source_type"] != "uploaded_media":
        raise HTTPException(status_code=400, detail="Uploads are only available for uploaded_media jobs")


def _guard_legacy_upload(repo: JobRepository, job_id: str, conn: Connection | None = None) -> None:
    if repo.has_unsealed_upload_session(job_id, conn) or repo.has_sealed_upload_session(job_id, conn):
        raise HTTPException(status_code=409, detail="Job already has an active or sealed upload session")


@contextmanager
def _locked_upload_job(
    runner: JobRunner, request: Request, job_id: str, user_id: str
) -> Iterator[tuple[Connection, dict[str, Any]]]:
    try:
        with runner.repo.locked_job(job_id, user_id=user_id) as (conn, job):
            if not session_is_current(request, conn, user_id):
                raise HTTPException(status_code=401, detail="Authentication required.")
            if job["source_type"] != "uploaded_media":
                raise HTTPException(status_code=400, detail="Uploads are only available for uploaded_media jobs")
            yield conn, job
    except JobRecordNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}") from exc
    except JobStateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (BotoCoreError, ClientError) as exc:
        logger.warning("Upload storage request failed for job %s", job_id)
        raise HTTPException(status_code=502, detail="Upload storage request failed") from exc


def _get_upload(
    repo: JobRepository, conn: Connection, job: dict[str, Any], upload_id: str, *,
    allow_sealed: bool = False,
) -> dict[str, Any]:
    upload = repo.get_upload_session(job["job_id"], upload_id, user_id=job["user_id"], conn=conn)
    if upload is None:
        raise HTTPException(status_code=404, detail=f"Upload session not found: {upload_id}")
    if not (allow_sealed and upload["status"] == "sealed"):
        _validate_upload_job(job)
    return upload


def _require_uploading(upload: dict[str, Any]) -> None:
    if upload["status"] != "uploading":
        raise JobStateConflictError("Upload session is not uploading")


def _expected_upload_part_size(upload: dict[str, Any], part_number: int) -> int:
    if not 1 <= part_number <= upload["total_parts"]:
        raise ValueError("Upload part number is out of range")
    chunk_size = upload["chunk_size_bytes"]
    return min(chunk_size, upload["expected_size_bytes"] - (part_number - 1) * chunk_size)


def _session_storage(runner: JobRunner, upload: dict[str, Any]) -> LocalStorageAdapter | R2StorageAdapter:
    storage = runner.storage
    if not isinstance(storage, (LocalStorageAdapter, R2StorageAdapter)) or storage.backend_name != upload["backend"]:
        raise JobStateConflictError("Upload session storage backend is unavailable")
    return storage


@router.post("/jobs/{job_id}/uploads", status_code=201, response_model=UploadSessionReceipt)
def create_upload_session(
    job_id: str, payload: CreateUploadSessionRequest, request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    runner = _get_runner(request)
    storage = runner.storage
    upload_id = uuid.uuid4().hex
    r2_upload_id = None
    try:
        with _locked_upload_job(runner, request, job_id, current_user.user_id) as (conn, job):
            _validate_upload_job(job)
            _guard_legacy_upload(runner.repo, job_id, conn)
            if job.get("lease_token") is not None:
                raise JobStateConflictError("Upload is locked once job processing has started")

            filename = validate_upload_filename(payload.filename)
            target_rel = f"uploads/{filename}"
            if is_private_job_path(target_rel):
                raise ValueError("Upload filename is reserved")
            total_parts = (payload.total_size_bytes - 1) // payload.chunk_size_bytes + 1
            if total_parts > MAX_UPLOAD_PARTS:
                raise ValueError(f"Upload exceeds the {MAX_UPLOAD_PARTS:,}-part limit")
            staging_key = f"{UPLOAD_STAGING_PREFIX}/{upload_id}"
            target_source_uri = target_rel
            if isinstance(storage, R2StorageAdapter):
                if total_parts > 1 and payload.chunk_size_bytes < request.app.state.settings.r2_min_part_size_bytes:
                    raise ValueError("Upload chunk size is below the R2 minimum part size")
                staging_key = f"{staging_key}/{filename}"
                target_source_uri = build_object_key(job_id, target_rel)
                r2_upload_id = storage.create_multipart_upload(job_id, staging_key)
            else:
                ws = JobWorkspace(runner.jobs_dir, job_id)
                ws.upload_staging_dir(upload_id)
                if ws.resolve_upload_path(filename) != ws.uploads_dir / filename:
                    raise ValueError("Upload target must be a canonical file in uploads")

            return runner.repo.create_upload_session(
                job_id=job_id, upload_id=upload_id, user_id=current_user.user_id,
                filename=filename, backend=storage.backend_name, staging_key=staging_key,
                target_source_uri=target_source_uri, r2_multipart_upload_id=r2_upload_id,
                expected_size_bytes=payload.total_size_bytes, expected_sha256=payload.expected_sha256,
                chunk_size_bytes=payload.chunk_size_bytes, total_parts=total_parts, conn=conn,
            )
    except Exception:
        if isinstance(storage, R2StorageAdapter) and r2_upload_id is not None:
            # A commit error may occur after the server commits. Preserve any recorded upload.
            try:
                if runner.repo.get_upload_session(job_id, upload_id) is None:
                    storage.abort_multipart_upload(job_id, staging_key, r2_upload_id)
            except Exception:
                logger.warning("Could not clean up multipart initialization for job %s", job_id)
        raise


@router.get("/jobs/{job_id}/uploads/{upload_id}", response_model=UploadSessionReceipt)
def get_upload_session(
    job_id: str, upload_id: str, request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    runner = _get_runner(request)
    with _locked_upload_job(runner, request, job_id, current_user.user_id) as (conn, job):
        return _get_upload(runner.repo, conn, job, upload_id, allow_sealed=True)


@router.post("/jobs/{job_id}/uploads/{upload_id}/parts/{part_number}/url", response_model=UploadPartGrant)
def create_upload_part_url(
    job_id: str, upload_id: str, part_number: int, request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    runner = _get_runner(request)
    with _locked_upload_job(runner, request, job_id, current_user.user_id) as (conn, job):
        upload = _get_upload(runner.repo, conn, job, upload_id)
        _require_uploading(upload)
        size = _expected_upload_part_size(upload, part_number)
        storage = _session_storage(runner, upload)
        expires_sec = 3600
        url = f"/api/jobs/{job_id}/uploads/{upload_id}/parts/{part_number}"
        if isinstance(storage, R2StorageAdapter):
            url = storage.get_presigned_upload_part_url(
                job_id, upload["staging_key"], upload["r2_multipart_upload_id"], part_number, expires_sec
            )
            runner.repo.record_put_grant(conn, job_id, expires_sec)
        return {
            "backend": upload["backend"], "part_number": part_number, "size_bytes": size,
            "upload_url": url, "expires_sec": expires_sec,
        }


@router.put("/jobs/{job_id}/uploads/{upload_id}/parts/{part_number}", response_model=UploadSessionReceipt)
async def put_local_upload_part(
    job_id: str, upload_id: str, part_number: int, request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    runner = _get_runner(request)

    def validate_part(conn: Connection, job: dict[str, Any]) -> tuple[LocalStorageAdapter, int]:
        upload = _get_upload(runner.repo, conn, job, upload_id)
        _require_uploading(upload)
        storage = _session_storage(runner, upload)
        if not isinstance(storage, LocalStorageAdapter):
            raise ValueError("Direct part upload is only available for local upload sessions")
        return storage, _expected_upload_part_size(upload, part_number)

    def expected_size() -> int:
        with _locked_upload_job(runner, request, job_id, current_user.user_id) as (conn, job):
            _, size = validate_part(conn, job)
            return size

    expected = await run_in_threadpool(expected_size)
    received = 0
    with tempfile.TemporaryFile() as body:
        async for data in request.stream():
            received += len(data)
            if received > expected:
                raise HTTPException(status_code=400, detail="Upload part size does not match expected size")
            if data:
                await run_in_threadpool(body.write, data)
        if received != expected:
            raise HTTPException(status_code=400, detail="Upload part size does not match expected size")

        def save_part() -> dict[str, Any]:
            with _locked_upload_job(runner, request, job_id, current_user.user_id) as (conn, job):
                storage, size = validate_part(conn, job)
                body.seek(0)
                count, digest = storage.write_upload_part(job_id, upload_id, part_number, body, size)
                return runner.repo.record_upload_part(
                    conn, job_id, upload_id, part_number=part_number, size_bytes=count, etag=digest, sha256=digest,
                )

        return await run_in_threadpool(save_part)


@router.post("/jobs/{job_id}/uploads/{upload_id}/parts/{part_number}/ack", response_model=UploadSessionReceipt)
def acknowledge_upload_part(
    job_id: str, upload_id: str, part_number: int, payload: AcknowledgeUploadPartRequest,
    request: Request, current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    runner = _get_runner(request)
    with _locked_upload_job(runner, request, job_id, current_user.user_id) as (conn, job):
        upload = _get_upload(runner.repo, conn, job, upload_id)
        _require_uploading(upload)
        if not isinstance(_session_storage(runner, upload), R2StorageAdapter):
            raise ValueError("Part acknowledgements are only available for R2 upload sessions")
        if payload.size_bytes != _expected_upload_part_size(upload, part_number):
            raise ValueError("Upload part size does not match expected size")
        return runner.repo.record_upload_part(
            conn, job_id, upload_id, part_number=part_number, size_bytes=payload.size_bytes, etag=payload.etag
        )


def _complete_r2_upload(
    repo: JobRepository, conn: Connection, storage: R2StorageAdapter, upload: dict[str, Any],
    payload: CompleteUploadSessionRequest, checksum: str | None,
) -> int:
    job_id = upload["job_id"]
    provided: dict[str, dict[str, Any]] = {}
    for part in payload.parts or []:
        number = str(part.part_number)
        expected = _expected_upload_part_size(upload, part.part_number)
        if number in provided:
            raise ValueError("Upload part numbers must be unique")
        if part.size_bytes is not None and part.size_bytes != expected:
            raise ValueError("Upload part size does not match expected size")
        provided[number] = {"etag": part.etag, "size_bytes": expected, "sha256": None}
    all_parts = {**upload["uploaded_parts"], **provided}
    if len(all_parts) != upload["total_parts"]:
        raise ValueError("Upload is missing parts")
    parts = [
        {"PartNumber": number, "ETag": all_parts[str(number)]["etag"]}
        for number in range(1, upload["total_parts"] + 1)
    ]
    if provided:
        repo.record_upload_parts(conn, job_id, upload["upload_id"], provided)
    storage.complete_multipart_upload(job_id, upload["staging_key"], upload["r2_multipart_upload_id"], parts)
    return storage.verify_and_promote_upload(
        job_id, upload["staging_key"], f"uploads/{upload['filename']}", upload["expected_size_bytes"],
        expected_sha256=checksum, cleanup_staging=False,
    )


@router.post("/jobs/{job_id}/uploads/{upload_id}/complete", response_model=UploadSessionReceipt)
def complete_upload_session(
    job_id: str, upload_id: str, request: Request, payload: CompleteUploadSessionRequest | None = None,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    runner = _get_runner(request)
    with _locked_upload_job(runner, request, job_id, current_user.user_id) as (conn, job):
        upload = _get_upload(runner.repo, conn, job, upload_id, allow_sealed=True)
        if upload["status"] == "sealed":
            receipt = upload
        else:
            _require_uploading(upload)
            storage = _session_storage(runner, upload)
            payload = payload or CompleteUploadSessionRequest()
            expected = upload["expected_sha256"]
            if expected and payload.sha256 and expected != payload.sha256:
                raise ValueError("Upload SHA-256 does not match expected checksum")
            checksum = expected or payload.sha256
            if isinstance(storage, LocalStorageAdapter):
                if upload["missing_parts"]:
                    raise ValueError("Upload is missing parts")
                size, checksum = storage.assemble_and_promote_upload(
                    job_id, upload_id, upload["filename"], upload["total_parts"],
                    upload["expected_size_bytes"], checksum, cleanup_staging=False,
                )
            else:
                legacy_targets = job["r2_legacy_put_targets"] or []
                # R2 can finish a legacy PUT that started before the presigned URL expired.
                if None in legacy_targets or upload["target_source_uri"] in legacy_targets:
                    raise JobStateConflictError("A legacy R2 upload URL was issued for this job's target")
                size = _complete_r2_upload(runner.repo, conn, storage, upload, payload, checksum)
            receipt = runner.repo.seal_upload_session(
                conn, job_id, upload_id, verified_size_bytes=size, verified_sha256=checksum
            )

    # Keep staging available until the receipt commits so promotion can be retried after a rollback.
    try:
        storage = _session_storage(runner, upload)
        location = upload_id if isinstance(storage, LocalStorageAdapter) else upload["staging_key"]
        storage.cleanup_upload_staging(job_id, location)
    except (OSError, ValueError, JobStateConflictError, BotoCoreError, ClientError):
        logger.warning("Could not clean up sealed upload staging for job %s", job_id)
    return receipt


@router.delete("/jobs/{job_id}/uploads/{upload_id}", response_model=UploadSessionReceipt)
def abort_upload_session(
    job_id: str, upload_id: str, request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    runner = _get_runner(request)
    with _locked_upload_job(runner, request, job_id, current_user.user_id) as (conn, job):
        upload = _get_upload(runner.repo, conn, job, upload_id)
        if upload["status"] == "aborted":
            return upload
        _require_uploading(upload)
        storage = _session_storage(runner, upload)
        if isinstance(storage, LocalStorageAdapter):
            storage.cleanup_upload_staging(job_id, upload_id)
        else:
            storage.abort_multipart_upload(job_id, upload["staging_key"], upload["r2_multipart_upload_id"])
            storage.cleanup_upload_staging(job_id, upload["staging_key"])
        return runner.repo.abort_upload_session(conn, job_id, upload_id)


@router.post("/jobs/{job_id}/upload-url")
def create_upload_url(
    job_id: str,
    payload: PresignedUploadRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Generate and track an upload grant under the owned parent lock."""
    runner = _get_runner(request)
    try:
        with runner.repo.locked_job(job_id, user_id=current_user.user_id) as (conn, job):
            if not session_is_current(request, conn, current_user.user_id):
                raise HTTPException(status_code=401, detail="Authentication required.")
            _validate_upload_job(job)
            _guard_legacy_upload(runner.repo, job_id, conn)
            safe_name = validate_upload_filename(payload.filename)
            grant = runner.storage.get_presigned_upload_url(
                job_id, filename=safe_name, expires_sec=payload.expires_sec
            )
            if runner.storage.backend_name == "r2":
                runner.repo.record_put_grant(conn, job_id, payload.expires_sec, legacy_target=grant["object_key"])
            return grant
    except JobRecordNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (InvalidArtifactPathError, InvalidJobIdError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/jobs/{job_id}/upload-local")
async def upload_local_file(
    job_id: str,
    request: Request,
    filename: str = Query(default="input.mp4"),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Accept binary upload, registering the writer after body receipt."""
    runner = _get_runner(request)
    _validate_upload_job(_require_owned_job(runner.repo, job_id, current_user))
    _guard_legacy_upload(runner.repo, job_id)
    if runner.storage.backend_name != "local":
        raise HTTPException(
            status_code=400,
            detail="Direct local upload is disabled when STORAGE_BACKEND=r2; use presigned R2 upload_url",
        )
    try:
        safe_name = validate_upload_filename(filename)
        body = await request.body()

        def validate_writer(conn: Connection, job: dict[str, Any]) -> None:
            if not session_is_current(request, conn, current_user.user_id):
                raise HTTPException(status_code=401, detail="Authentication required.")
            _validate_upload_job(job)
            _guard_legacy_upload(runner.repo, job_id, conn)

        def write_upload() -> None:
            with runner.job_activity(job_id, user_id=current_user.user_id, validate=validate_writer):
                with runner.repo.legacy_local_upload(job_id, user_id=current_user.user_id) as (conn, job):
                    validate_writer(conn, job)
                    ws = JobWorkspace(runner.jobs_dir, job_id)
                    ws.resolve_upload_path(safe_name)
                    ws.ensure_dirs()
                    ws.resolve_upload_path(safe_name).write_bytes(body)

        await run_in_threadpool(write_upload)
    except (JobNotFoundError, JobRecordNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (InvalidArtifactPathError, InvalidJobIdError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"uploaded": True, "filename": safe_name, "source_uri": f"uploads/{safe_name}"}


def _has_rendering_clips(snapshot: dict[str, Any]) -> bool:
    return any(
        (clip or {}).get("render_status") == "rendering"
        for clip in (snapshot.get("clips") or [])
    )


@router.get("/jobs/{job_id}/events")
async def job_events(
    job_id: str,
    request: Request,
    once: bool = Query(default=False),
    current_user: AuthenticatedUser = Depends(get_current_user),
    after_event_id: str | None = None,
) -> StreamingResponse:
    """Stream real-time Server-Sent Events (`text/event-stream`) for `job_id`."""
    runner = _get_runner(request)
    repo = runner.repo
    _require_owned_job(repo, job_id, current_user)
    raw_cursor = after_event_id if after_event_id is not None else request.headers.get("Last-Event-ID", "")
    try:
        requested_cursor = min(int(raw_cursor), 2**63 - 1) if raw_cursor.isascii() and raw_cursor.isdecimal() else 0
    except ValueError:
        requested_cursor = 0

    def authorized() -> bool:
        try:
            with repo.locked_job(job_id, user_id=current_user.user_id) as (conn, _job):
                return session_is_current(request, conn, current_user.user_id)
        except JobRecordNotFoundError:
            return False

    def current_snapshot() -> tuple[int, dict[str, Any] | None]:
        latest = repo.get_latest_job_event_id(job_id)
        job = repo.get_job_for_user(job_id, current_user.user_id)
        return latest, runner.enrich_job(job) if job is not None else None

    def frame(event_id: int, event_type: str, payload: dict[str, Any]) -> str:
        event_id_line = f"id: {event_id}\n" if event_id else ""
        return f"{event_id_line}event: {event_type}\ndata: {json.dumps(payload)}\n\n"

    async def event_generator() -> AsyncIterator[str]:
        cursor = requested_cursor
        poll_interval = request.app.state.settings.sse_poll_interval_sec
        loop = asyncio.get_running_loop()
        heartbeat_at = loop.time() + 15.0
        with repo.notifications.watch(JOB_EVENTS_CHANNEL, job_id) as wake:
            if not cursor:
                cursor, initial = await run_in_threadpool(current_snapshot)
                if initial is None or not await run_in_threadpool(authorized):
                    return
                yield frame(cursor, "job_update", initial)
                if once or (
                    initial.get("status") in TERMINAL_JOB_STATUSES and not _has_rendering_clips(initial)
                ):
                    return

            while True:
                if await request.is_disconnected():
                    return
                # Clear before reading so a concurrent commit either appears in
                # this query or leaves a wake-up pending for the next one.
                wake.clear()
                events = await run_in_threadpool(repo.list_job_events, job_id, cursor)
                if events:
                    for event in events:
                        if not await run_in_threadpool(authorized):
                            return
                        cursor = event["event_id"]
                        yield frame(cursor, event["event_type"], event["payload"])
                    latest = events[-1]["payload"]
                    if once or (
                        (latest.get("status") in TERMINAL_JOB_STATUSES or latest.get("status") == "awaiting_selection")
                        and not _has_rendering_clips(latest)
                    ):
                        return
                    heartbeat_at = loop.time() + 15.0
                    continue

                if once:
                    latest_id, snapshot = await run_in_threadpool(current_snapshot)
                    if snapshot is not None and await run_in_threadpool(authorized):
                        yield frame(latest_id, "job_update", snapshot)
                    return

                if not await run_in_threadpool(authorized):
                    return
                now = loop.time()
                if now >= heartbeat_at:
                    yield ": heartbeat\n\n"
                    heartbeat_at = loop.time() + 15.0
                try:
                    await asyncio.wait_for(wake.wait(), timeout=min(poll_interval, heartbeat_at - now))
                except TimeoutError:
                    pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/jobs/{job_id}/run/{block_name}")
async def run_block(
    job_id: str,
    block_name: str,
    request: Request,
    async_mode: bool = Query(default=False),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> Any:
    """Execute one Lego block for a job (synchronously or queued with `?async_mode=true`)."""
    runner = _get_runner(request)
    _require_owned_job(runner.repo, job_id, current_user)
    if block_name not in BLOCK_ORDER:
        raise HTTPException(status_code=404, detail=f"Unknown block: {block_name}")
    try:
        if async_mode:
            snapshot = runner.enqueue(job_id, action=f"run_block:{block_name}", user_id=current_user.user_id)
            await runner.drain_queue_once()
            return JSONResponse(
                status_code=status.HTTP_202_ACCEPTED, content=snapshot
            )
        return await runner.run_block(job_id, block_name, user_id=current_user.user_id)
    except (WorkerBusyError, UserActiveJobLimitError, JobStateConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (JobNotFoundError, UnknownBlockError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MissingPrerequisiteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/run-all")
async def run_all(
    job_id: str,
    request: Request,
    async_mode: bool = Query(default=False),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> Any:
    """Execute all 6 Lego blocks sequentially for a job (or enqueue with `?async_mode=true`)."""
    runner = _get_runner(request)
    _require_owned_job(runner.repo, job_id, current_user)
    try:
        if async_mode:
            snapshot = runner.enqueue(job_id, action="run_all", user_id=current_user.user_id)
            await runner.drain_queue_once()
            return JSONResponse(
                status_code=status.HTTP_202_ACCEPTED, content=snapshot
            )
        return await runner.run_all(job_id, user_id=current_user.user_id)
    except (WorkerBusyError, UserActiveJobLimitError, JobStateConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except JobNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MissingPrerequisiteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs/{job_id}/artifacts/{artifact_name:path}")
def get_artifact(
    job_id: str,
    artifact_name: str,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> Any:
    """Serve `.json` from RAM and `.mp4`/`.ass` via HTTP `307` presigned R2 redirect (or FileResponse in `local` mode)."""
    runner = _get_runner(request)
    try:
        validate_job_id(job_id)
        clean_rel = validate_artifact_rel_path(artifact_name)
    except (InvalidJobIdError, InvalidArtifactPathError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if is_private_job_path(clean_rel):
        raise HTTPException(status_code=404, detail="Artifact not found")

    try:
        with runner.repo.locked_job(job_id, user_id=current_user.user_id) as (conn, _job):
            if not session_is_current(request, conn, current_user.user_id):
                raise HTTPException(status_code=401, detail="Authentication required.")
            if runner.storage.backend_name == "r2":
                if not runner.storage.exists(job_id, clean_rel):
                    raise HTTPException(
                        status_code=404, detail=f"Artifact not found: {artifact_name}"
                    )
                if clean_rel.lower().endswith(".json"):
                    data = runner.storage.read_json(job_id, clean_rel)
                    return JSONResponse(content=data)
                presigned_url = runner.storage.get_presigned_download_url(job_id, clean_rel)
                if not presigned_url:
                    raise HTTPException(
                        status_code=404, detail=f"Artifact not found: {artifact_name}"
                    )
                return RedirectResponse(url=presigned_url, status_code=307)

            ws = JobWorkspace(runner.jobs_dir, job_id)
            target = ws.resolve_artifact_path(clean_rel)
            if (
                is_private_job_path(target.relative_to(ws.job_dir).as_posix())
                or target.name.startswith(".tmp_")
                or not target.is_file()
            ):
                raise HTTPException(
                    status_code=404, detail=f"Artifact not found: {artifact_name}"
                )

            if target.suffix.lower() == ".json":
                data = json.loads(target.read_text(encoding="utf-8"))
                return JSONResponse(content=data)
            return FileResponse(path=target)
    except JobRecordNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _clip_media_path(
    job_id: str, clip_id: str, clip: dict[str, Any], variant: PlaybackVariant
) -> str:
    if variant == "clean":
        return validate_media_path(f"clips_raw/{clip_id}.mp4")

    key = clip.get("poster_key") if variant == "poster" else clip.get("video_key")
    if not key:
        if variant == "poster":
            raise InvalidArtifactPathError("Missing poster")
        return validate_media_path(f"output/{clip_id}.mp4")

    rel = validate_media_path(key)
    for namespace in ("outputs", "temp"):
        if rel.startswith(f"{namespace}/jobs/"):
            _, matched, rel = rel.partition(f"{namespace}/jobs/{job_id}/")
            if not matched:
                raise InvalidArtifactPathError("Invalid media object key for job")
            break
    rel = validate_media_path(rel)
    if is_private_job_path(rel):
        raise InvalidArtifactPathError("Invalid media path")
    return rel


def _resolve_public_local_media(runner: JobRunner, job_id: str, path: str) -> Path:
    target = resolve_local_media(runner.jobs_dir, job_id, path)
    if is_private_job_path(target.relative_to(runner.jobs_dir.resolve() / job_id).as_posix()):
        raise InvalidArtifactPathError("Invalid media path")
    return target


def _issue_clip_media_grant(
    request: Request,
    job_id: str,
    clip_id: str,
    current_user: AuthenticatedUser,
    variant: PlaybackVariant,
    *,
    attachment: bool,
) -> JSONResponse:
    runner = _get_runner(request)
    cfg = request.app.state.settings
    ttl = cfg.media_download_grant_ttl_sec if attachment else cfg.media_playback_grant_ttl_sec
    disposition = "attachment" if attachment else "inline"
    try:
        validate_job_id(job_id)
        validate_upload_filename(clip_id)
        with runner.repo.locked_job(job_id, user_id=current_user.user_id) as (conn, _job):
            if not session_is_current(request, conn, current_user.user_id):
                raise HTTPException(status_code=401, detail="Authentication required.")
            clip = conn.execute(
                "SELECT title, video_key, poster_key FROM job_clips WHERE job_id = %s AND clip_id = %s",
                (job_id, clip_id),
            ).fetchone() or {}
            rel = _clip_media_path(job_id, clip_id, clip, variant)
            content_type = media_content_type(rel, poster=variant == "poster")
            if runner.storage.backend_name == "local":
                exists = _resolve_public_local_media(runner, job_id, rel).is_file()
            else:
                exists = runner.storage.exists(job_id, rel, fresh=True)
            if not exists:
                raise HTTPException(status_code=404, detail="Clip media not found")

            filename = safe_download_filename(clip.get("title") or "", clip_id) if attachment else ""
            expires = int(datetime.now(timezone.utc).timestamp()) + ttl
            if runner.storage.backend_name == "local":
                grant = MediaGrant(job_id, rel, disposition, filename, content_type, expires)
                token = sign_media_grant(grant, request.app.state.media_grant_key)
                url = f"{STREAM_PREFIX}{token}"
            else:
                url = runner.storage.get_presigned_download_url(
                    job_id, rel, expires_sec=ttl,
                    response_content_disposition=content_disposition(disposition, filename),
                    response_content_type=content_type,
                )
                if not url:
                    raise HTTPException(status_code=404, detail="Clip media not found")
    except (InvalidJobIdError, InvalidArtifactPathError, JobRecordNotFoundError) as exc:
        raise HTTPException(status_code=404, detail="Clip media not found") from exc

    grant_data = {
        "url": url,
        "expires_at": datetime.fromtimestamp(expires, timezone.utc).isoformat(),
        "expires_in_sec": ttl,
        "content_type": content_type,
    }
    if attachment:
        grant_data.update(filename=filename, disposition=disposition)
    else:
        grant_data.update(
            variant=variant, renew_after_sec=max(1, ttl * 3 // 4),
            supports_range=True, cross_origin="anonymous",
        )
    return JSONResponse(grant_data, headers={"Cache-Control": "private, no-store"})


@router.post("/jobs/{job_id}/clips/{clip_id}/playback-grant")
def create_playback_grant(
    job_id: str,
    clip_id: str,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
    variant: PlaybackVariant | None = Body(default=None, embed=True),
    query_variant: PlaybackVariant | None = Query(default=None, alias="variant"),
) -> JSONResponse:
    return _issue_clip_media_grant(
        request, job_id, clip_id, current_user, variant or query_variant or "rendered",
        attachment=False,
    )


@router.post("/jobs/{job_id}/clips/{clip_id}/download-grant")
def create_download_grant(
    job_id: str,
    clip_id: str,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
    variant: DownloadVariant | None = Body(default=None, embed=True),
    query_variant: DownloadVariant | None = Query(default=None, alias="variant"),
) -> JSONResponse:
    return _issue_clip_media_grant(
        request, job_id, clip_id, current_user, variant or query_variant or "rendered",
        attachment=True,
    )


@router.get("/media/stream/{token}")
@router.head("/media/stream/{token}")
def stream_local_media(token: str, request: Request) -> Response:
    try:
        grant = verify_media_grant(token, request.app.state.media_grant_key)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired media grant") from exc

    runner = _get_runner(request)
    if runner.storage.backend_name != "local" or runner.repo.get_job(grant.j) is None:
        raise HTTPException(status_code=404, detail="Clip media not found")

    try:
        target = _resolve_public_local_media(runner, grant.j, grant.p)
        ranges = request.headers.getlist("range")
        return local_media_response(
            runner.jobs_dir, target, grant, request.method, ",".join(ranges) if ranges else None,
        )
    except (InvalidJobIdError, InvalidArtifactPathError, OSError) as exc:
        raise HTTPException(status_code=404, detail="Clip media not found") from exc


def _merge_clip_overrides(
    existing: ClipOverrides, patch: ClipOverrides | None
) -> ClipOverrides:
    """Merge partial PATCH/rerender `ClipOverrides` onto persisted overrides."""
    if patch is None:
        return existing.model_copy(deep=True)
    merged_data = existing.model_dump()
    for field_name in patch.model_fields_set:
        if field_name not in ClipOverrides.model_fields:
            continue
        if field_name == "word_edits":
            merged_data["word_edits"] = [we.model_dump() for we in patch.word_edits]
        elif field_name == "subtitle_style" and patch.subtitle_style is not None:
            merged_data["subtitle_style"] = {
                **(merged_data["subtitle_style"] or {}),
                **patch.subtitle_style.model_dump(exclude_unset=True),
            }
        else:
            merged_data[field_name] = getattr(patch, field_name)
    return ClipOverrides.model_validate(merged_data)


def _load_clip_editor_context(
    runner: JobRunner,
    job_id: str,
    clip_id: str,
    current_user: AuthenticatedUser,
) -> dict[str, Any]:
    """Load owned job, PostgreSQL clip row, plan candidate, meta, and raw item or raise 404."""
    job = _require_owned_job(runner.repo, job_id, current_user)

    clip_row = runner.repo.get_job_clip(job_id, clip_id)
    plan_clip = None
    if runner.storage.exists(job_id, "03_clips_plan.json"):
        plan = ClipsPlanArtifact.model_validate(
            runner.storage.read_json(job_id, "03_clips_plan.json")
        )
        plan_clip = next((c for c in plan.clips if c.clip_id == clip_id), None)

    if clip_row is None and plan_clip is None:
        raise HTTPException(
            status_code=404, detail=f"Clip '{clip_id}' not found on job '{job_id}'"
        )

    meta = None
    if runner.storage.exists(job_id, "01_meta.json"):
        meta = MetaArtifact.model_validate(runner.storage.read_json(job_id, "01_meta.json"))

    raw_item = None
    if runner.storage.exists(job_id, "04_clips_raw.json"):
        raw_art = RawClipsArtifact.model_validate(
            runner.storage.read_json(job_id, "04_clips_raw.json")
        )
        raw_item = next((r for r in raw_art.clips if r.clip_id == clip_id), None)

    saved_overrides = ClipOverrides.model_validate(
        (clip_row or {}).get("overrides") or {}
    )
    return {
        "job": job,
        "clip_row": clip_row,
        "plan_clip": plan_clip,
        "meta": meta,
        "raw_item": raw_item,
        "saved_overrides": saved_overrides,
    }


@router.get("/jobs/{job_id}/clips/{clip_id}/editor")
def get_clip_editor(
    job_id: str,
    clip_id: str,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return lightweight clip polish payload (clip words, surrounding transcript, trim bounds, overrides)."""
    runner = _get_runner(request)
    ctx_data = _load_clip_editor_context(runner, job_id, clip_id, current_user)
    job = ctx_data["job"]
    clip_row = ctx_data["clip_row"]
    plan_clip = ctx_data["plan_clip"]
    meta = ctx_data["meta"]
    saved_overrides: ClipOverrides = ctx_data["saved_overrides"]

    if plan_clip is None or not runner.storage.exists(job_id, "02_transcript.json"):
        raise HTTPException(
            status_code=400,
            detail="Clip editor requires 02_transcript.json and 03_clips_plan.json artifacts",
        )

    transcript = TranscriptArtifact.model_validate(
        runner.storage.read_json(job_id, "02_transcript.json")
    )
    source_duration_sec = float(meta.duration_sec) if meta else 0.0
    try:
        effective_spans = apply_clip_trim_overrides(
            plan_clip.spans, saved_overrides, source_duration_sec=source_duration_sec
        )
    except ValueError:
        effective_spans = list(plan_clip.spans)

    trim_bounds = compute_clip_trim_bounds(
        plan_clip.spans, source_duration_sec=source_duration_sec
    )
    edit_map = {
        (int(we.start_ms), int(we.end_ms)): we.text
        for we in saved_overrides.word_edits
    }

    clip_dur = total_spans_duration(effective_spans)
    clip_words: list[dict[str, Any]] = []
    for seg in transcript.segments:
        for w in seg.words:
            mapped = map_global_interval_to_clip_spans(
                w.start,
                w.end,
                effective_spans,
                clip_dur=clip_dur,
                allow_point=True,
                coalesce_contiguous=True,
            )
            if not mapped:
                continue
            clip_start, clip_end = max(mapped, key=lambda iv: iv[1] - iv[0])
            start_ms = int(round(w.start * 1000))
            end_ms = int(round(w.end * 1000))
            clip_words.append(
                {
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "clip_start_sec": clip_start,
                    "clip_end_sec": clip_end,
                    "orig_word": w.word,
                    "text": edit_map.get((start_ms, end_ms), w.word),
                    "speaker": w.speaker or seg.speaker,
                }
            )

    matched_indices = [
        idx
        for idx, seg in enumerate(transcript.segments)
        if seg.id in set(plan_clip.segment_ids)
        or (seg.end > effective_spans[0].start and seg.start < effective_spans[-1].end)
    ]
    if matched_indices:
        first_idx = matched_indices[0]
        last_idx = matched_indices[-1]
        before_segs = transcript.segments[max(0, first_idx - 3) : first_idx]
        after_segs = transcript.segments[last_idx + 1 : last_idx + 4]
    else:
        before_segs = []
        after_segs = []

    def _serialize_ctx_seg(seg: Any) -> dict[str, Any]:
        return {
            "id": seg.id,
            "start": seg.start,
            "end": seg.end,
            "text": seg.text,
            "speaker": seg.speaker,
        }

    cfg = JobConfig.model_validate(job.get("job_config") or {})
    effective_framing = (
        saved_overrides.framing_mode
        or plan_clip.suggested_framing
        or cfg.framing_mode
    )
    effective_settings = {
        "subtitle_preset": saved_overrides.subtitle_preset or cfg.subtitle_preset,
        "framing_mode": effective_framing,
        "output_resolution": saved_overrides.output_resolution or cfg.output_resolution,
    }
    can_fast_rerender = runner.storage.exists(job_id, f"clips_raw/{clip_id}.mp4")

    def _artifact_url_from_key(key: str | None, default_rel: str) -> str:
        rel = str(key or "").strip()
        for prefix in (f"outputs/jobs/{job_id}/", f"temp/jobs/{job_id}/"):
            if rel.startswith(prefix):
                rel = rel[len(prefix) :]
                break
        if not rel:
            rel = default_rel
        return f"/api/jobs/{job_id}/artifacts/{rel.lstrip('/')}"

    poster_key = (clip_row or {}).get("poster_key")
    poster_url = (
        _artifact_url_from_key(poster_key, f"output/{clip_id}.jpg")
        if poster_key
        else None
    )

    return {
        "job_id": job_id,
        "clip_id": clip_id,
        "revision_id": (clip_row or {}).get("revision_id"),
        "head_revision_id": (clip_row or {}).get("head_revision_id"),
        "exported_revision_id": (clip_row or {}).get("exported_revision_id"),
        "has_unrendered_edits": (clip_row or {}).get("has_unrendered_edits", False),
        "latest_export": (clip_row or {}).get("latest_export"),
        "exports": (clip_row or {}).get("exports", []),
        "analysis_status": job["analysis_status"],
        "export_summary": runner.export_summary(job["clips"]),
        "title": (clip_row or {}).get("title") or plan_clip.title,
        "hook": (clip_row or {}).get("hook") or plan_clip.hook,
        "reason": (clip_row or {}).get("reason") if clip_row else plan_clip.reason,
        "virality_score": (clip_row or {}).get("virality_score", plan_clip.virality_score),
        "is_heatmap_peak": bool((clip_row or {}).get("is_heatmap_peak", False)),
        "render_status": (clip_row or {}).get("render_status", "ready"),
        "render_error": (clip_row or {}).get("render_error"),
        "start": effective_spans[0].start,
        "end": effective_spans[-1].end,
        "spans": [sp.model_dump() for sp in effective_spans],
        "duration_sec": float((clip_row or {}).get("duration_sec") or total_spans_duration(effective_spans)),
        "video_url": _artifact_url_from_key((clip_row or {}).get("video_key"), f"output/{clip_id}.mp4"),
        "subtitle_url": _artifact_url_from_key((clip_row or {}).get("subtitle_key"), f"output/{clip_id}.ass"),
        "poster_url": poster_url,
        "updated_at": (clip_row or {}).get("updated_at"),
        "effective_settings": effective_settings,
        "overrides": saved_overrides.model_dump(),
        "clip_words": clip_words,
        "context_before": [_serialize_ctx_seg(s) for s in before_segs],
        "context_after": [_serialize_ctx_seg(s) for s in after_segs],
        "trim_bounds": trim_bounds,
        **trim_bounds,
        "can_fast_rerender": can_fast_rerender,
        "clean_video_available": can_fast_rerender,
    }


@router.patch("/jobs/{job_id}/clips/{clip_id}")
def patch_clip_overrides(
    job_id: str,
    clip_id: str,
    payload: ClipOverridesPatch,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Validate and persist per-clip `ClipOverrides` and return `required_blocks`."""
    runner = _get_runner(request)
    try:
        with runner.job_activity(job_id, user_id=current_user.user_id):
            ctx_data = _load_clip_editor_context(runner, job_id, clip_id, current_user)
            artifacts = runner.load_clip_rerender_artifacts(job_id, clip_id)
            plan_clip = ctx_data["plan_clip"]
            meta = ctx_data["meta"]
            source_duration_sec = float(meta.duration_sec) if meta else 0.0
            # Use the same plan and duration for trim validation and block selection.
            artifacts.update(plan_clip=plan_clip, source_duration_sec=source_duration_sec)

            def _merge_and_validate(locked_clip: dict[str, Any]) -> dict[str, Any]:
                prev = ClipOverrides.model_validate(locked_clip.get("overrides") or {})
                merged = _merge_clip_overrides(prev, payload)
                if plan_clip is not None:
                    apply_clip_trim_overrides(
                        plan_clip.spans, merged, source_duration_sec=source_duration_sec
                    )
                return merged.model_dump()

            draft_defaults: dict[str, Any] | None = None
            if plan_clip is not None:
                draft_defaults = {
                    "user_id": current_user.user_id,
                    "title": plan_clip.title,
                    "hook": plan_clip.hook,
                    "reason": plan_clip.reason,
                    "virality_score": plan_clip.virality_score,
                    "duration_sec": total_spans_duration(plan_clip.spans),
                    "social_caption": plan_clip.social_caption,
                    "hashtags": list(plan_clip.hashtags or []),
                }

            job = ctx_data["job"]
            prev_overrides, updated_clip = runner.repo.patch_job_clip_overrides(
                job_id,
                clip_id,
                _merge_and_validate,
                user_id=current_user.user_id,
                expected_head_revision_id=payload.expected_head_revision_id,
                draft_defaults=draft_defaults,
            )
            overrides = updated_clip["overrides"]

            required_blocks = runner.compute_clip_required_blocks_from_artifacts(
                job_config=job.get("job_config") or {},
                clip_id=clip_id,
                new_overrides=ClipOverrides.model_validate(overrides),
                prev_overrides=ClipOverrides.model_validate(prev_overrides),
                artifacts=artifacts,
            )
    except RevisionConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail="Clip revision conflict: refresh before saving",
        ) from exc
    except (ClipRecordNotFoundError, JobRecordNotFoundError, JobNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "job_id": job_id,
        "clip_id": clip_id,
        "revision_id": updated_clip.get("revision_id"),
        "head_revision_id": updated_clip.get("head_revision_id"),
        "exported_revision_id": updated_clip.get("exported_revision_id"),
        "has_unrendered_edits": updated_clip.get("has_unrendered_edits", False),
        "overrides": overrides,
        "required_blocks": required_blocks,
    }


@router.post("/jobs/{job_id}/clips/{clip_id}/rerender", status_code=status.HTTP_202_ACCEPTED)
async def rerender_clip(
    job_id: str,
    clip_id: str,
    request: Request,
    payload: ClipOverrides | None = None,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> JSONResponse:
    """Persist optional overrides, mark only this clip `rendering`, and enqueue minimal blocks."""
    runner = _get_runner(request)
    try:
        with runner.job_activity(job_id, user_id=current_user.user_id):
            artifacts = runner.load_clip_rerender_artifacts(job_id, clip_id)

            def _prepare_rerender(
                locked_job: dict[str, Any], locked_clip: dict[str, Any]
            ) -> tuple[dict[str, Any], str]:
                prev = ClipOverrides.model_validate(locked_clip.get("overrides") or {})
                merged = _merge_clip_overrides(prev, payload)
                plan_clip = artifacts["plan_clip"]
                if plan_clip is not None:
                    apply_clip_trim_overrides(
                        plan_clip.spans, merged, source_duration_sec=artifacts["source_duration_sec"]
                    )
                required_blocks = runner.compute_clip_required_blocks_from_artifacts(
                    job_config=locked_job["job_config"],
                    clip_id=clip_id,
                    new_overrides=merged,
                    prev_overrides=prev,
                    artifacts=artifacts,
                )
                return merged.model_dump(), required_blocks[0]

            snapshot = runner.request_clip_rerender(job_id, clip_id, _prepare_rerender)
    except (JobNotFoundError, ClipRecordNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except JobStateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await runner.drain_queue_once()
    refreshed = runner.repo.get_job_for_user(job_id, current_user.user_id)
    body = runner.enrich_job(refreshed) if refreshed else snapshot
    return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=body)


@router.delete("/jobs/{job_id}")
async def delete_job(
    job_id: str,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Remove an inactive owned job's database record, then delete its artifacts."""
    try:
        validate_job_id(job_id)
    except InvalidJobIdError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    runner = _get_runner(request)
    try:
        deleted = await run_in_threadpool(
            runner.delete_job,
            job_id,
            user_id=current_user.user_id,
        )
    except JobActiveError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    await request.app.state.attempt_media_cleanup([job_id])
    return {"deleted": True, "job_id": job_id}
