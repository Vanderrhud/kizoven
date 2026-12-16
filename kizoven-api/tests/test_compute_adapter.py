"""Unit tests for LocalComputeAdapter and real-command E2BSandboxComputeAdapter (`1 Job = 1 Sandbox`)."""

import asyncio
import json
import tarfile
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.blocks.base import BlockContext
from app.blocks.clip_fetcher import LiveClipFetcherAdapter
from app.blocks.stubs import (
    StubClipFetcherAdapter,
    StubCuratorAdapter,
    StubIngestorAdapter,
    StubReframerAdapter,
    StubRendererAdapter,
    StubTranscriberAdapter,
    create_default_registry,
)
from app.compute.adapter import (
    ComputeConfigurationError,
    E2BSandboxComputeAdapter,
    LocalComputeAdapter,
    build_app_code_bundle,
    create_compute_adapter,
)
from app.compute.sandbox_worker import (
    RESULT_MARKER,
    _dirty_sync_to_storage,
    _pull_missing_prerequisites,
    execute_sandbox_probe,
)
from app.config import Settings
from app.contracts.schemas import BLOCK_ORDER, RawClipsArtifact
from app.contracts.workspace import InvalidArtifactPathError, JobWorkspace
from app.storage.adapter import LocalStorageAdapter


def _build_stub_registry():
    reg = create_default_registry()
    reg.register(StubIngestorAdapter(), activate=True)
    reg.register(StubTranscriberAdapter(), activate=True)
    reg.register(StubCuratorAdapter(), activate=True)
    reg.register(StubClipFetcherAdapter(), activate=True)
    reg.register(StubReframerAdapter(), activate=True)
    reg.register(StubRendererAdapter(), activate=True)
    return reg


def test_build_app_code_bundle_compact_and_clean() -> None:
    bundle = build_app_code_bundle()
    assert len(bundle) < 256 * 1024
    with tarfile.open(fileobj=BytesIO(bundle), mode="r:gz") as tar:
        names = tar.getnames()
    assert any(n.endswith("app/compute/sandbox_worker.py") for n in names)
    assert any(n.endswith("app/llm/adapter.py") for n in names)
    assert not any("e2b_template" in n for n in names)
    assert not any("__pycache__" in n or n.endswith(".onnx") for n in names)


def test_e2b_compute_fails_fast_without_api_key() -> None:
    with pytest.raises(ComputeConfigurationError):
        create_compute_adapter(Settings(compute_backend="e2b", e2b_api_key=""))


@pytest.mark.anyio
async def test_e2b_executes_all_6_blocks_in_single_sandbox_via_commands_run(
    tmp_path: Path,
) -> None:
    spawned: list[Any] = []
    killed: list[Any] = []
    reg = _build_stub_registry()
    storage = LocalStorageAdapter(tmp_path / "jobs")
    ws = JobWorkspace(tmp_path / "jobs", "job_e2b_all6")
    ws.ensure_dirs()
    ctx = BlockContext(
        job_id="job_e2b_all6",
        source_type="youtube_url",
        source_uri="https://youtu.be/example",
        title="E2B Full Pipeline Test",
        workspace=ws,
    )

    class FakeFiles:
        def __init__(self) -> None:
            self.written: dict[str, bytes] = {}

        def write(self, path: str, data: bytes) -> None:
            self.written[path] = bytes(data)

    class FakeCommands:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def run(
            self,
            cmd: str,
            *,
            cwd: str | None = None,
            envs: dict[str, str] | None = None,
            timeout: float | None = 60,
        ) -> SimpleNamespace:
            self.calls.append({"cmd": cmd, "cwd": cwd, "envs": envs or {}, "timeout": timeout})
            if cmd.startswith("mkdir -p"):
                return SimpleNamespace(exit_code=0, stdout="", stderr="")
            block_name = cmd.split("--block ")[1].strip().split()[0]
            reg.get_active(block_name).run(ctx)
            payload: dict[str, Any] = {"block_name": block_name, "artifacts": ws.list_artifacts()}
            if block_name == "curator":
                payload["num_clips"] = 8
            return SimpleNamespace(
                exit_code=0,
                stdout=f"{RESULT_MARKER}{json.dumps(payload)}\n",
                stderr="",
            )

    class FakeSandbox:
        def __init__(self) -> None:
            self.files = FakeFiles()
            self.commands = FakeCommands()
            self.timeouts: list[int] = []

        def set_timeout(self, t: int) -> None:
            self.timeouts.append(t)

        def kill(self) -> None:
            killed.append(self)

    def factory() -> FakeSandbox:
        sbx = FakeSandbox()
        spawned.append(sbx)
        return sbx

    adapter = E2BSandboxComputeAdapter(
        api_key="e2b_test_key",
        max_active_sandboxes=2,
        settings=Settings(compute_backend="e2b", e2b_api_key="e2b_test_key", storage_backend="local"),
        sandbox_factory=factory,
    )

    completed_blocks: list[str] = []
    await adapter.execute_media_batch(
        BLOCK_ORDER,
        ctx,
        reg,
        storage,
        on_block_complete=completed_blocks.append,
    )

    assert completed_blocks == list(BLOCK_ORDER)
    assert len(spawned) == 1
    assert len(killed) == 1
    sbx = spawned[0]
    assert "/tmp/autoclipper_app.tar.gz" in sbx.files.written
    # 1 tar extract + 6 block worker calls
    assert len(sbx.commands.calls) == 7
    assert any(t >= 300 + 8 * 45 for t in sbx.timeouts)
    assert ws.has_artifact("06_render_manifest.json")


