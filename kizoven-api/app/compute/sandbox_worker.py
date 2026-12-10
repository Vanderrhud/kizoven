"""In-sandbox execution worker invoked inside E2B VM (`python3 -m app.compute.sandbox_worker`)."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any

from app.blocks.base import BlockContext
from app.blocks.ingestor import LiveIngestorAdapter
from app.blocks.stubs import create_default_registry
from app.config import Settings, get_settings
from app.contracts.schemas import (
    ClipOverrides,
    ClipsPlanArtifact,
    JobConfig,
    MetaArtifact,
    RawClipsArtifact,
    RenderManifestArtifact,
    TranscriptArtifact,
)
from app.contracts.workspace import JobWorkspace, extract_upload_filename
from app.storage.adapter import R2StorageAdapter, StorageAdapter, create_storage_adapter

RESULT_MARKER = "__AUTOCLIPPER_RESULT__:"


def _load_sync_manifest(path: Path) -> dict[str, list[int]]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_sync_manifest(path: Path, manifest: dict[str, list[int]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest), encoding="utf-8")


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
) -> None:
    """Pull missing required artifacts from R2 into the E2B `/tmp/workspace/<job_id>/`."""
    if storage.backend_name != "r2":
        return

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
        if not workspace.has_artifact(req) and storage.exists(job_id, req):
            storage.fetch_file(job_id, req, workspace.resolve_artifact_path(req))

    # For single-clip merge-in-place re-renders, pull existing downstream manifests if present
    if target_clip_id and block_name in ("clip_fetcher", "reframer", "renderer"):
        for manifest_rel in ("04_clips_raw.json", "04_crop_plan.json", "06_render_manifest.json"):
            if not workspace.has_artifact(manifest_rel) and storage.exists(job_id, manifest_rel):
                storage.fetch_file(
                    job_id, manifest_rel, workspace.resolve_artifact_path(manifest_rel)
                )

    if block_name in ("transcriber", "clip_fetcher") and workspace.has_artifact("01_meta.json"):
        meta = workspace.read_json_artifact("01_meta.json", MetaArtifact)
        for optional_rel in (meta.audio_path, meta.caption_path):
            if (
                optional_rel
                and not workspace.has_artifact(optional_rel)
                and storage.exists(job_id, optional_rel)
            ):
                storage.fetch_file(
                    job_id, optional_rel, workspace.resolve_artifact_path(optional_rel)
                )

    if block_name in ("reframer", "renderer") and workspace.has_artifact("04_clips_raw.json"):
        raw = workspace.read_json_artifact("04_clips_raw.json", RawClipsArtifact)
        for item in raw.clips:
            if target_clip_id and item.clip_id != target_clip_id:
                continue
            if not workspace.has_artifact(item.raw_path) and storage.exists(job_id, item.raw_path):
                storage.fetch_file(
                    job_id, item.raw_path, workspace.resolve_artifact_path(item.raw_path)
                )


def _dirty_sync_to_storage(
    *,
    job_id: str,
    block_name: str,
    workspace: JobWorkspace,
    storage: StorageAdapter,
    manifest_path: Path,
    skip_files: set[str] | None = None,
) -> list[str]:
    """Upload only new or modified workspace artifacts to R2 and clean up rendered raw slices."""
    manifest = _load_sync_manifest(manifest_path)
    synced_artifacts: list[str] = []
    skipped = skip_files or set()

    for rel in sorted(workspace.list_artifacts(), key=lambda rel: (rel.endswith(".json"), rel)):
        if rel.startswith("_raw_audio.") or rel in skipped:
            continue
        local_file = workspace.resolve_artifact_path(rel)
        if not local_file.is_file():
            continue
        synced_artifacts.append(rel)
        if storage.backend_name != "r2":
            continue
        stat = local_file.stat()
        sig = [int(stat.st_size), int(stat.st_mtime_ns)]
        if manifest.get(rel) == sig:
            continue
        storage.save_file(job_id, rel, local_file)
        manifest[rel] = sig

    # After Block 6 uploads output/clip_XX.mp4, remove clips_raw/clip_XX.mp4 inside E2B disk
    if block_name == "renderer" and workspace.has_artifact("06_render_manifest.json"):
        render_manifest = workspace.read_json_artifact(
            "06_render_manifest.json", RenderManifestArtifact
        )
        for item in render_manifest.outputs:
            raw_rel = f"clips_raw/{item.clip_id}.mp4"
            raw_path = workspace.resolve_artifact_path(raw_rel)
            if raw_path.is_file():
                raw_path.unlink(missing_ok=True)
                manifest.pop(raw_rel, None)
                if raw_rel in synced_artifacts:
                    synced_artifacts.remove(raw_rel)

    _save_sync_manifest(manifest_path, manifest)
    return synced_artifacts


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
) -> dict[str, Any]:
    """Execute one Lego block inside the E2B Sandbox workspace and dirty-sync outputs to R2."""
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

    manifest_path = workspace_root / f".sync_{job_id}.json"
    artifacts = _dirty_sync_to_storage(
        job_id=job_id,
        block_name=block_name,
        workspace=workspace,
        storage=active_storage,
        manifest_path=manifest_path,
        skip_files=skip_files,
    )

    result: dict[str, Any] = {
        "job_id": job_id,
        "block_name": block_name,
        "duration_ms": duration_ms,
        "artifacts": artifacts,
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
    )
    print(f"{RESULT_MARKER}{json.dumps(result)}", flush=True)


if __name__ == "__main__":
    main()
