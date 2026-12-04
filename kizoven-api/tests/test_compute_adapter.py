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
    build_app_code_bundle,
    create_compute_adapter,
)
from app.compute.sandbox_worker import RESULT_MARKER
from app.config import Settings
from app.contracts.schemas import BLOCK_ORDER
from app.contracts.workspace import JobWorkspace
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
    assert len(bundle) < 100 * 1024
    with tarfile.open(fileobj=BytesIO(bundle), mode="r:gz") as tar:
        names = tar.getnames()
    assert any(n.endswith("app/compute/sandbox_worker.py") for n in names)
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

