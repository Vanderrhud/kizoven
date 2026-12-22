"""Manifest-driven E2B publication and attempt isolation without external services."""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.tools.clipper.blocks.base import BlockContext, BlockRegistry
from app.tools.clipper.blocks.stubs import (
    StubClipFetcherAdapter,
    StubCuratorAdapter,
    StubIngestorAdapter,
    StubReframerAdapter,
    StubRendererAdapter,
    StubTranscriberAdapter,
)
from app.tools.clipper.compute import sandbox_worker
from app.tools.clipper.compute.adapter import E2BSandboxComputeAdapter
from app.tools.clipper.compute.sandbox_worker import RESULT_MARKER, publish_block_outputs
from app.platform.config import Settings
from app.tools.clipper.contracts.schemas import MetaArtifact, RawClipsArtifact, RenderManifestArtifact
from app.platform.storage.workspace import InvalidArtifactPathError, JobWorkspace
from app.tools.clipper import runner
from app.platform.storage.adapter import LocalStorageAdapter, R2StorageAdapter, build_object_key
from tests.test_storage_adapter import FakeS3Client


JOB_ID = "job_publication"
TOKEN = "lease_abc"


class RecordingS3(FakeS3Client):
    def __init__(self):
        super().__init__()
        self.keys = []

    def upload_file(self, filename, bucket, key, ExtraArgs=None):
        super().upload_file(filename, bucket, key, ExtraArgs)
        self.keys.append(key)


@pytest.fixture
def r2():
    return R2StorageAdapter(
        account_id="acc", access_key_id="key", secret_access_key="sec",
        bucket_name="autoclipper", s3_client=RecordingS3(),
    )


@pytest.fixture
def workspace(tmp_path):
    ws = JobWorkspace(tmp_path / "sandbox", JOB_ID)
    ws.ensure_dirs()
    return ws


def context(workspace):
    return BlockContext(
        job_id=JOB_ID, source_type="uploaded_media", source_uri="uploads/input.mp4",
        title="Test publication", workspace=workspace,
    )


def write_media(workspace, rel, data=b"media"):
    path = workspace.resolve_artifact_path(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def block_outputs(workspace):
    # The dry-run fetcher and renderer generate metadata only. Supply actual files here.
    ctx = context(workspace)
    meta = StubIngestorAdapter().run(ctx)
    assert meta.audio_path is None and meta.caption_path is None
    meta.audio_path = "01_audio.mp3"
    meta.caption_path = "01_captions.json"
    workspace.write_json_artifact("01_meta.json", meta)
    StubTranscriberAdapter().run(ctx)
    plan = StubCuratorAdapter().run(ctx)
    plan.clips.append(plan.clips[0].model_copy(update={"clip_id": "clip_02"}))
    workspace.write_json_artifact("03_clips_plan.json", plan)
    raw = StubClipFetcherAdapter().run(ctx)
    StubReframerAdapter().run(ctx)
    render = StubRendererAdapter().run(ctx)
    render.outputs[1].poster_path = "output/clip_02.jpg"
    workspace.write_json_artifact("06_render_manifest.json", render)

    for rel in (
        meta.audio_path, meta.caption_path, *(item.raw_path for item in raw.clips),
        *(item.output_path for item in render.outputs),
        *(item.subtitle_path for item in render.outputs),
        render.outputs[1].poster_path, "uploads/input.mp4", "_raw_audio.mp3", "stray.tmp",
        "attempts/other/artifact.json",
    ):
        write_media(workspace, rel)
    return workspace


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        ("ingestor", ["01_audio.mp3", "01_captions.json", "01_meta.json"]),
        ("transcriber", ["02_transcript.json"]),
        ("curator", ["03_clips_plan.json"]),
        ("clip_fetcher", ["clips_raw/clip_01.mp4", "clips_raw/clip_02.mp4", "04_clips_raw.json"]),
        ("reframer", ["04_crop_plan.json"]),
        ("renderer", [
            "output/clip_01.mp4", "output/clip_01.ass", "output/clip_02.mp4",
            "output/clip_02.ass", "output/clip_02.jpg", "06_render_manifest.json",
        ]),
    ],
)
def test_direct_publication_orders_only_declared_outputs(block_outputs, r2, block, expected):
    receipt = publish_block_outputs(
        job_id=JOB_ID, block_name=block, workspace=block_outputs, storage=r2,
        skip_files={"uploads/input.mp4"},
    )
    assert receipt == {
        "manifest_artifact": expected[-1], "published_artifacts": expected,
        "staged": False, "attempt_token": None,
    }
    assert r2.s3.keys == [build_object_key(JOB_ID, rel) for rel in expected]
    assert not list(block_outputs.jobs_root.rglob(f".sync_{JOB_ID}.json"))


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        ("clip_fetcher", ["clips_raw/clip_02.mp4", "04_clips_raw.json"]),
        ("renderer", [
            "output/clip_02.mp4", "output/clip_02.ass", "output/clip_02.jpg",
            "06_render_manifest.json",
        ]),
    ],
)
def test_target_clip_scopes_uploads_and_local_cleanup(block_outputs, r2, block, expected):
    ws = block_outputs
    sibling = ws.resolve_artifact_path("clips_raw/clip_01.mp4")
    raw_rel = "clips_raw/clip_02.mp4"
    raw = ws.resolve_artifact_path(raw_rel)
    r2.save_file(JOB_ID, raw_rel, raw)
    r2.s3.keys.clear()

    publish_block_outputs(
        job_id=JOB_ID, block_name=block, workspace=ws, storage=r2, target_clip_id="clip_02",
    )
    assert r2.s3.keys == [build_object_key(JOB_ID, rel) for rel in expected]
    assert sibling.is_file()
    assert raw.is_file() == (block == "clip_fetcher")
    assert r2.s3.objects[build_object_key(JOB_ID, raw_rel)]["Body"] == b"media"