@pytest.mark.anyio
async def test_e2b_fetcher_execution_mode_auto_falls_back_to_vps_on_bot_block(
    tmp_path: Path,
) -> None:
    reg = _build_stub_registry()
    storage = LocalStorageAdapter(tmp_path / "jobs")
    ws = JobWorkspace(tmp_path / "jobs", "job_bot_fb")
    ws.ensure_dirs()
    ctx = BlockContext(
        job_id="job_bot_fb",
        source_type="youtube_url",
        source_uri="https://youtu.be/botblocked",
        title="Bot Fallback Test",
        workspace=ws,
    )

    class FakeFiles:
        def write(self, path: str, data: bytes) -> None:
            pass

    class BotBlockedCommands:
        def run(self, cmd: str, **kwargs: Any) -> SimpleNamespace:
            if cmd.startswith("mkdir -p"):
                return SimpleNamespace(exit_code=0, stdout="", stderr="")
            return SimpleNamespace(
                exit_code=1,
                stdout="",
                stderr="ERROR: Sign in to confirm you're not a bot",
            )

    class FakeSandbox:
        def __init__(self) -> None:
            self.files = FakeFiles()
            self.commands = BotBlockedCommands()

        def kill(self) -> None:
            pass

    adapter = E2BSandboxComputeAdapter(
        api_key="e2b_test_key",
        fetcher_execution_mode="auto",
        settings=Settings(
            compute_backend="e2b",
            e2b_api_key="e2b_test_key",
            storage_backend="local",
            ytdlp_proxy="",
        ),
        sandbox_factory=lambda: FakeSandbox(),
    )

    await adapter.execute_block("ingestor", ctx, reg, storage)
    assert storage.exists("job_bot_fb", "01_meta.json")
    assert not list(Path("/tmp").glob("autoclipper_fetch_job_bot_fb_*"))


@pytest.mark.parametrize("scenario", ["existing-manifest", "no-manifest", "fetch-fails"])
def test_ephemeral_vps_targeted_refetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    ws = JobWorkspace(tmp_path, "job_vps_refetch")
    ws.ensure_dirs()
    ctx = BlockContext(
        job_id=ws.job_id,
        source_type="youtube_url",
        source_uri="https://youtu.be/demo",
        title="VPS refetch",
        workspace=ws,
        target_clip_id="clip_01",
    )
    registry = _build_stub_registry()
    for block_name in ("ingestor", "transcriber", "curator"):
        registry.get_active(block_name).run(ctx)
    manifest_rel = "04_clips_raw.json"
    media_rel = "clips_raw/clip_01.mp4"
    if scenario != "no-manifest":
        prior = registry.get_active("clip_fetcher").run(ctx)
        other_clip = prior.clips[0].model_copy(
            update={"clip_id": "clip_02", "raw_path": "clips_raw/clip_02.mp4"}
        )
        prior.clips.append(other_clip)
        ws.write_json_artifact(manifest_rel, prior)
        ws.resolve_artifact_path(media_rel).write_bytes(b"old video")
        ws.resolve_artifact_path(other_clip.raw_path).write_bytes(b"other video")

    storage = LocalStorageAdapter(tmp_path)
    save_file = storage.save_file
    uploads: list[str] = []

    def record_upload(job_id: str, rel_path: str, local_path: Path) -> str:
        uploads.append(rel_path)
        return save_file(job_id, rel_path, local_path)

    monkeypatch.setattr(storage, "save_file", record_upload)
    fetcher = LiveClipFetcherAdapter(settings_provider=Settings)
    registry.register(fetcher, activate=True)
    monkeypatch.setattr(fetcher, "_resolve_external_stream_urls", lambda *args, **kwargs: [])
    staged_roots: list[Path] = []

    def fetch_clip(*, ctx: BlockContext, target_mp4: Path, **kwargs: Any) -> float:
        staged_roots.append(ctx.workspace.job_dir.parent)
        assert ctx.workspace.has_artifact(manifest_rel) == (scenario != "no-manifest")
        target_mp4.write_bytes(b"replacement video")
        if scenario == "fetch-fails":
            raise RuntimeError("simulated fetch failure")
        return 5.0

    monkeypatch.setattr(fetcher, "_fetch_and_heal_clip", fetch_clip)
    compute = E2BSandboxComputeAdapter(api_key="", sandbox_factory=lambda: None)
    if scenario == "fetch-fails":
        before = {rel: ws.resolve_artifact_path(rel).read_bytes() for rel in ws.list_artifacts()}
        with pytest.raises(RuntimeError, match="simulated fetch failure"):
            compute._run_ephemeral_vps_fetch("clip_fetcher", ctx, registry, storage)
        assert uploads == []
        assert {rel: ws.resolve_artifact_path(rel).read_bytes() for rel in ws.list_artifacts()} == before
    else:
        assert compute._run_ephemeral_vps_fetch("clip_fetcher", ctx, registry, storage) == [
            media_rel, manifest_rel,
        ]
        assert uploads == [media_rel, manifest_rel]
        assert ws.resolve_artifact_path(media_rel).read_bytes() == b"replacement video"
        manifest = ws.read_json_artifact(manifest_rel, RawClipsArtifact)
        assert manifest.clips[0].clip_id == ctx.target_clip_id
        if scenario == "existing-manifest":
            assert manifest.clips[1:] == [other_clip]
            assert ws.resolve_artifact_path(other_clip.raw_path).read_bytes() == b"other video"
        else:
            assert len(manifest.clips) == 1

    assert len(staged_roots) == 1
    assert not staged_roots[0].exists()


def test_sandbox_worker_uploads_media_before_manifests(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path, "job_upload_order")
    ws.ensure_dirs()
    expected = ["clips_raw/clip_01.mp4", "output/clip_01.ass", "04_clips_raw.json"]
    for rel in expected:
        ws.resolve_artifact_path(rel).write_bytes(b"test artifact")
    uploads: list[str] = []
    storage = SimpleNamespace(
        backend_name="r2", save_file=lambda job_id, rel, path: uploads.append(rel)
    )
    synced = _dirty_sync_to_storage(
        job_id=ws.job_id,
        block_name="clip_fetcher",
        workspace=ws,
        storage=storage,
        manifest_path=tmp_path / "sync.json",
    )
    assert uploads == synced == expected


