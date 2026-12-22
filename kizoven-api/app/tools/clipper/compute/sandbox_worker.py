"""In-sandbox execution worker invoked inside E2B VM (`python3 -m app.tools.clipper.compute.sandbox_worker`)."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any

from app.tools.clipper.blocks.base import BlockContext
from app.tools.clipper.blocks.ingestor import LiveIngestorAdapter
from app.tools.clipper.blocks.stubs import create_default_registry
from app.platform.config import Settings, get_settings
from app.tools.clipper.contracts.schemas import (
    ClipOverrides,
    ClipsPlanArtifact,
    CropPlanArtifact,
    JobConfig,
    MetaArtifact,
    RawClipsArtifact,
    RenderManifestArtifact,
    TranscriptArtifact,
)
from app.platform.storage.workspace import (
    InvalidArtifactPathError,
    JobWorkspace,
    extract_upload_filename,
    is_private_job_path,
    validate_artifact_rel_path,
    validate_attempt_token,
    validate_upload_filename,
)
from app.platform.storage.adapter import (
    R2StorageAdapter,
    StorageAdapter,
    build_attempt_rel_path,
    create_storage_adapter,
)

RESULT_MARKER = "__AUTOCLIPPER_RESULT__:"


BLOCK_OUTPUT_MANIFESTS = {
    "ingestor": ("01_meta.json", MetaArtifact),
    "transcriber": ("02_transcript.json", TranscriptArtifact),
    "curator": ("03_clips_plan.json", ClipsPlanArtifact),
    "clip_fetcher": ("04_clips_raw.json", RawClipsArtifact),
    "reframer": ("04_crop_plan.json", CropPlanArtifact),
    "renderer": ("06_render_manifest.json", RenderManifestArtifact),
}


def _pull_missing_prerequisites(
    *,
    job_id: str,
    block_name: str,
    source_type: str,
    source_uri: str,
    required_artifacts: tuple[str, ...],
    workspace: JobWorkspace,
    storage: StorageAdapter,
    target_clip_id: str | None = None,
    attempt_token: str | None = None,
) -> None:
    """Hydrate missing prerequisites from attempt staging or canonical storage."""
    already_staged = hasattr(storage, "staged_files")
    if storage.backend_name != "r2" and attempt_token is None and not already_staged:
        return

    def fetch_missing(rel: str) -> None:
        if workspace.has_artifact(rel):
            return
        if attempt_token is not None and not already_staged:
            staged_rel = build_attempt_rel_path(attempt_token, rel)
            if storage.exists(job_id, staged_rel):
                storage.fetch_file(job_id, staged_rel, workspace.resolve_artifact_path(rel))
                return
        if storage.exists(job_id, rel):
            storage.fetch_file(job_id, rel, workspace.resolve_artifact_path(rel))

    # Ensure uploaded_media source file is present inside E2B workspace for ingestor/clip_fetcher
    if source_type == "uploaded_media" and block_name in ("ingestor", "clip_fetcher"):
        safe_name = extract_upload_filename(source_uri, expected_job_id=job_id)
        rel_path = f"uploads/{safe_name}"
        dest = workspace.resolve_upload_path(safe_name)
        if not dest.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(storage, R2StorageAdapter):
                for key in (f"temp/jobs/{job_id}/{rel_path}", f"temp/jobs/{job_id}/{safe_name}"):
                    try:
                        storage.s3.download_file(storage.bucket_name, key, str(dest))
                    except Exception:
                        dest.unlink(missing_ok=True)
                    else:
                        break
            if not dest.is_file() and storage.exists(job_id, rel_path):
                storage.fetch_file(job_id, rel_path, dest)

    for req in required_artifacts:
        fetch_missing(req)

    # For single-clip merge-in-place re-renders, pull existing downstream manifests if present
    if target_clip_id and block_name in ("clip_fetcher", "reframer", "renderer"):
        for manifest_rel in ("04_clips_raw.json", "04_crop_plan.json", "06_render_manifest.json"):
            fetch_missing(manifest_rel)

    if block_name in ("transcriber", "clip_fetcher") and workspace.has_artifact("01_meta.json"):
        meta = workspace.read_json_artifact("01_meta.json", MetaArtifact)
        for optional_rel in (meta.audio_path, meta.caption_path):
            if optional_rel:
                fetch_missing(optional_rel)

    if block_name in ("reframer", "renderer") and workspace.has_artifact("04_clips_raw.json"):
        raw = workspace.read_json_artifact("04_clips_raw.json", RawClipsArtifact)
        for item in raw.clips:
            if target_clip_id and item.clip_id != target_clip_id:
                continue
            fetch_missing(item.raw_path)


def _without_symlinks(workspace: JobWorkspace, rel: str) -> Path:
    path = workspace.job_dir
    for part in rel.split("/"):
        path = path / part
        if path.is_symlink():
            raise InvalidArtifactPathError(f"Artifact uses a symlink: {rel}")
    return path


def collect_block_output_artifacts(
    block_name: str,
    workspace: JobWorkspace,
    *,
    target_clip_id: str | None = None,
    skip_files: set[str] | None = None,
) -> tuple[list[str], str]:
    """Validate one block's entire publication set and put its manifest last."""
    manifest_rel, manifest_model = BLOCK_OUTPUT_MANIFESTS[block_name]
    skipped = skip_files or set()

    def validate_file(path: str, *, optional: bool = False) -> str | None:
        rel = validate_artifact_rel_path(path)
        if is_private_job_path(rel) or rel.startswith(("uploads/", "_raw_audio.")):
            raise InvalidArtifactPathError(f"Artifact cannot be published: {rel}")
        if rel in skipped:
            if optional:
                return None
            raise InvalidArtifactPathError(f"Required artifact is excluded: {rel}")
        if not _without_symlinks(workspace, rel).is_file():
            raise FileNotFoundError(f"Output artifact not found: {rel}")
        return rel

    validate_file(manifest_rel)
    manifest = workspace.read_json_artifact(manifest_rel, manifest_model)
    media_paths: list[str] = []
    if isinstance(manifest, MetaArtifact):
        media_paths = [path for path in (manifest.audio_path, manifest.caption_path) if path]
    elif isinstance(manifest, RawClipsArtifact):
        media_paths = [
            item.raw_path for item in manifest.clips
            if target_clip_id is None or item.clip_id == target_clip_id
        ]
    elif isinstance(manifest, RenderManifestArtifact):
        for item in manifest.outputs:
            if target_clip_id is None or item.clip_id == target_clip_id:
                media_paths.extend((item.output_path, item.subtitle_path))
                if item.poster_path is not None:
                    media_paths.append(item.poster_path)

    if (
        target_clip_id is not None
        and block_name in ("clip_fetcher", "renderer")
        and not media_paths
    ):
        raise ValueError(f"{manifest_rel} has no output for {target_clip_id}")
    ordered: dict[str, None] = {}
    for path in media_paths:
        rel = validate_file(path, optional=block_name == "ingestor")
        if rel == manifest_rel:
            raise InvalidArtifactPathError(f"Manifest references itself as media: {rel}")
        if rel is not None:
            ordered[rel] = None
    return [*ordered, manifest_rel], manifest_rel