@pytest.mark.parametrize("attempt_token", [None, TOKEN])
def test_same_size_and_mtime_overwrite_republishes_in_r2(block_outputs, r2, attempt_token):
    ws = block_outputs
    kwargs = dict(
        job_id=JOB_ID, block_name="clip_fetcher", workspace=ws, storage=r2,
        target_clip_id="clip_02", attempt_token=attempt_token,
    )
    publish_block_outputs(**kwargs)
    raw = ws.resolve_artifact_path("clips_raw/clip_02.mp4")
    before = raw.stat()
    raw.write_bytes(b"newer")
    os.utime(raw, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert (raw.stat().st_size, raw.stat().st_mtime_ns) == (before.st_size, before.st_mtime_ns)

    publish_block_outputs(**kwargs)

    raw_key, manifest_key = r2.s3.keys[:2]
    assert r2.s3.keys == [raw_key, manifest_key, raw_key, manifest_key]
    assert r2.s3.objects[raw_key]["Body"] == b"newer"


def test_ingestor_deduplicates_media_and_honors_optional_skip(block_outputs, r2):
    ws = block_outputs
    meta = ws.read_json_artifact("01_meta.json", MetaArtifact)
    meta.caption_path = meta.audio_path
    ws.write_json_artifact("01_meta.json", meta)
    kwargs = dict(job_id=JOB_ID, block_name="ingestor", workspace=ws, storage=r2)
    assert publish_block_outputs(**kwargs)["published_artifacts"] == ["01_audio.mp3", "01_meta.json"]
    assert publish_block_outputs(**kwargs, skip_files={"01_audio.mp3"})["published_artifacts"] == [
        "01_meta.json",
    ]


@pytest.mark.parametrize(
    ("block", "path"),
    [
        ("ingestor", "01_audio.mp3"),
        ("clip_fetcher", "clips_raw/clip_02.mp4"),
        ("renderer", "output/clip_02.mp4"),
        ("renderer", "output/clip_02.ass"),
        ("renderer", "output/clip_02.jpg"),
    ],
)
def test_missing_media_aborts_all_uploads(block_outputs, r2, block, path):
    block_outputs.resolve_artifact_path(path).unlink()
    with pytest.raises(FileNotFoundError, match=path):
        publish_block_outputs(job_id=JOB_ID, block_name=block, workspace=block_outputs, storage=r2)
    assert r2.s3.keys == []


@pytest.mark.parametrize(
    "path",
    ["../secret.mp4", "/absolute.mp4", "attempts/tok/file.mp4", "uploads/input.mp4",
     r"uploads\input.mp4", "uploads/.staging/file.mp4", "_raw_audio.mp3"],
)
def test_unsafe_manifest_path_aborts_all_uploads(block_outputs, r2, path):
    ws = block_outputs
    manifest = ws.read_json_artifact("06_render_manifest.json", RenderManifestArtifact)
    manifest.outputs[1].output_path = path
    ws.write_json_artifact("06_render_manifest.json", manifest)
    with pytest.raises(InvalidArtifactPathError):
        publish_block_outputs(job_id=JOB_ID, block_name="renderer", workspace=ws, storage=r2)
    assert r2.s3.keys == []


@pytest.mark.parametrize("link_parent", [False, True])
def test_publication_rejects_symlinks_even_within_workspace(block_outputs, r2, link_parent):
    ws = block_outputs
    raw = ws.resolve_artifact_path("clips_raw/clip_02.mp4")
    target = raw.parent if link_parent else raw
    moved = target.with_name(target.name + "_moved")
    target.rename(moved)
    target.symlink_to(moved, target_is_directory=link_parent)
    with pytest.raises(InvalidArtifactPathError, match="symlink"):
        publish_block_outputs(job_id=JOB_ID, block_name="clip_fetcher", workspace=ws, storage=r2)
    assert r2.s3.keys == []


@pytest.mark.parametrize("block", ["clip_fetcher", "renderer"])
def test_missing_target_is_rejected(block_outputs, r2, block):
    with pytest.raises(ValueError, match="clip_99"):
        publish_block_outputs(
            job_id=JOB_ID, block_name=block, workspace=block_outputs, storage=r2,
            target_clip_id="clip_99",
        )
    assert r2.s3.keys == []


def test_render_failure_keeps_local_raw_for_retry(block_outputs, r2, monkeypatch):
    original = r2.s3.upload_file

    def fail_manifest(filename, bucket, key, ExtraArgs=None):
        if key.endswith("06_render_manifest.json"):
            raise OSError("manifest upload failed")
        original(filename, bucket, key, ExtraArgs)

    monkeypatch.setattr(r2.s3, "upload_file", fail_manifest)
    with pytest.raises(OSError, match="manifest upload failed"):
        publish_block_outputs(
            job_id=JOB_ID, block_name="renderer", workspace=block_outputs, storage=r2,
        )
    assert block_outputs.resolve_artifact_path("clips_raw/clip_01.mp4").is_file()
    assert block_outputs.resolve_artifact_path("clips_raw/clip_02.mp4").is_file()


def test_batch_renderer_removes_only_rendered_local_raw(block_outputs, r2):
    ws = block_outputs
    rendered = ("clips_raw/clip_01.mp4", "clips_raw/clip_02.mp4")
    for rel in rendered:
        r2.save_file(JOB_ID, rel, ws.resolve_artifact_path(rel))
    unrelated_raw = write_media(ws, "clips_raw/clip_03.mp4")

    publish_block_outputs(job_id=JOB_ID, block_name="renderer", workspace=ws, storage=r2)

    for rel in rendered:
        assert not ws.has_artifact(rel)
        assert r2.exists(JOB_ID, rel, fresh=True)
    assert unrelated_raw.is_file()


@pytest.mark.parametrize("use_cli_flag", [False, True])
def test_native_attempt_cli_stages_media_and_reads_staged_prerequisites(
    block_outputs, r2, tmp_path, monkeypatch, capsys, use_cli_flag,
):
    ws = block_outputs
    registry = BlockRegistry()

    class FixtureIngestor(StubIngestorAdapter):
        def run(self, ctx):
            return ws.read_json_artifact("01_meta.json", MetaArtifact)

    class CheckingTranscriber(StubTranscriberAdapter):
        def run(self, ctx):
            meta = ctx.workspace.read_json_artifact("01_meta.json", MetaArtifact)
            assert meta.title == "Test publication"
            assert ctx.workspace.has_artifact(meta.audio_path)
            assert ctx.workspace.has_artifact(meta.caption_path)
            return super().run(ctx)

    registry.register(FixtureIngestor())
    registry.register(CheckingTranscriber())
    monkeypatch.setattr(sandbox_worker, "create_default_registry", lambda cfg: registry)
    monkeypatch.setattr(sandbox_worker, "create_storage_adapter", lambda cfg: r2)
    monkeypatch.setattr(sandbox_worker, "get_settings", lambda: Settings(storage_backend="r2"))
    monkeypatch.setenv("AUTOCLIPPER_SOURCE_TYPE", "uploaded_media")
    monkeypatch.setenv("AUTOCLIPPER_SOURCE_URI", "uploads/input.mp4")
    monkeypatch.setenv("AUTOCLIPPER_ATTEMPT_TOKEN", "other_lease" if use_cli_flag else f" {TOKEN} ")
    token_args = ["--attempt-token", TOKEN] if use_cli_flag else []

    def execute_cli(block, root):
        monkeypatch.setattr(sys, "argv", [
            "sandbox_worker", "--job-id", JOB_ID, "--block", block, "--workspace-root",
            str(root), *token_args,
        ])
        sandbox_worker.main()
        return json.loads(capsys.readouterr().out.split(RESULT_MARKER)[-1])

    expected = ["01_audio.mp3", "01_captions.json", "01_meta.json"]
    result = execute_cli("ingestor", ws.jobs_root)
    assert result["artifacts"] == result["published_artifacts"] == expected
    assert result["manifest_artifact"] == expected[-1]
    assert result["attempt_token"] == TOKEN and result["staged"] is True
    assert r2.s3.keys == [build_object_key(JOB_ID, f"attempts/{TOKEN}/{rel}") for rel in expected]
    assert r2.list_files(JOB_ID) == []

    # A conflicting canonical manifest must lose to the staged one in a fresh workspace.
    canonical = ws.read_json_artifact("01_meta.json", MetaArtifact)
    canonical.title = "Canonical"
    r2.write_json(JOB_ID, "01_meta.json", canonical.model_dump(mode="json"))
    result = execute_cli("transcriber", tmp_path / "empty_sandbox")
    assert result["artifacts"] == result["published_artifacts"] == ["02_transcript.json"]
    assert result["attempt_token"] == TOKEN and result["staged"] is True
    assert r2.exists(JOB_ID, f"attempts/{TOKEN}/02_transcript.json")
    assert not r2.exists(JOB_ID, "02_transcript.json")
    assert not list(tmp_path.rglob(f".sync_{JOB_ID}.json"))


def test_native_local_attempt_and_invalid_token(block_outputs, tmp_path):
    storage = LocalStorageAdapter(tmp_path / "storage")
    kwargs = dict(
        job_id=JOB_ID, block_name="clip_fetcher", workspace=block_outputs, storage=storage,
        target_clip_id="clip_02",
    )
    with pytest.raises(InvalidArtifactPathError, match="attempt_token"):
        publish_block_outputs(**kwargs, attempt_token="../bad")
    assert not (storage.jobs_dir / JOB_ID).exists()

    receipt = publish_block_outputs(**kwargs, attempt_token=TOKEN)
    assert receipt["staged"] is True
    for rel in receipt["published_artifacts"]:
        assert storage.exists(JOB_ID, f"attempts/{TOKEN}/{rel}")
        assert not storage.exists(JOB_ID, rel)


def test_run_sandbox_attempt_stages_and_reports_outputs(block_outputs, tmp_path, monkeypatch, capsys):
    storage = LocalStorageAdapter(tmp_path / "storage")
    settings = Settings(storage_backend="local")
    monkeypatch.setattr(runner, "create_storage_adapter", lambda cfg: storage)
    monkeypatch.setattr("app.platform.config.get_settings", lambda: settings)
    registry = BlockRegistry()

    class FixtureFetcher(StubClipFetcherAdapter):
        def run(self, ctx):
            return ctx.workspace.read_json_artifact("04_clips_raw.json", RawClipsArtifact)

    registry.register(FixtureFetcher())
    execute = sandbox_worker.execute_sandbox_block
    staging_writes = []
    original_save = storage.save_file

    def record_save(job_id, rel, local_file):
        staging_writes.append(rel)
        return original_save(job_id, rel, local_file)

    monkeypatch.setattr(storage, "save_file", record_save)

    def execute_in_test_workspace(**kwargs):
        assert isinstance(kwargs["storage"], runner.AttemptStorage)
        assert kwargs["workspace_root"] == Path("/tmp/workspace/attempts") / TOKEN
        kwargs.update(workspace_root=block_outputs.jobs_root, registry=registry)
        return execute(**kwargs)

    monkeypatch.setattr(sandbox_worker, "execute_sandbox_block", execute_in_test_workspace)
    for key, value in {
        "EXPORT_LEASE": TOKEN, "STAGE_ANALYSIS": "0", "JOB_ID": JOB_ID,
        "BLOCK": "clip_fetcher", "TARGET_CLIP_ID": "clip_02", "SOURCE_TYPE": "uploaded_media",
        "SOURCE_URI": "uploads/input.mp4", "TITLE": "", "MIN_CLIP_SEC": "10",
        "MAX_CLIP_SEC": "75", "JOB_CONFIG_JSON": "{}",
    }.items():
        monkeypatch.setenv(f"AUTOCLIPPER_{key}", value)

    runner.run_sandbox_attempt()

    result = json.loads(capsys.readouterr().out.split(RESULT_MARKER)[-1])
    expected = ["clips_raw/clip_02.mp4", "04_clips_raw.json"]
    assert result["artifacts"] == result["published_artifacts"] == expected
    assert result["manifest_artifact"] == expected[-1]
    assert result["staged"] is True and result["attempt_token"] == TOKEN
    assert staging_writes == [f"attempts/{TOKEN}/{rel}" for rel in expected]
    assert storage.list_files(JOB_ID) == []


@pytest.mark.parametrize(
    ("receipt", "expected"),
    [
        ({
            "published_artifacts": [
                "01_meta.json", "attempts/token/file", r"attempts\token\file",
                "uploads/.staging/file", "../invalid",
            ],
            "artifacts": ["legacy.json"], "staged": False,
        }, ["01_meta.json"]),
        ({"published_artifacts": ["01_meta.json"], "staged": True}, []),
        ({"artifacts": ["02_transcript.json", "attempts/token/file"]}, ["02_transcript.json"]),
        ({"published_artifacts": [], "artifacts": ["legacy.json"]}, []),
    ],
)
def test_parent_r2_cache_accepts_only_public_receipts(workspace, r2, receipt, expected, monkeypatch):
    monkeypatch.setenv("AUTOCLIPPER_ATTEMPT_TOKEN", TOKEN if receipt.get("staged") else "")

    def run(command, **kwargs):
        assert kwargs["envs"].get("AUTOCLIPPER_ATTEMPT_TOKEN") == (
            TOKEN if receipt.get("staged") else None
        )
        return SimpleNamespace(exit_code=0, stdout=f"{RESULT_MARKER}{json.dumps(receipt)}")

    cfg = Settings(storage_backend="r2")
    compute = E2BSandboxComputeAdapter(api_key="test", settings=cfg)
    sbx = SimpleNamespace(commands=SimpleNamespace(run=run))
    assert compute._run_block_inside_sandbox(sbx, "ingestor", context(workspace), cfg, r2) == receipt
    assert r2._artifact_cache.get(JOB_ID, set()) == set(expected)