@pytest.mark.anyio
async def test_e2b_concurrency_limit_gates_simultaneous_jobs(tmp_path: Path) -> None:
    peak_active = 0
    current_active = 0
    reg = _build_stub_registry()
    storage = LocalStorageAdapter(tmp_path / "jobs")

    class FakeFiles:
        def write(self, path: str, data: bytes) -> None:
            pass

    class SlowCommands:
        def run(self, cmd: str, **kwargs: Any) -> SimpleNamespace:
            if cmd.startswith("mkdir -p"):
                return SimpleNamespace(exit_code=0, stdout="", stderr="")
            time.sleep(0.05)
            envs = kwargs.get("envs") or {}
            job_id = cmd.split("--job-id ")[1].split()[0]
            ws = JobWorkspace(tmp_path / "jobs", job_id)
            ws.ensure_dirs()
            c = BlockContext(
                job_id=job_id,
                source_type="youtube_url",
                source_uri=envs.get("AUTOCLIPPER_SOURCE_URI", "https://youtu.be/x"),
                title="conc",
                workspace=ws,
            )
            reg.get_active("ingestor").run(c)
            return SimpleNamespace(exit_code=0, stdout=f"{RESULT_MARKER}{{}}\n", stderr="")

    class SlowSandbox:
        def __init__(self) -> None:
            self.files = FakeFiles()
            self.commands = SlowCommands()

        def kill(self) -> None:
            nonlocal current_active
            current_active -= 1

    def factory() -> SlowSandbox:
        nonlocal peak_active, current_active
        current_active += 1
        peak_active = max(peak_active, current_active)
        return SlowSandbox()

    adapter = E2BSandboxComputeAdapter(
        api_key="e2b_test_key",
        max_active_sandboxes=2,
        settings=Settings(compute_backend="e2b", e2b_api_key="e2b_test_key", storage_backend="local"),
        sandbox_factory=factory,
    )

    async def run_one(idx: int) -> None:
        ws = JobWorkspace(tmp_path / "jobs", f"job_conc_{idx}")
        ws.ensure_dirs()
        ctx = BlockContext(
            job_id=f"job_conc_{idx}",
            source_type="youtube_url",
            source_uri="https://youtu.be/example",
            title=f"Job {idx}",
            workspace=ws,
        )
        await adapter.execute_block("ingestor", ctx, reg, storage)

    await asyncio.gather(*(run_one(i) for i in range(5)))
    assert peak_active <= 2
    assert adapter.active_sandboxes == 0
    assert adapter.max_sandboxes == 2


@pytest.mark.parametrize(
    ("block_name", "source_uri", "object_key", "expected"),
    [
        ("ingestor", "uploads/input.mp4", "temp/jobs/job_01/uploads/input.mp4", b"current upload"),
        ("clip_fetcher", "temp/jobs/job_01/input.mp4", "temp/jobs/job_01/input.mp4", b"legacy upload"),
        ("ingestor", "temp/jobs/other_job/uploads/input.mp4", "temp/jobs/other_job/uploads/input.mp4", None),
    ],
)
def test_sandbox_worker_pulls_only_job_scoped_uploads(
    tmp_path: Path, block_name: str, source_uri: str, object_key: str, expected: bytes | None,
) -> None:
    from app.storage.adapter import R2StorageAdapter
    from tests.test_storage_adapter import FakeS3Client

    fake_s3 = FakeS3Client()
    fake_s3.put_object(Bucket="autoclipper", Key="temp/jobs/job_01/input.mp4", Body=b"legacy upload")
    fake_s3.put_object(Bucket="autoclipper", Key=object_key, Body=expected or b"other job upload")
    storage = R2StorageAdapter(
        account_id="acc", access_key_id="key", secret_access_key="sec",
        bucket_name="autoclipper", s3_client=fake_s3,
    )
    ws = JobWorkspace(tmp_path, "job_01")
    ws.ensure_dirs()
    kwargs = dict(
        job_id=ws.job_id, block_name=block_name, source_type="uploaded_media", source_uri=source_uri,
        required_artifacts=(), workspace=ws, storage=storage,
    )
    dest = ws.resolve_upload_path("input.mp4")

    if expected is None:
        with pytest.raises(InvalidArtifactPathError):
            _pull_missing_prerequisites(**kwargs)
        assert not dest.exists()
    else:
        _pull_missing_prerequisites(**kwargs)
        assert dest.read_bytes() == expected
    assert not (ws.job_dir / "input.mp4").exists()


def test_sandbox_worker_dirty_sync_r2_and_post_render_raw_cleanup(
    tmp_path: Path,
) -> None:
    from app.compute.sandbox_worker import execute_sandbox_block
    from app.contracts.schemas import JobConfig
    from app.storage.adapter import R2StorageAdapter
    from tests.test_storage_adapter import FakeS3Client

    fake_s3 = FakeS3Client()
    r2 = R2StorageAdapter(
        account_id="acc",
        access_key_id="key",
        secret_access_key="sec",
        bucket_name="autoclipper",
        s3_client=fake_s3,
    )
    reg = _build_stub_registry()
    ws_root = tmp_path / "sbx_ws"
    job_id = "job_sw_01"

    # Run Blocks 1..4, seed raw clip produced by clip_fetcher, then run Block 5 (reframer)
    for blk in ("ingestor", "transcriber", "curator", "clip_fetcher"):
        execute_sandbox_block(
            job_id=job_id,
            block_name=blk,
            source_type="youtube_url",
            source_uri="https://youtu.be/demo",
            title="SW Test",
            min_clip_sec=30.0,
            max_clip_sec=75.0,
            job_config=JobConfig(),
            workspace_root=ws_root,
            settings=Settings(storage_backend="r2"),
            storage=r2,
            registry=reg,
        )

    raw_clip = ws_root / job_id / "clips_raw" / "clip_01.mp4"
    raw_clip.write_bytes(b"raw-slice")

    execute_sandbox_block(
        job_id=job_id,
        block_name="reframer",
        source_type="youtube_url",
        source_uri="https://youtu.be/demo",
        title="SW Test",
        min_clip_sec=30.0,
        max_clip_sec=75.0,
        job_config=JobConfig(),
        workspace_root=ws_root,
        settings=Settings(storage_backend="r2"),
        storage=r2,
        registry=reg,
    )
    uploads_before_render = fake_s3.upload_calls

    res = execute_sandbox_block(
        job_id=job_id,
        block_name="renderer",
        source_type="youtube_url",
        source_uri="https://youtu.be/demo",
        title="SW Test",
        min_clip_sec=30.0,
        max_clip_sec=75.0,
        job_config=JobConfig(),
        workspace_root=ws_root,
        settings=Settings(storage_backend="r2"),
        storage=r2,
        registry=reg,
    )
    assert not raw_clip.exists()
    assert "06_render_manifest.json" in res["artifacts"]
    assert fake_s3.upload_calls == uploads_before_render + 1