def publish_block_outputs(
    *,
    job_id: str,
    block_name: str,
    workspace: JobWorkspace,
    storage: StorageAdapter,
    target_clip_id: str | None = None,
    skip_files: set[str] | None = None,
    attempt_token: str | None = None,
) -> dict[str, Any]:
    """Publish validated outputs and release rendered raw slices from sandbox disk."""
    if attempt_token is not None:
        validate_attempt_token(attempt_token)
    ordered, manifest_rel = collect_block_output_artifacts(
        block_name, workspace, target_clip_id=target_clip_id, skip_files=skip_files
    )
    raw_paths: list[Path] = []
    if block_name == "renderer":
        render_manifest = workspace.read_json_artifact(manifest_rel, RenderManifestArtifact)
        for item in render_manifest.outputs:
            if target_clip_id is None or item.clip_id == target_clip_id:
                clip_id = validate_upload_filename(item.clip_id)
                raw_paths.append(_without_symlinks(workspace, f"clips_raw/{clip_id}.mp4"))

    already_staged = hasattr(storage, "staged_files")
    token = getattr(storage, "token", None) if already_staged else attempt_token
    backing_storage = getattr(storage, "storage", None) if already_staged else storage
    for rel in ordered:
        local_file = workspace.resolve_artifact_path(rel)
        if isinstance(backing_storage, R2StorageAdapter):
            # Direct publication must upload even when size and mtime match a prior write.
            storage_rel = build_attempt_rel_path(token, rel) if token else rel
            backing_storage._uploaded_signatures.pop((job_id, storage_rel), None)
        if attempt_token is not None and not already_staged:
            storage.stage_attempt_file(job_id, attempt_token, rel, local_file)
        elif already_staged or storage.backend_name == "r2":
            storage.save_file(job_id, rel, local_file)

    for raw_path in raw_paths:
        if raw_path.is_file():
            raw_path.unlink(missing_ok=True)

    return {
        "manifest_artifact": manifest_rel,
        "published_artifacts": ordered,
        "staged": bool(attempt_token or already_staged),
        "attempt_token": attempt_token or getattr(storage, "token", None),
    }