@pytest.mark.anyio
async def test_e2b_cancel_job_immediately_kills_active_sandbox(tmp_path: Path) -> None:
    import threading

    killed_events: list[str] = []
    started = threading.Event()
    release = threading.Event()
    reg = _build_stub_registry()
    storage = LocalStorageAdapter(tmp_path / "jobs")
    ws = JobWorkspace(tmp_path / "jobs", "job_e2b_cancel")
    ws.ensure_dirs()
    ctx = BlockContext(
        job_id="job_e2b_cancel",
        source_type="youtube_url",
        source_uri="https://youtu.be/cancel",
        title="Cancel Sandbox Test",
        workspace=ws,
    )

    class FakeFiles:
        def write(self, path: str, data: bytes) -> None:
            del path, data

    class FakeCommands:
        def run(self, cmd: str, **_kwargs: Any) -> SimpleNamespace:
            if cmd.startswith("mkdir -p"):
                return SimpleNamespace(exit_code=0, stdout="", stderr="")
            started.set()
            release.wait(timeout=3.0)
            return SimpleNamespace(exit_code=1, stdout="", stderr="killed")

    class FakeSandbox:
        def __init__(self) -> None:
            self.files = FakeFiles()
            self.commands = FakeCommands()

        def kill(self) -> None:
            killed_events.append("killed")
            release.set()

    adapter = E2BSandboxComputeAdapter(
        api_key="test-key",
        sandbox_factory=FakeSandbox,
    )

    task = asyncio.create_task(adapter.execute_block("ingestor", ctx, reg, storage))
    await asyncio.to_thread(started.wait, 2.0)
    assert adapter.cancel_job("job_e2b_cancel") is True
    assert killed_events == ["killed"]
    with pytest.raises(RuntimeError):
        await task
    assert adapter.cancel_job("job_e2b_cancel") is False


@pytest.mark.anyio
async def test_e2b_requested_format_error_vps_lock_sandbox_mode_and_dynamic_block_timeout(
    tmp_path: Path,
) -> None:
    from app.blocks.base import BlockAdapter
    from app.contracts.schemas import ClipCandidate, ClipsPlanArtifact, MetaArtifact

    reg = _build_stub_registry()
    storage = LocalStorageAdapter(tmp_path / "jobs")

    # 1. Track concurrent VPS fallback executions & verify allow_source_cache=False
    active_vps = 0
    peak_vps = 0
    seen_allow_cache_on_vps: list[bool | None] = []

    class SlowVpsIngestor(BlockAdapter):
        block_name = "ingestor"
        adapter_name = "ytdlp_local_ingestor"
        description = "slow vps test"
        mode = "live"
        required_artifacts = ()
        output_artifact = "01_meta.json"

        def run(self, ctx: BlockContext) -> MetaArtifact:
            nonlocal active_vps, peak_vps
            seen_allow_cache_on_vps.append(ctx.allow_source_cache)
            active_vps += 1
            peak_vps = max(peak_vps, active_vps)
            time.sleep(0.05)
            active_vps -= 1
            m = MetaArtifact(
                job_id=ctx.job_id,
                source_type=ctx.source_type,
                source_uri=ctx.source_uri,
                title=ctx.title or "t",
                duration_sec=600.0,
                ingest_mode="audio_first",
            )
            ctx.workspace.write_json_artifact("01_meta.json", m)
            return m

    reg.register(SlowVpsIngestor(), activate=True)

    class FormatFailCommands:
        def run(self, cmd: str, **kwargs: Any) -> SimpleNamespace:
            if cmd.startswith("mkdir -p"):
                return SimpleNamespace(exit_code=0, stdout="", stderr="")
            return SimpleNamespace(
                exit_code=1,
                stdout="",
                stderr="ERROR: [youtube] xyz: Requested format is not available",
            )

    class FailSandbox:
        def __init__(self) -> None:
            self.files = SimpleNamespace(write=lambda *_a, **_kw: None)
            self.commands = FormatFailCommands()

        def kill(self) -> None:
            pass

    auto_adapter = E2BSandboxComputeAdapter(
        api_key="e2b_test_key",
        fetcher_execution_mode="auto",
        max_active_sandboxes=4,
        settings=Settings(
            compute_backend="e2b",
            e2b_api_key="e2b_test_key",
            storage_backend="local",
            ytdlp_proxy="",
        ),
        sandbox_factory=FailSandbox,
    )

    async def run_vps_fallback(idx: int) -> None:
        ws = JobWorkspace(tmp_path / "jobs", f"job_vps_lock_{idx}")
        ws.ensure_dirs()
        c = BlockContext(
            job_id=f"job_vps_lock_{idx}",
            source_type="youtube_url",
            source_uri="https://youtu.be/fmt",
            title=f"Fmt {idx}",
            workspace=ws,
        )
        await auto_adapter.execute_block("ingestor", c, reg, storage)

    await asyncio.gather(run_vps_fallback(1), run_vps_fallback(2))
    assert peak_vps == 1
    assert seen_allow_cache_on_vps == [False, False]

    # 2. In strict `sandbox` mode, "Requested format is not available" MUST NOT trigger VPS fallback
    sandbox_only_adapter = E2BSandboxComputeAdapter(
        api_key="e2b_test_key",
        fetcher_execution_mode="sandbox",
        settings=Settings(
            compute_backend="e2b",
            e2b_api_key="e2b_test_key",
            storage_backend="local",
            ytdlp_proxy="",
        ),
        sandbox_factory=FailSandbox,
    )
    ws_sbx = JobWorkspace(tmp_path / "jobs", "job_sbx_only")
    ws_sbx.ensure_dirs()
    with pytest.raises(RuntimeError, match="Requested format is not available"):
        await sandbox_only_adapter.execute_block(
            "ingestor",
            BlockContext(
                job_id="job_sbx_only",
                source_type="youtube_url",
                source_uri="https://youtu.be/fmt",
                title="Sbx Only",
                workspace=ws_sbx,
            ),
            reg,
            storage,
        )

    # 3. Verify AUTOCLIPPER_ALLOW_SOURCE_CACHE="1" & dynamic block_timeout propagation + primary num_clips
    reg2 = _build_stub_registry()
    ws_dyn = JobWorkspace(tmp_path / "jobs", "job_dyn_to")
    ws_dyn.ensure_dirs()
    seen_cmd_timeouts: list[tuple[str, float]] = []
    seen_envs: list[dict[str, str]] = []

    class DynCommands:
        def run(self, cmd: str, **kwargs: Any) -> SimpleNamespace:
            if cmd.startswith("mkdir -p"):
                return SimpleNamespace(exit_code=0, stdout="", stderr="")
            blk = cmd.split("--block ")[1].strip().split()[0]
            seen_cmd_timeouts.append((blk, float(kwargs.get("timeout") or 0)))
            seen_envs.append(dict(kwargs.get("envs") or {}))
            c = BlockContext(
                job_id="job_dyn_to",
                source_type="youtube_url",
                source_uri="https://youtu.be/dyn",
                title="Dyn Timeout",
                workspace=ws_dyn,
            )
            reg2.get_active(blk).run(c)
            payload: dict[str, Any] = {"block_name": blk, "artifacts": ws_dyn.list_artifacts()}
            if blk == "curator":
                # 20 primary clips -> desired timeout = 300 + 20 * 45 = 1200s
                ws_dyn.write_json_artifact(
                    "03_clips_plan.json",
                    ClipsPlanArtifact(
                        provider="gemini",
                        model="gemini-flash-latest",
                        target_max_clips=20,
                        clips=[
                            ClipCandidate(
                                clip_id=f"clip_{i:02d}",
                                title=f"C{i}",
                                hook="H",
                                virality_score=90,
                                start=1.0,
                                end=10.0,
                                segment_ids=["S001"],
                            )
                            for i in range(1, 23)
                        ],
                    ),
                )
                payload["num_clips"] = 20
            return SimpleNamespace(
                exit_code=0,
                stdout=f"{RESULT_MARKER}{json.dumps(payload)}\n",
                stderr="",
            )

    class DynSandbox:
        def __init__(self) -> None:
            self.files = SimpleNamespace(write=lambda *_a, **_kw: None)
            self.commands = DynCommands()
            self.timeouts: list[int] = []

        def set_timeout(self, t: int) -> None:
            self.timeouts.append(t)

        def kill(self) -> None:
            pass

    dyn_sbx = DynSandbox()
    dyn_adapter = E2BSandboxComputeAdapter(
        api_key="e2b_test_key",
        timeout_sec=900,
        settings=Settings(compute_backend="e2b", e2b_api_key="e2b_test_key", storage_backend="local"),
        sandbox_factory=lambda: dyn_sbx,
    )
    await dyn_adapter.execute_media_batch(
        BLOCK_ORDER,
        BlockContext(
            job_id="job_dyn_to",
            source_type="youtube_url",
            source_uri="https://youtu.be/dyn",
            title="Dyn Timeout",
            workspace=ws_dyn,
        ),
        reg2,
        storage,
    )
    assert all(e.get("AUTOCLIPPER_ALLOW_SOURCE_CACHE") == "1" for e in seen_envs)
    # 20 primary clips -> 300 + 20*45 = 1200s (not 22*45 = 1290s)
    assert 1200 in dyn_sbx.timeouts
    assert 1290 not in dyn_sbx.timeouts
    timeout_by_blk = dict(seen_cmd_timeouts)
    assert timeout_by_blk["ingestor"] == 900.0
    assert timeout_by_blk["clip_fetcher"] == 1200.0
    assert timeout_by_blk["renderer"] == 1200.0


def test_sandbox_worker_execute_sandbox_probe_returns_compact_metadata() -> None:
    calls: list[tuple[str, int | None]] = []

    class FakeProbeIngestor:
        def probe_external_url(
            self, raw_url: str, *, timeout_sec: int | None = None
        ) -> dict[str, Any]:
            calls.append((raw_url, timeout_sec))
            return {
                "title": "Sample Video",
                "duration": 399.0,
                "thumbnail": "https://img.example.com/thumb.jpg",
                "channel": "Sample Channel",
                "uploader": "Sample Uploader",
                "formats": [{"format_id": "18", "url": "https://heavy-blob"}],
                "heatmap": [{"start_time": 0, "end_time": 10, "value": 0.9}],
            }

    cfg = Settings(_env_file=None, probe_timeout_sec=22)
    result = execute_sandbox_probe(
        "https://www.youtube.com/watch?v=V9On6L74Drk",
        settings=cfg,
        ingestor=FakeProbeIngestor(),  # type: ignore[arg-type]
    )
    assert calls == [("https://www.youtube.com/watch?v=V9On6L74Drk", 22)]
    assert result == {
        "title": "Sample Video",
        "duration": 399.0,
        "thumbnail": "https://img.example.com/thumb.jpg",
        "channel": "Sample Channel",
        "uploader": "Sample Uploader",
    }