def execute_sandbox_block(
    *,
    job_id: str,
    block_name: str,
    source_type: str,
    source_uri: str,
    title: str | None,
    min_clip_sec: float,
    max_clip_sec: float,
    job_config: JobConfig,
    workspace_root: Path,
    target_clip_id: str | None = None,
    clip_overrides: ClipOverrides | None = None,
    allow_source_cache: bool | None = None,
    billing_keys: dict[str, str] | None = None,
    settings: Settings | None = None,
    storage: StorageAdapter | None = None,
    registry: Any | None = None,
    attempt_token: str | None = None,
) -> dict[str, Any]:
    """Execute one Lego block inside E2B and publish its declared outputs."""
    if attempt_token is not None:
        validate_attempt_token(attempt_token)
    cfg = settings or get_settings()
    workspace = JobWorkspace(workspace_root, job_id)
    workspace.ensure_dirs()
    active_storage = storage or create_storage_adapter(cfg)
    active_registry = registry or create_default_registry(cfg)
    adapter = active_registry.get_active(block_name)

    skip_files = None
    if source_type == "uploaded_media":
        safe_name = extract_upload_filename(source_uri, expected_job_id=job_id)
        skip_files = {f"uploads/{safe_name}"}

    _pull_missing_prerequisites(
        job_id=job_id,
        block_name=block_name,
        source_type=source_type,
        source_uri=source_uri,
        required_artifacts=adapter.required_artifacts,
        workspace=workspace,
        storage=active_storage,
        target_clip_id=target_clip_id,
        attempt_token=attempt_token,
    )
    adapter.check_prerequisites(workspace)

    ctx = BlockContext(
        job_id=job_id,
        source_type=source_type,  # type: ignore[arg-type]
        source_uri=source_uri,
        title=title,
        workspace=workspace,
        min_clip_sec=min_clip_sec,
        max_clip_sec=max_clip_sec,
        job_config=job_config,
        target_clip_id=target_clip_id,
        clip_overrides=clip_overrides,
        allow_source_cache=allow_source_cache,
        billing_keys=billing_keys or {},
    )

    t0 = time.monotonic()
    adapter.run(ctx)
    duration_ms = int(round((time.monotonic() - t0) * 1000))

    publication = publish_block_outputs(
        job_id=job_id,
        block_name=block_name,
        workspace=workspace,
        storage=active_storage,
        target_clip_id=target_clip_id,
        skip_files=skip_files,
        attempt_token=attempt_token,
    )

    result: dict[str, Any] = {
        "job_id": job_id,
        "block_name": block_name,
        "duration_ms": duration_ms,
        "artifacts": publication["published_artifacts"],
        **publication,
    }
    if block_name == "ingestor" and workspace.has_artifact("01_meta.json"):
        meta = workspace.read_json_artifact("01_meta.json", MetaArtifact)
        result["title"] = meta.title
        result["duration_sec"] = meta.duration_sec
    elif block_name == "transcriber" and workspace.has_artifact("02_transcript.json"):
        tr = workspace.read_json_artifact("02_transcript.json", TranscriptArtifact)
        result["stt_provider"] = tr.provider
    elif block_name == "curator" and workspace.has_artifact("03_clips_plan.json"):
        plan = workspace.read_json_artifact("03_clips_plan.json", ClipsPlanArtifact)
        result["num_clips"] = int(plan.target_max_clips or len(plan.clips))
        result["candidate_clips"] = len(plan.clips)
        result["llm_provider"] = plan.provider
        result["llm_model"] = plan.model
    return result