@pytest.mark.anyio
async def test_e2b_probe_external_url_runs_inside_sandbox_and_forwards_proxy() -> None:
    spawned: list[Any] = []
    killed: list[Any] = []
    probe_url = "https://www.youtube.com/watch?v=V9On6L74Drk&pp=sAQB"

    class FakeFiles:
        def __init__(self) -> None:
            self.written: dict[str, bytes] = {}

        def write(self, path: str, data: bytes) -> None:
            self.written[path] = bytes(data)

    class FakeCommands:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def run(
            self,
            cmd: str,
            *,
            cwd: str | None = None,
            envs: dict[str, str] | None = None,
            timeout: float | None = 60,
        ) -> SimpleNamespace:
            self.calls.append(
                {"cmd": cmd, "cwd": cwd, "envs": dict(envs or {}), "timeout": timeout}
            )
            if cmd.startswith("mkdir -p"):
                return SimpleNamespace(exit_code=0, stdout="", stderr="")
            payload = {
                "title": "Demo",
                "duration": 120.0,
                "thumbnail": "https://img.example.com/t.jpg",
                "channel": "DemoChan",
                "uploader": "DemoUp",
            }
            return SimpleNamespace(
                exit_code=0,
                stdout=f"{RESULT_MARKER}{json.dumps(payload)}\n",
                stderr="",
            )

    class FakeSandbox:
        def __init__(self) -> None:
            self.files = FakeFiles()
            self.commands = FakeCommands()
            self.timeouts: list[int] = []

        def set_timeout(self, t: int) -> None:
            self.timeouts.append(t)

        def kill(self) -> None:
            killed.append(self)

    def factory() -> FakeSandbox:
        sbx = FakeSandbox()
        spawned.append(sbx)
        return sbx

    adapter = E2BSandboxComputeAdapter(
        api_key="e2b_test_key",
        fetcher_execution_mode="auto",
        settings=Settings(
            _env_file=None,
            compute_backend="e2b",
            e2b_api_key="e2b_test_key",
            ytdlp_proxy="http://proxy.example:8080",
            probe_timeout_sec=25,
        ),
        sandbox_factory=factory,
    )

    host_ingestor_called = False

    class UnusedHostIngestor:
        def probe_external_url(self, raw_url: str) -> dict[str, Any]:
            nonlocal host_ingestor_called
            host_ingestor_called = True
            return {"duration": 1.0}

    info = await adapter.probe_external_url(
        probe_url, ingestor=UnusedHostIngestor(), timeout_sec=25
    )
    assert info["title"] == "Demo"
    assert info["duration"] == 120.0
    assert host_ingestor_called is False
    assert len(spawned) == 1
    assert len(killed) == 1
    assert adapter.active_sandboxes == 0
    assert "/tmp/autoclipper_app.tar.gz" in spawned[0].files.written

    probe_call = spawned[0].commands.calls[1]
    assert probe_call["cmd"] == "python3 -m app.compute.sandbox_worker --probe"
    assert probe_url not in probe_call["cmd"]
    assert probe_call["envs"]["AUTOCLIPPER_PROBE_URL"] == probe_url
    assert probe_call["envs"]["YTDLP_PROXY"] == "http://proxy.example:8080"
    assert probe_call["envs"]["PROBE_TIMEOUT_SEC"] == "25"


@pytest.mark.anyio
async def test_e2b_probe_external_url_respects_vps_mode() -> None:
    spawned: list[Any] = []
    host_calls: list[str] = []

    class HostIngestor:
        def probe_external_url(self, raw_url: str) -> dict[str, Any]:
            host_calls.append(raw_url)
            return {"title": "Host Title", "duration": 65.0}

    adapter = E2BSandboxComputeAdapter(
        api_key="e2b_test_key",
        fetcher_execution_mode="vps",
        settings=Settings(_env_file=None, compute_backend="e2b", e2b_api_key="e2b_test_key"),
        sandbox_factory=lambda: spawned.append("spawned"),
    )
    info = await adapter.probe_external_url(
        "https://youtu.be/vpsonly", ingestor=HostIngestor(), timeout_sec=15
    )
    assert info == {"title": "Host Title", "duration": 65.0}
    assert host_calls == ["https://youtu.be/vpsonly"]
    assert spawned == []


@pytest.mark.anyio
async def test_e2b_probe_external_url_wraps_sdk_exit_and_timeout_errors() -> None:
    class FakeCommandExitException(Exception):
        def __init__(self, stderr: str, exit_code: int = 1) -> None:
            super().__init__(stderr)
            self.stderr = stderr
            self.stdout = ""
            self.exit_code = exit_code

    class FakeTimeoutException(Exception):
        pass

    killed: list[str] = []

    def make_adapter(exc_to_raise: Exception) -> E2BSandboxComputeAdapter:
        class FailingCommands:
            def run(self, cmd: str, **kwargs: Any) -> SimpleNamespace:
                if cmd.startswith("mkdir -p"):
                    return SimpleNamespace(exit_code=0, stdout="", stderr="")
                raise exc_to_raise

        class FailingSandbox:
            def __init__(self) -> None:
                self.files = SimpleNamespace(write=lambda *_a, **_kw: None)
                self.commands = FailingCommands()

            def kill(self) -> None:
                killed.append("killed")

        return E2BSandboxComputeAdapter(
            api_key="e2b_test_key",
            fetcher_execution_mode="sandbox",
            settings=Settings(
                _env_file=None,
                compute_backend="e2b",
                e2b_api_key="e2b_test_key",
                probe_timeout_sec=15,
            ),
            sandbox_factory=FailingSandbox,
        )

    class UnusedIngestor:
        def probe_external_url(self, raw_url: str) -> dict[str, Any]:
            raise AssertionError("Host ingestor should not be called")

    adapter_exit = make_adapter(FakeCommandExitException("ERROR: Video unavailable", 1))
    with pytest.raises(RuntimeError, match="Video unavailable"):
        await adapter_exit.probe_external_url(
            "https://youtu.be/missing", ingestor=UnusedIngestor(), timeout_sec=15
        )
    assert adapter_exit.active_sandboxes == 0

    adapter_to = make_adapter(FakeTimeoutException("Command execution timed out"))
    with pytest.raises(TimeoutError, match="timed out"):
        await adapter_to.probe_external_url(
            "https://youtu.be/slow", ingestor=UnusedIngestor(), timeout_sec=15
        )
    assert adapter_to.active_sandboxes == 0
    assert len(killed) == 2


@pytest.mark.anyio
async def test_e2b_probe_external_url_auto_mode_bot_block_falls_back_to_vps() -> None:
    class FakeCommandExitException(Exception):
        def __init__(self, stderr: str) -> None:
            super().__init__(stderr)
            self.stderr = stderr
            self.stdout = ""
            self.exit_code = 1

    killed: list[str] = []

    class BotBlockCommands:
        def run(self, cmd: str, **kwargs: Any) -> SimpleNamespace:
            if cmd.startswith("mkdir -p"):
                return SimpleNamespace(exit_code=0, stdout="", stderr="")
            raise FakeCommandExitException(
                "ERROR: [youtube] abc: Sign in to confirm you're not a bot"
            )

    class BotBlockSandbox:
        def __init__(self) -> None:
            self.files = SimpleNamespace(write=lambda *_a, **_kw: None)
            self.commands = BotBlockCommands()

        def kill(self) -> None:
            killed.append("killed")

    host_calls: list[str] = []

    class HostFallbackIngestor:
        def probe_external_url(self, raw_url: str) -> dict[str, Any]:
            host_calls.append(raw_url)
            return {"title": "Host Rescued", "duration": 90.0}

    auto_adapter = E2BSandboxComputeAdapter(
        api_key="e2b_test_key",
        fetcher_execution_mode="auto",
        settings=Settings(
            _env_file=None,
            compute_backend="e2b",
            e2b_api_key="e2b_test_key",
            ytdlp_proxy="",
        ),
        sandbox_factory=BotBlockSandbox,
    )
    info = await auto_adapter.probe_external_url(
        "https://youtu.be/abc", ingestor=HostFallbackIngestor(), timeout_sec=20
    )
    assert info["title"] == "Host Rescued"
    assert host_calls == ["https://youtu.be/abc"]
    assert auto_adapter.active_sandboxes == 0
    assert len(killed) == 1

    sandbox_only_adapter = E2BSandboxComputeAdapter(
        api_key="e2b_test_key",
        fetcher_execution_mode="sandbox",
        settings=Settings(
            _env_file=None,
            compute_backend="e2b",
            e2b_api_key="e2b_test_key",
            ytdlp_proxy="",
        ),
        sandbox_factory=BotBlockSandbox,
    )
    with pytest.raises(RuntimeError, match="not a bot"):
        await sandbox_only_adapter.probe_external_url(
            "https://youtu.be/abc", ingestor=HostFallbackIngestor(), timeout_sec=20
        )
    # Still only 1 host call from the auto mode test above
    assert len(host_calls) == 1
    assert sandbox_only_adapter.active_sandboxes == 0


@pytest.mark.anyio
@pytest.mark.parametrize("entry_point", ["execute_block", "probe_external_url"])
async def test_e2b_sandbox_factory_cancellation_terminates_leaked_sandbox(
    tmp_path: Path, entry_point: str
) -> None:
    import threading

    entered = threading.Event()
    release = threading.Event()
    killed_event = threading.Event()
    killed: list[str] = []

    class FakeSandbox:
        def __init__(self) -> None:
            self.files = SimpleNamespace(write=lambda *_a, **_kw: None)
            self.commands = SimpleNamespace(
                run=lambda *_a, **_kw: SimpleNamespace(exit_code=0, stdout="", stderr="")
            )

        def kill(self) -> None:
            killed.append("killed")
            killed_event.set()

    def slow_factory() -> FakeSandbox:
        entered.set()
        assert release.wait(timeout=3.0)
        return FakeSandbox()

    adapter = E2BSandboxComputeAdapter(
        api_key="e2b_test_key",
        fetcher_execution_mode="sandbox",
        settings=Settings(
            _env_file=None,
            compute_backend="e2b",
            e2b_api_key="e2b_test_key",
            storage_backend="local",
        ),
        sandbox_factory=slow_factory,
    )

    if entry_point == "execute_block":
        reg = _build_stub_registry()
        storage = LocalStorageAdapter(tmp_path / "jobs")
        ws = JobWorkspace(tmp_path / "jobs", "job_factory_cancel")
        ws.ensure_dirs()
        ctx = BlockContext(
            job_id="job_factory_cancel",
            source_type="youtube_url",
            source_uri="https://youtu.be/cancel",
            title="Factory Cancel",
            workspace=ws,
        )
        task = asyncio.create_task(adapter.execute_block("ingestor", ctx, reg, storage))
    else:
        class UnusedIngestor:
            def probe_external_url(self, raw_url: str) -> dict[str, Any]:
                raise AssertionError(f"Host ingestor should not be called for {raw_url}")

        task = asyncio.create_task(
            adapter.probe_external_url(
                "https://youtu.be/cancel", ingestor=UnusedIngestor(), timeout_sec=15
            )
        )

    assert await asyncio.to_thread(entered.wait, 2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert adapter.active_sandboxes == 0
    release.set()
    assert await asyncio.to_thread(killed_event.wait, 2.0)
    assert killed == ["killed"]


@pytest.mark.anyio
@pytest.mark.parametrize("method", ["execute_block", "execute_media_batch"])
async def test_local_compute_adapter_retains_semaphore_until_worker_thread_exits_on_cancel(
    tmp_path: Path, method: str
) -> None:
    import threading
    from app.blocks.base import BlockAdapter
    from app.contracts.schemas import MetaArtifact

    t1_entered = threading.Event()
    t1_release = threading.Event()
    t1_exited = threading.Event()
    t2_entered = threading.Event()
    state_lock = threading.Lock()
    active_threads = 0
    peak_threads = 0

    class BlockingIngestor(BlockAdapter):
        block_name = "ingestor"
        adapter_name = "blocking_ingestor"
        description = "blocking test ingestor"
        mode = "stub"
        required_artifacts = ()
        output_artifact = "01_meta.json"

        def run(self, ctx: BlockContext) -> MetaArtifact:
            nonlocal active_threads, peak_threads
            with state_lock:
                active_threads += 1
                peak_threads = max(peak_threads, active_threads)
            try:
                if ctx.job_id == "job_local_1":
                    t1_entered.set()
                    assert t1_release.wait(timeout=3.0)
                else:
                    t2_entered.set()
                meta = MetaArtifact(
                    job_id=ctx.job_id,
                    source_type=ctx.source_type,
                    source_uri=ctx.source_uri,
                    title=ctx.title or "Local Test",
                    duration_sec=120.0,
                    ingest_mode="audio_first",
                )
                ctx.workspace.write_json_artifact("01_meta.json", meta)
                return meta
            finally:
                with state_lock:
                    active_threads -= 1
                if ctx.job_id == "job_local_1":
                    t1_exited.set()

    reg = _build_stub_registry()
    reg.register(BlockingIngestor(), activate=True)
    storage = LocalStorageAdapter(tmp_path / "jobs")
    adapter = LocalComputeAdapter(max_concurrent=1)

    def make_ctx(job_id: str) -> BlockContext:
        ws = JobWorkspace(tmp_path / "jobs", job_id)
        ws.ensure_dirs()
        return BlockContext(
            job_id=job_id,
            source_type="youtube_url",
            source_uri=f"https://youtu.be/{job_id}",
            title=job_id,
            workspace=ws,
        )

    ctx1 = make_ctx("job_local_1")
    ctx2 = make_ctx("job_local_2")

    async def run_job(ctx: BlockContext) -> None:
        if method == "execute_block":
            await adapter.execute_block("ingestor", ctx, reg, storage)
        else:
            await adapter.execute_media_batch(("ingestor",), ctx, reg, storage)

    task1 = asyncio.create_task(run_job(ctx1))
    assert await asyncio.to_thread(t1_entered.wait, 2.0)

    task2 = asyncio.create_task(run_job(ctx2))
    await asyncio.sleep(0.02)
    assert not t2_entered.is_set()

    task1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task1

    await asyncio.sleep(0.05)
    assert adapter.active_sandboxes == 1
    assert not t2_entered.is_set()

    t1_release.set()
    assert await asyncio.to_thread(t1_exited.wait, 2.0)
    await task2

    assert t2_entered.is_set()
    assert peak_threads == 1
    assert adapter.active_sandboxes == 0
    assert storage.exists("job_local_2", "01_meta.json")


@pytest.mark.anyio
async def test_e2b_cancel_job_surfaces_kill_failure_and_allows_retry(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    import logging
    import threading

    started = threading.Event()
    release = threading.Event()
    kill_attempts = 0
    reg = _build_stub_registry()
    storage = LocalStorageAdapter(tmp_path / "jobs")
    ws = JobWorkspace(tmp_path / "jobs", "job_e2b_cancel_fail")
    ws.ensure_dirs()
    ctx = BlockContext(
        job_id="job_e2b_cancel_fail",
        source_type="youtube_url",
        source_uri="https://youtu.be/cancel-fail",
        title="Cancel Fail Test",
        workspace=ws,
    )

    class FakeCommands:
        def run(self, cmd: str, **_kwargs: Any) -> SimpleNamespace:
            if cmd.startswith("mkdir -p"):
                return SimpleNamespace(exit_code=0, stdout="", stderr="")
            started.set()
            release.wait(timeout=3.0)
            return SimpleNamespace(exit_code=1, stdout="", stderr="killed")

    class FlakyKillSandbox:
        def __init__(self) -> None:
            self.files = SimpleNamespace(write=lambda *_a, **_kw: None)
            self.commands = FakeCommands()

        def kill(self) -> None:
            nonlocal kill_attempts
            kill_attempts += 1
            if kill_attempts == 1:
                raise RuntimeError("e2b api 503 during kill")
            release.set()

    adapter = E2BSandboxComputeAdapter(
        api_key="test-key",
        sandbox_factory=FlakyKillSandbox,
    )

    task = asyncio.create_task(adapter.execute_block("ingestor", ctx, reg, storage))
    assert await asyncio.to_thread(started.wait, 2.0)

    with caplog.at_level(logging.WARNING, logger="app.compute.adapter"):
        with pytest.raises(RuntimeError, match="e2b api 503 during kill"):
            adapter.cancel_job("job_e2b_cancel_fail")

    assert any("Failed to terminate E2B sandbox via kill()" in r.message for r in caplog.records)
    assert adapter.cancel_job("job_e2b_cancel_fail") is True
    assert kill_attempts == 2

    with pytest.raises(RuntimeError):
        await task
    assert adapter.cancel_job("job_e2b_cancel_fail") is False





@pytest.mark.anyio
@pytest.mark.parametrize("termination_fails", [False, True])
async def test_remote_writer_guard_is_durable_before_spawn_and_timeout_extension(
    tmp_path, termination_fails,
):
    from unittest.mock import Mock

    guards = {}
    repo = Mock()
    job_id = "guarded_remote"

    def set_guard(jid, guard_id, writer, *, lifetime_sec):
        assert jid == job_id and writer == "e2b"
        guards[guard_id] = lifetime_sec

    def clear_guard(jid, guard_id):
        assert jid == job_id
        guards.pop(guard_id)

    repo.set_erasure_guard.side_effect = set_guard
    repo.clear_erasure_guard.side_effect = clear_guard
    storage = LocalStorageAdapter(tmp_path / "jobs")
    ctx = BlockContext(
        job_id=job_id, source_type="uploaded_media", source_uri="uploads/input.mp4",
        title=None, workspace=JobWorkspace(tmp_path / "jobs", job_id),
    )

    def run(cmd, **kwargs):
        assert guards
        return SimpleNamespace(
            exit_code=0, stdout=f'{RESULT_MARKER}{{"num_clips": 20}}', stderr="",
        )

    class FakeSandbox:
        files = SimpleNamespace(write=lambda *_args: None)
        commands = SimpleNamespace(run=run)

        def __init__(self):
            assert list(guards.values()) == [60]

        def set_timeout(self, seconds):
            assert seconds > 60
            assert list(guards.values()) == [seconds]

        def kill(self):
            assert guards
            if termination_fails:
                raise RuntimeError("provider unavailable")

    adapter = E2BSandboxComputeAdapter(api_key="test-key", sandbox_factory=FakeSandbox, timeout_sec=60)
    adapter.bind_erasure_repository(repo)

    def check_guard(_name):
        assert guards

    await adapter.execute_block(
        "ingestor", ctx, _build_stub_registry(), storage, on_block_complete=check_guard
    )
    assert repo.set_erasure_guard.call_count >= 2
    assert bool(guards) is termination_fails
    assert repo.clear_erasure_guard.call_count == (0 if termination_fails else 1)


@pytest.mark.anyio
async def test_late_cancelled_sandbox_launch_retains_guard_until_kill_finishes(tmp_path):
    from threading import Event
    from unittest.mock import Mock

    entered, release, cleared = Event(), Event(), Event()
    repo = Mock()
    repo.clear_erasure_guard.side_effect = lambda *_args: cleared.set()
    job_id = "late_launch"
    ctx = BlockContext(
        job_id=job_id, source_type="uploaded_media", source_uri="uploads/input.mp4",
        title=None, workspace=JobWorkspace(tmp_path / "jobs", job_id),
    )

    def factory():
        assert repo.set_erasure_guard.call_count == 1
        entered.set()
        assert release.wait(5)
        return SimpleNamespace(kill=lambda: None)

    adapter = E2BSandboxComputeAdapter(api_key="test-key", sandbox_factory=factory)
    adapter.bind_erasure_repository(repo)
    task = asyncio.create_task(adapter.execute_block(
        "ingestor", ctx, _build_stub_registry(), LocalStorageAdapter(tmp_path / "jobs"),
    ))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        repo.clear_erasure_guard.assert_not_called()
    finally:
        release.set()
    assert await asyncio.to_thread(cleared.wait, 5)