def execute_sandbox_probe(
    raw_url: str,
    *,
    settings: Settings | None = None,
    ingestor: LiveIngestorAdapter | None = None,
) -> dict[str, Any]:
    """Probe external video metadata inside E2B sandbox and return compact fields."""
    cfg = settings or get_settings()
    active_ingestor = ingestor or LiveIngestorAdapter(
        cookies_path=cfg.ytdlp_cookies_path,
        proxy=cfg.ytdlp_proxy,
        timeout_sec=cfg.ingestor_timeout_sec,
        probe_timeout_sec=cfg.probe_timeout_sec,
        min_duration_sec=cfg.min_source_duration_sec,
        max_duration_sec=cfg.max_source_duration_sec,
    )
    info = active_ingestor.probe_external_url(
        raw_url, timeout_sec=cfg.probe_timeout_sec
    )
    return {
        "title": info.get("title"),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "channel": info.get("channel"),
        "uploader": info.get("uploader"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="E2B Sandbox block executor for Auto-Clipper")
    parser.add_argument("--job-id", default=None)
    parser.add_argument("--block", default=None)
    parser.add_argument(
        "--attempt-token", default=os.environ.get("AUTOCLIPPER_ATTEMPT_TOKEN", "").strip() or None
    )
    parser.add_argument("--probe", action="store_true")
    parser.add_argument(
        "--workspace-root",
        type=Path,
        default=Path(os.environ.get("AUTOCLIPPER_WORKSPACE_ROOT", "/tmp/workspace")),
    )
    args = parser.parse_args()

    if args.probe:
        raw_url = os.environ.get("AUTOCLIPPER_PROBE_URL", "").strip()
        if not raw_url:
            raise ValueError("AUTOCLIPPER_PROBE_URL is required for --probe")
        result = execute_sandbox_probe(raw_url)
        print(f"{RESULT_MARKER}{json.dumps(result)}", flush=True)
        return

    if not args.job_id or not args.block:
        parser.error("--job-id and --block are required unless --probe is set")

    raw_cfg = os.environ.get("AUTOCLIPPER_JOB_CONFIG_JSON", "{}")
    job_cfg = JobConfig.model_validate_json(raw_cfg)
    target_clip_id = os.environ.get("AUTOCLIPPER_TARGET_CLIP_ID", "").strip() or None
    raw_overrides = os.environ.get("AUTOCLIPPER_CLIP_OVERRIDES_JSON", "").strip()
    clip_overrides = ClipOverrides.model_validate_json(raw_overrides) if raw_overrides else None
    allow_cache_raw = os.environ.get("AUTOCLIPPER_ALLOW_SOURCE_CACHE", "").strip()
    allow_source_cache = (allow_cache_raw == "1") if allow_cache_raw else None
    title_raw = os.environ.get("AUTOCLIPPER_TITLE", "").strip()
    result = execute_sandbox_block(
        job_id=args.job_id,
        block_name=args.block,
        source_type=os.environ.get("AUTOCLIPPER_SOURCE_TYPE", "youtube_url"),
        source_uri=os.environ.get("AUTOCLIPPER_SOURCE_URI", ""),
        title=title_raw or None,
        min_clip_sec=float(os.environ.get("AUTOCLIPPER_MIN_CLIP_SEC", str(job_cfg.min_clip_sec))),
        max_clip_sec=float(os.environ.get("AUTOCLIPPER_MAX_CLIP_SEC", str(job_cfg.max_clip_sec))),
        job_config=job_cfg,
        workspace_root=args.workspace_root,
        target_clip_id=target_clip_id,
        clip_overrides=clip_overrides,
        allow_source_cache=allow_source_cache,
        billing_keys=json.loads(os.environ.get("AUTOCLIPPER_BILLING_KEYS_JSON", "{}")),
        attempt_token=args.attempt_token,
    )
    print(f"{RESULT_MARKER}{json.dumps(result)}", flush=True)


if __name__ == "__main__":
    main()
