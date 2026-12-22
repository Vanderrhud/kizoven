"""Pluggable ComputeAdapter (`local` and `e2b` Sandbox with `1 Job = 1 VM Sandbox` for all 6 blocks)."""

from __future__ import annotations

import asyncio
import contextvars
import functools
import io
import json
import logging
import os
import shutil
import tarfile
import tempfile
import threading
import time
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Coroutine, Literal, TypeVar

from app.tools.clipper.blocks.base import BlockContext, BlockRegistry, MissingPrerequisiteError
from app.tools.clipper.compute.sandbox_worker import RESULT_MARKER
from app.platform.config import Settings, get_settings
from app.tools.clipper.contracts.schemas import ClipsPlanArtifact
from app.platform.storage.workspace import (
    InvalidArtifactPathError,
    JobWorkspace,
    is_private_job_path,
    validate_artifact_rel_path,
    validate_attempt_token,
)
from app.platform.storage.adapter import R2StorageAdapter, StorageAdapter

if TYPE_CHECKING:
    from app.tools.clipper.db import JobRepository

T = TypeVar("T")


async def drain_on_cancel(work: Coroutine[Any, Any, T]) -> T:
    """Keep the caller's activity registered until shielded work actually exits."""
    task = asyncio.create_task(work)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not task.cancelled():
            task.exception()
        raise

# Blocks that process downstream media batches on resume
SANDBOX_MEDIA_BATCH_BLOCKS: tuple[str, ...] = ("clip_fetcher", "reframer", "renderer")
APP_ROOT_DIR = Path(__file__).resolve().parents[3]
SANDBOX_APP_DIR = "/tmp/autoclipper"
SANDBOX_BUNDLE_PATH = "/tmp/autoclipper_app.tar.gz"
SANDBOX_COOKIES_PATH = "/tmp/autoclipper/cookies.txt"

logger = logging.getLogger(__name__)


class ComputeConfigurationError(RuntimeError):
    """Raised when `e2b` compute mode is enabled without required E2B_API_KEY."""


def build_app_code_bundle(app_dir: Path | None = None) -> bytes:
    """Create a compact in-memory gzipped tarball of `app/` excluding caches, templates, and ONNX models."""
    root = (app_dir or APP_ROOT_DIR).resolve()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            rel_parts = path.relative_to(root).parts
            if "__pycache__" in rel_parts or "e2b_template" in rel_parts:
                continue
            if path.suffix in (".pyc", ".pyo", ".onnx", ".ttf"):
                continue
            tar.add(path, arcname=str(Path("app") / path.relative_to(root)))
    return buf.getvalue()


def _is_external_url_source(source_type: str) -> bool:
    return source_type in ("youtube_url", "external_url")


def _is_ytdlp_bot_block(err_msg: str) -> bool:
    low = (err_msg or "").replace("\u2019", "'").replace("\u2018", "'").lower()
    return any(
        needle in low
        for needle in (
            "sign in to confirm you're not a bot",
            "confirm you're not a bot",
            "http error 403",
            "403: forbidden",
            "cookies-from-browser",
            "requested format is not available",
        )
    )


def _parse_worker_result(stdout: str) -> dict[str, Any] | None:
    for line in reversed((stdout or "").splitlines()):
        if line.startswith(RESULT_MARKER):
            try:
                parsed = json.loads(line[len(RESULT_MARKER) :])
                return parsed if isinstance(parsed, dict) else None
            except Exception:
                return None
    return None


def _sync_workspace_artifacts_to_storage(
    ctx: BlockContext, storage: StorageAdapter, *, skip_files: set[str] | None = None
) -> list[str]:
    """Ensure newly written workspace artifacts are synced to StorageAdapter."""
    synced: list[str] = []
    skipped = skip_files or set()
    for rel in sorted(ctx.workspace.list_artifacts(), key=lambda rel: (rel.endswith(".json"), rel)):
        if rel.startswith("_raw_audio.") or rel in skipped:
            continue
        local_file = ctx.workspace.resolve_artifact_path(rel)
        if local_file.is_file():
            storage.save_file(ctx.job_id, rel, local_file)
            synced.append(rel)
    return synced


def _check_storage_prerequisites(
    job_id: str,
    required_artifacts: tuple[str, ...],
    storage: StorageAdapter,
    workspace: JobWorkspace | None = None,
) -> None:
    missing: list[str] = []
    for name in required_artifacts:
        has_in_storage = storage.exists(job_id, name)
        has_in_ws = workspace.has_artifact(name) if workspace is not None and storage.backend_name == "local" else False
        if not (has_in_storage or has_in_ws):
            missing.append(name)
    if missing:
        raise MissingPrerequisiteError(
            f"Missing required upstream artifact(s): {', '.join(missing)}"
        )


class ComputeAdapter(ABC):
    """Abstract execution engine for single blocks and multi-block pipeline batches."""

    backend_name: str

    _erasure_repo: JobRepository | None = None

    def bind_erasure_repository(self, repo: JobRepository) -> None:
        self._erasure_repo = repo

    def _begin_writer(self, job_id: str, *, lifetime_sec: int | None = None) -> str:
        guard_id = uuid.uuid4().hex
        if self._erasure_repo is not None:
            self._erasure_repo.set_erasure_guard(
                job_id, guard_id, self.backend_name, lifetime_sec=lifetime_sec
            )
        return guard_id

    def _finish_writer(self, job_id: str, guard_id: str) -> None:
        if self._erasure_repo is not None:
            try:
                self._erasure_repo.clear_erasure_guard(job_id, guard_id)
            except Exception:
                logger.error("Could not release writer erasure guard, job_id=%s", job_id)

    @property
    @abstractmethod
    def active_sandboxes(self) -> int:
        """Return the number of currently active cloud sandboxes."""

    @property
    @abstractmethod
    def max_sandboxes(self) -> int:
        """Return the configured maximum concurrent sandboxes."""

    @abstractmethod
    async def execute_block(
        self,
        block_name: str,
        ctx: BlockContext,
        registry: BlockRegistry,
        storage: StorageAdapter,
        on_block_start: Callable[[str], None] | None = None,
        on_block_complete: Callable[[str], None] | None = None,
    ) -> None:
        """Execute a single Lego block either on the VPS or inside an E2B sandbox."""

    @abstractmethod
    async def execute_media_batch(
        self,
        block_names: tuple[str, ...],
        ctx: BlockContext,
        registry: BlockRegistry,
        storage: StorageAdapter,
        on_block_start: Callable[[str], None] | None = None,
        on_block_complete: Callable[[str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        """Execute a sequence of blocks inside one unified compute session."""

    def cancel_job(self, job_id: str) -> bool:
        """Immediately terminate any active compute sandbox for `job_id` if supported."""
        del job_id
        return False

    async def probe_external_url(
        self,
        raw_url: str,
        *,
        ingestor: Any,
        timeout_sec: int | None = None,
    ) -> dict[str, Any]:
        """Probe external URL metadata using the active compute backend."""
        del timeout_sec
        return await asyncio.to_thread(ingestor.probe_external_url, raw_url)


class LocalComputeAdapter(ComputeAdapter):
    """Runs all blocks locally in threads on the host machine."""

    backend_name = "local"

    def __init__(self, max_concurrent: int = 1) -> None:
        self._max = max(1, max_concurrent)
        self._sem = asyncio.Semaphore(self._max)
        self._active = 0

    @property
    def active_sandboxes(self) -> int:
        return self._active

    @property
    def max_sandboxes(self) -> int:
        return self._max

    def _make_slot_releaser(self, job_id: str, guard_id: str) -> Callable[[], None]:
        released = False

        def _release_slot() -> None:
            nonlocal released
            if not released:
                released = True
                self._finish_writer(job_id, guard_id)
                self._active -= 1
                self._sem.release()

        return _release_slot

    @staticmethod
    async def _run_in_thread_retaining_slot(
        func: Callable[..., Any],
        *args: Any,
        on_deferred_release: Callable[[], None],
    ) -> Any:
        loop = asyncio.get_running_loop()
        ctx = contextvars.copy_context()
        call = functools.partial(ctx.run, func, *args)
        fut = loop.run_in_executor(None, call)
        try:
            return await asyncio.shield(fut)
        except asyncio.CancelledError:
            def _release_on_exit(done_fut: asyncio.Future[Any]) -> None:
                if not done_fut.cancelled():
                    try:
                        done_fut.exception()
                    except Exception:
                        pass
                on_deferred_release()

            fut.add_done_callback(_release_on_exit)
            raise

    async def execute_block(
        self,
        block_name: str,
        ctx: BlockContext,
        registry: BlockRegistry,
        storage: StorageAdapter,
        on_block_start: Callable[[str], None] | None = None,
        on_block_complete: Callable[[str], None] | None = None,
    ) -> None:
        adapter = registry.get_active(block_name)
        _check_storage_prerequisites(
            ctx.job_id, adapter.required_artifacts, storage, ctx.workspace
        )
        if on_block_start:
            on_block_start(block_name)
        await self._sem.acquire()
        try:
            guard_id = self._begin_writer(ctx.job_id)
        except BaseException:
            self._sem.release()
            raise
        self._active += 1
        release_slot = self._make_slot_releaser(ctx.job_id, guard_id)
        deferred_release = False
        try:
            try:
                await self._run_in_thread_retaining_slot(
                    adapter.run, ctx, on_deferred_release=release_slot
                )
            except asyncio.CancelledError:
                deferred_release = True
                raise
            _sync_workspace_artifacts_to_storage(ctx, storage)
        finally:
            if not deferred_release:
                release_slot()
        if on_block_complete:
            on_block_complete(block_name)

    async def execute_media_batch(
        self,
        block_names: tuple[str, ...],
        ctx: BlockContext,
        registry: BlockRegistry,
        storage: StorageAdapter,
        on_block_start: Callable[[str], None] | None = None,
        on_block_complete: Callable[[str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        await self._sem.acquire()
        try:
            guard_id = self._begin_writer(ctx.job_id)
        except BaseException:
            self._sem.release()
            raise
        self._active += 1
        release_slot = self._make_slot_releaser(ctx.job_id, guard_id)
        deferred_release = False
        try:
            for block_name in block_names:
                if cancel_check and cancel_check():
                    raise RuntimeError(f"Job {ctx.job_id} was cancelled")
                adapter = registry.get_active(block_name)
                _check_storage_prerequisites(
                    ctx.job_id, adapter.required_artifacts, storage, ctx.workspace
                )
                if on_block_start:
                    on_block_start(block_name)
                try:
                    await self._run_in_thread_retaining_slot(
                        adapter.run, ctx, on_deferred_release=release_slot
                    )
                except asyncio.CancelledError:
                    deferred_release = True
                    raise
                _sync_workspace_artifacts_to_storage(ctx, storage)
                if on_block_complete:
                    on_block_complete(block_name)
        finally:
            if not deferred_release:
                release_slot()


class E2BSandboxComputeAdapter(ComputeAdapter):
    """Real E2B Cloud Sandbox compute adapter (`1 Job = 1 VM Sandbox` for all 6 blocks).

    - Injects the latest `app/` Python bundle (< 50 KB) into `/tmp/autoclipper` on sandbox start.
    - Runs all requested blocks sequentially inside `/tmp/workspace/<job_id>/` via `sbx.commands.run(...)`.
    - Supports `FETCHER_EXECUTION_MODE` (`auto` | `sandbox` | `vps`) ephemeral `/tmp` VPS fallback
      when external URL `yt-dlp` acquisition hits a datacenter bot block without a paid proxy.
    """

    backend_name = "e2b"

    def __init__(
        self,
        *,
        api_key: str,
        template_id: str = "auto-clipper-worker",
        timeout_sec: int = 900,
        max_active_sandboxes: int = 18,
        fetcher_execution_mode: Literal["auto", "sandbox", "vps"] = "auto",
        settings: Settings | None = None,
        sandbox_factory: Callable[..., Any] | None = None,
    ) -> None:
        if not str(api_key or "").strip() and sandbox_factory is None:
            raise ComputeConfigurationError(
                "E2BSandboxComputeAdapter requires a non-empty E2B_API_KEY"
            )
        self.api_key = api_key.strip()
        self.template_id = (template_id or "auto-clipper-worker").strip()
        self.timeout_sec = max(60, int(timeout_sec))
        self._max = max(1, int(max_active_sandboxes))
        self.fetcher_execution_mode = fetcher_execution_mode
        self._settings = settings
        self._sem = asyncio.Semaphore(self._max)
        self._active = 0
        self._sandbox_lock = threading.Lock()
        self._vps_fetch_lock = threading.Lock()
        self._running_sandboxes: dict[str, Any] = {}
        self._sandbox_factory = sandbox_factory or self._default_sandbox_factory

    def _get_cfg(self) -> Settings:
        return self._settings or get_settings()

    def _default_sandbox_factory(self) -> Any:
        from e2b import Sandbox

        if hasattr(Sandbox, "create"):
            return Sandbox.create(
                template=self.template_id,
                api_key=self.api_key,
                timeout=self.timeout_sec,
            )
        return Sandbox(
            template=self.template_id,
            api_key=self.api_key,
            timeout=self.timeout_sec,
        )

    @property
    def active_sandboxes(self) -> int:
        return self._active

    @property
    def max_sandboxes(self) -> int:
        return self._max

    @staticmethod
    def _terminate_sandbox(sbx: Any, *, raise_on_error: bool = False) -> bool:
        kill = getattr(sbx, "kill", None)
        if not callable(kill):
            return False
        try:
            kill()  # E2B also reports an already absent sandbox via a successful API response.
            return True
        except Exception:
            logger.warning("Failed to terminate E2B sandbox via kill()")
            if raise_on_error:
                raise
            return False

    async def _spawn_sandbox(self, on_late_termination: Callable[[], None] | None = None) -> Any:
        """Spawn a sandbox while ensuring cancellation never leaks a late-created VM."""
        loop = asyncio.get_running_loop()
        state_lock = threading.Lock()
        cancelled = False
        created_sbx: Any | None = None

        def _create() -> Any:
            nonlocal created_sbx
            sbx = self._sandbox_factory()
            with state_lock:
                if cancelled:
                    should_terminate = sbx is not None
                else:
                    created_sbx = sbx
                    should_terminate = False
            if should_terminate:
                if self._terminate_sandbox(sbx) and on_late_termination is not None:
                    on_late_termination()
                return None
            return sbx

        fut = loop.run_in_executor(None, _create)
        try:
            return await asyncio.shield(fut)
        except asyncio.CancelledError:
            sbx_to_terminate: Any | None = None
            with state_lock:
                cancelled = True
                if created_sbx is not None:
                    sbx_to_terminate = created_sbx
                    created_sbx = None
            if sbx_to_terminate is not None:
                try:
                    def terminate() -> None:
                        if self._terminate_sandbox(sbx_to_terminate) and on_late_termination is not None:
                            on_late_termination()

                    await asyncio.shield(loop.run_in_executor(None, terminate))
                except asyncio.CancelledError:
                    pass

            def _consume_exception(done_fut: asyncio.Future[Any]) -> None:
                if not done_fut.cancelled():
                    try:
                        done_fut.exception()
                    except Exception:
                        pass

            fut.add_done_callback(_consume_exception)
            raise

    def _prepare_sandbox_code(self, sbx: Any, cfg: Settings) -> None:
        bundle = build_app_code_bundle()
        sbx.files.write(SANDBOX_BUNDLE_PATH, bundle)
        res = sbx.commands.run(
            f"mkdir -p {SANDBOX_APP_DIR} && tar -xzf {SANDBOX_BUNDLE_PATH} -C {SANDBOX_APP_DIR}",
            timeout=60,
        )
        if getattr(res, "exit_code", 0) != 0:
            raise RuntimeError(
                f"Failed to extract app bundle inside E2B sandbox: {getattr(res, 'stderr', '')}"
            )
        if cfg.ytdlp_cookies_path and Path(cfg.ytdlp_cookies_path).is_file():
            sbx.files.write(
                SANDBOX_COOKIES_PATH, Path(cfg.ytdlp_cookies_path).read_bytes()
            )

    def _build_sandbox_envs(
        self, ctx: BlockContext, cfg: Settings, storage: StorageAdapter
    ) -> dict[str, str]:
        envs: dict[str, str] = {
            "PYTHONPATH": SANDBOX_APP_DIR,
            "STORAGE_BACKEND": storage.backend_name,
            "R2_ACCOUNT_ID": cfg.r2_account_id,
            "R2_ACCESS_KEY_ID": cfg.r2_access_key_id,
            "R2_SECRET_ACCESS_KEY": cfg.r2_secret_access_key,
            "R2_BUCKET_NAME": cfg.r2_bucket_name,
            "R2_ENDPOINT_URL": cfg.r2_endpoint_url,
            "DEEPGRAM_API_KEY": cfg.deepgram_api_key,
            "GEMINI_API_KEY": cfg.gemini_api_key,
            "GEMINI_LLM_MODEL": cfg.gemini_llm_model,
            "CURATOR_LLM_CHAIN": cfg.curator_llm_chain,
            "CURATOR_ATTEMPT_TIMEOUT_SEC": str(cfg.curator_attempt_timeout_sec),
            "CURATOR_RETRIES_PER_TARGET": str(cfg.curator_retries_per_target),
            "CURATOR_TIMEOUT_SEC": str(cfg.curator_timeout_sec),
            "OPENAI_COMPAT_API_KEY": cfg.openai_compat_api_key,
            "OPENAI_COMPAT_BASE_URL": cfg.openai_compat_base_url,
            "OPENAI_COMPAT_MODEL": cfg.openai_compat_model,
            "YTDLP_PROXY": cfg.ytdlp_proxy,
            "RENDERER_THREADS": "4",
            "RENDERER_OUTPUT_WIDTH": str(cfg.renderer_output_width),
            "RENDERER_OUTPUT_HEIGHT": str(cfg.renderer_output_height),
            "RENDERER_CRF": str(cfg.renderer_crf),
            "RENDERER_PRESET": cfg.renderer_preset,
            "RENDERER_WORDS_PER_CAPTION": str(cfg.renderer_words_per_caption),
            "CLIP_BUFFER_SEC": str(cfg.clip_buffer_sec),
            "CLIP_MAX_HEIGHT": str(cfg.clip_max_height),
            "MAX_SOURCE_DURATION_SEC": str(cfg.max_source_duration_sec),
            "AUTOCLIPPER_SOURCE_TYPE": ctx.source_type,
            "AUTOCLIPPER_SOURCE_URI": ctx.source_uri,
            "AUTOCLIPPER_TITLE": ctx.title or "",
            "AUTOCLIPPER_MIN_CLIP_SEC": str(ctx.min_clip_sec),
            "AUTOCLIPPER_MAX_CLIP_SEC": str(ctx.max_clip_sec),
            "AUTOCLIPPER_JOB_CONFIG_JSON": ctx.job_config.model_dump_json(),
            "AUTOCLIPPER_ALLOW_SOURCE_CACHE": "1",
        }
        if ctx.billing_keys:
            envs["AUTOCLIPPER_BILLING_KEYS_JSON"] = json.dumps(ctx.billing_keys)
        if ctx.target_clip_id:
            envs["AUTOCLIPPER_TARGET_CLIP_ID"] = ctx.target_clip_id
        if ctx.clip_overrides is not None:
            envs["AUTOCLIPPER_CLIP_OVERRIDES_JSON"] = ctx.clip_overrides.model_dump_json()
        if cfg.ytdlp_cookies_path and Path(cfg.ytdlp_cookies_path).is_file():
            envs["YTDLP_COOKIES_PATH"] = SANDBOX_COOKIES_PATH
        return {k: v for k, v in envs.items() if v is not None}

    def _build_probe_envs(
        self,
        raw_url: str,
        cfg: Settings,
        *,
        timeout_sec: int | None = None,
    ) -> dict[str, str]:
        effective_timeout = max(
            1, int(timeout_sec if timeout_sec is not None else cfg.probe_timeout_sec)
        )
        envs: dict[str, str] = {
            "PYTHONPATH": SANDBOX_APP_DIR,
            "AUTOCLIPPER_PROBE_URL": raw_url,
            "YTDLP_PROXY": cfg.ytdlp_proxy,
            "PROBE_TIMEOUT_SEC": str(effective_timeout),
            "MIN_SOURCE_DURATION_SEC": str(cfg.min_source_duration_sec),
            "MAX_SOURCE_DURATION_SEC": str(cfg.max_source_duration_sec),
        }
        if cfg.ytdlp_cookies_path and Path(cfg.ytdlp_cookies_path).is_file():
            envs["YTDLP_COOKIES_PATH"] = SANDBOX_COOKIES_PATH
        return {k: v for k, v in envs.items() if v is not None}

    @staticmethod
    def _format_sandbox_error_detail(exc: Exception) -> str:
        stderr = str(getattr(exc, "stderr", "") or "").strip()
        stdout = str(getattr(exc, "stdout", "") or "").strip()
        detail = stderr or stdout or str(exc).strip()
        return detail[-600:] if len(detail) > 600 else detail

    @staticmethod
    def _is_timeout_error(exc: Exception | None, detail: str) -> bool:
        if exc is not None and (
            isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower()
        ):
            return True
        low = detail.lower()
        return "timed out" in low or "timeoutexpired" in low

    def _run_probe_inside_sandbox(
        self,
        sbx: Any,
        raw_url: str,
        cfg: Settings,
        *,
        timeout_sec: int | None = None,
    ) -> dict[str, Any]:
        effective_timeout = max(
            1, int(timeout_sec if timeout_sec is not None else cfg.probe_timeout_sec)
        )
        envs = self._build_probe_envs(raw_url, cfg, timeout_sec=effective_timeout)
        cmd = "python3 -m app.tools.clipper.compute.sandbox_worker --probe"
        try:
            res = sbx.commands.run(
                cmd,
                cwd=SANDBOX_APP_DIR,
                envs=envs,
                timeout=float(effective_timeout + 20),
            )
        except Exception as exc:
            err_detail = self._format_sandbox_error_detail(exc)
            if self._is_timeout_error(exc, err_detail):
                raise TimeoutError(
                    f"Sandbox probe timed out after {effective_timeout}s: {err_detail}"
                ) from exc
            raise RuntimeError(f"Sandbox probe failed: {err_detail}") from exc

        stdout = getattr(res, "stdout", "") or ""
        stderr = getattr(res, "stderr", "") or ""
        exit_code = int(getattr(res, "exit_code", 0))
        if exit_code != 0:
            err_detail = (stderr or stdout).strip()[-600:]
            if self._is_timeout_error(None, err_detail):
                raise TimeoutError(
                    f"Sandbox probe timed out after {effective_timeout}s: {err_detail}"
                )
            raise RuntimeError(f"Sandbox probe failed (exit {exit_code}): {err_detail}")

        parsed = _parse_worker_result(stdout)
        if parsed is None:
            raise RuntimeError("Sandbox probe returned no structured result")
        return parsed

    async def probe_external_url(
        self,
        raw_url: str,
        *,
        ingestor: Any,
        timeout_sec: int | None = None,
    ) -> dict[str, Any]:
        """Probe external URL metadata inside an ephemeral E2B sandbox with mode/fallback support."""
        cfg = self._get_cfg()
        if self.fetcher_execution_mode == "vps":
            return await asyncio.to_thread(ingestor.probe_external_url, raw_url)

        effective_timeout = max(
            1, int(timeout_sec if timeout_sec is not None else cfg.probe_timeout_sec)
        )
        try:
            async with self._sem:
                self._active += 1
                sbx: Any | None = None
                try:
                    sbx = await self._spawn_sandbox()
                    if hasattr(sbx, "set_timeout"):
                        desired_sbx_timeout = min(
                            self.timeout_sec, max(90, effective_timeout + 60)
                        )
                        try:
                            await asyncio.to_thread(sbx.set_timeout, desired_sbx_timeout)
                        except Exception:
                            pass
                    await asyncio.to_thread(self._prepare_sandbox_code, sbx, cfg)
                    return await asyncio.to_thread(
                        self._run_probe_inside_sandbox,
                        sbx,
                        raw_url,
                        cfg,
                        timeout_sec=effective_timeout,
                    )
                finally:
                    try:
                        if sbx is not None:
                            await asyncio.shield(
                                asyncio.to_thread(self._terminate_sandbox, sbx)
                            )
                    finally:
                        self._active -= 1
        except Exception as exc:
            err_detail = self._format_sandbox_error_detail(exc)
            if (
                self.fetcher_execution_mode == "auto"
                and not cfg.ytdlp_proxy.strip()
                and _is_ytdlp_bot_block(err_detail)
            ):
                return await asyncio.to_thread(ingestor.probe_external_url, raw_url)
            if isinstance(exc, (RuntimeError, TimeoutError, ValueError)):
                raise
            if self._is_timeout_error(exc, err_detail):
                raise TimeoutError(
                    f"Sandbox probe timed out after {effective_timeout}s: {err_detail}"
                ) from exc
            raise RuntimeError(f"Sandbox probe failed: {err_detail}") from exc

    def _extend_sandbox_timeout(self, sbx: Any, num_clips: int, job_id: str, guard_id: str) -> int:
        if num_clips <= 0:
            return self.timeout_sec
        desired = max(self.timeout_sec, 300 + int(num_clips) * 45)
        if not hasattr(sbx, "set_timeout"):
            return desired
        if self._erasure_repo is not None:
            self._erasure_repo.set_erasure_guard(job_id, guard_id, self.backend_name, lifetime_sec=desired)
        try:
            sbx.set_timeout(desired)
        except Exception:
            capped = min(desired, 3600)
            try:
                sbx.set_timeout(capped)
                return max(self.timeout_sec, capped)
            except Exception:
                return self.timeout_sec
        if self._erasure_repo is not None:
            self._erasure_repo.confirm_writer_timeout(job_id, guard_id)
        return desired

    def _run_ephemeral_vps_fetch(
        self,
        block_name: str,
        ctx: BlockContext,
        registry: BlockRegistry,
        storage: StorageAdapter,
    ) -> list[str]:
        """Borrow clean VPS IP via an ephemeral `/tmp` dir (max 1 concurrent, no full-source cache)."""
        adapter = registry.get_active(block_name)
        with self._vps_fetch_lock:
            ctx.workspace.job_dir.mkdir(parents=True, exist_ok=True)
            tmp_root = Path(tempfile.mkdtemp(prefix=".tmp_vps_fetch_", dir=ctx.workspace.job_dir))
            try:
                tmp_ws = JobWorkspace(tmp_root, ctx.job_id)
                tmp_ws.ensure_dirs()
                fetched_inputs: set[str] = set()
                for req in adapter.required_artifacts:
                    if storage.exists(ctx.job_id, req):
                        storage.fetch_file(ctx.job_id, req, tmp_ws.resolve_artifact_path(req))
                        fetched_inputs.add(req)
                if (
                    block_name == "clip_fetcher"
                    and ctx.target_clip_id
                    and storage.exists(ctx.job_id, "04_clips_raw.json")
                ):
                    storage.fetch_file(
                        ctx.job_id, "04_clips_raw.json", tmp_ws.resolve_artifact_path("04_clips_raw.json")
                    )

                tmp_ctx = BlockContext(
                    job_id=ctx.job_id,
                    source_type=ctx.source_type,
                    source_uri=ctx.source_uri,
                    title=ctx.title,
                    workspace=tmp_ws,
                    min_clip_sec=ctx.min_clip_sec,
                    max_clip_sec=ctx.max_clip_sec,
                    job_config=ctx.job_config,
                    target_clip_id=ctx.target_clip_id,
                    clip_overrides=ctx.clip_overrides,
                    allow_source_cache=False,
                    cancel_check=ctx.cancel_check,
                )
                adapter.run(tmp_ctx)
                synced = _sync_workspace_artifacts_to_storage(tmp_ctx, storage, skip_files=fetched_inputs)
                if isinstance(storage, R2StorageAdapter):
                    storage.update_artifact_cache(ctx.job_id, synced)
                return synced
            finally:
                shutil.rmtree(tmp_root, ignore_errors=True)

    def _run_block_inside_sandbox(
        self,
        sbx: Any,
        block_name: str,
        ctx: BlockContext,
        cfg: Settings,
        storage: StorageAdapter,
        *,
        command_timeout_sec: int | None = None,
    ) -> dict[str, Any]:
        envs = self._build_sandbox_envs(ctx, cfg, storage)
        attempt_token = getattr(ctx, "attempt_token", None) or os.environ.get(
            "AUTOCLIPPER_ATTEMPT_TOKEN", ""
        ).strip()
        if attempt_token:
            envs["AUTOCLIPPER_ATTEMPT_TOKEN"] = validate_attempt_token(attempt_token)
        block_timeout = float(max(self.timeout_sec, int(command_timeout_sec or self.timeout_sec), 600))
        cmd = (
            f"python3 -m app.tools.clipper.compute.sandbox_worker "
            f"--job-id {ctx.job_id} --block {block_name}"
        )
        res = sbx.commands.run(
            cmd,
            cwd=SANDBOX_APP_DIR,
            envs=envs,
            timeout=block_timeout,
        )
        stdout = getattr(res, "stdout", "") or ""
        stderr = getattr(res, "stderr", "") or ""
        exit_code = int(getattr(res, "exit_code", 0))
        if exit_code != 0:
            err_detail = (stderr or stdout).strip()
            raise RuntimeError(
                f"E2B sandbox block '{block_name}' failed (exit {exit_code}): {err_detail[-600:]}"
            )
        parsed = _parse_worker_result(stdout) or {}
        published = parsed.get("published_artifacts")
        if published is None:
            published = parsed.get("artifacts")
        if (
            isinstance(storage, R2StorageAdapter)
            and not parsed.get("staged")
            and isinstance(published, list)
        ):
            public_paths = []
            for path in published:
                if not isinstance(path, str):
                    continue
                try:
                    rel = validate_artifact_rel_path(path)
                except InvalidArtifactPathError:
                    continue
                if not is_private_job_path(rel):
                    public_paths.append(rel)
            if public_paths:
                storage.update_artifact_cache(ctx.job_id, public_paths)
        return parsed

    async def execute_block(
        self,
        block_name: str,
        ctx: BlockContext,
        registry: BlockRegistry,
        storage: StorageAdapter,
        on_block_start: Callable[[str], None] | None = None,
        on_block_complete: Callable[[str], None] | None = None,
    ) -> None:
        await self.execute_media_batch(
            (block_name,),
            ctx=ctx,
            registry=registry,
            storage=storage,
            on_block_start=on_block_start,
            on_block_complete=on_block_complete,
        )

    def cancel_job(self, job_id: str) -> bool:
        """Immediately terminate an active E2B sandbox belonging to `job_id`."""
        with self._sandbox_lock:
            sbx = self._running_sandboxes.get(job_id)
        if sbx is None:
            return False
        terminated = self._terminate_sandbox(sbx, raise_on_error=True)
        if terminated:
            with self._sandbox_lock:
                if self._running_sandboxes.get(job_id) is sbx:
                    self._running_sandboxes.pop(job_id, None)
        return terminated

    async def execute_media_batch(
        self,
        block_names: tuple[str, ...],
        ctx: BlockContext,
        registry: BlockRegistry,
        storage: StorageAdapter,
        on_block_start: Callable[[str], None] | None = None,
        on_block_complete: Callable[[str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        cfg = self._get_cfg()
        async with self._sem:
            guard_id = self._begin_writer(ctx.job_id, lifetime_sec=self.timeout_sec)
            self._active += 1
            sbx: Any | None = None
            spawn_attempted = False
            uncertain_publication = False

            async def run_writer(func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
                nonlocal uncertain_publication
                repo = self._erasure_repo
                if repo is not None:
                    repo.set_writer_publication_pending(ctx.job_id, guard_id, True)
                try:
                    return await drain_on_cancel(asyncio.to_thread(func, *args, **kwargs))
                except asyncio.CancelledError:
                    uncertain_publication = True
                    raise
                except Exception:
                    # A failed R2 writer may have submitted a PUT without receiving its reply.
                    uncertain_publication |= storage.backend_name == "r2"
                    raise
                finally:
                    if repo is not None and not uncertain_publication:
                        repo.set_writer_publication_pending(ctx.job_id, guard_id, False)

            def finish_writer() -> None:
                self._finish_writer(ctx.job_id, guard_id)

            try:
                # Only spawn E2B VM if at least one block will execute inside E2B
                needs_sandbox = any(
                    not (
                        self.fetcher_execution_mode == "vps"
                        and b in ("ingestor", "clip_fetcher")
                        and _is_external_url_source(ctx.source_type)
                    )
                    for b in block_names
                )
                if needs_sandbox:
                    spawn_attempted = True
                    sbx = await self._spawn_sandbox(finish_writer)
                    with self._sandbox_lock:
                        self._running_sandboxes[ctx.job_id] = sbx
                    if self._erasure_repo is not None:
                        self._erasure_repo.confirm_writer_timeout(ctx.job_id, guard_id)
                    await drain_on_cancel(asyncio.to_thread(self._prepare_sandbox_code, sbx, cfg))

                current_timeout_sec = self.timeout_sec
                for block_name in block_names:
                    if cancel_check and cancel_check():
                        raise RuntimeError(f"Job {ctx.job_id} was cancelled")

                    adapter = registry.get_active(block_name)
                    _check_storage_prerequisites(
                        ctx.job_id, adapter.required_artifacts, storage, ctx.workspace
                    )
                    if on_block_start:
                        on_block_start(block_name)

                    is_ext_fetch = (
                        block_name in ("ingestor", "clip_fetcher")
                        and _is_external_url_source(ctx.source_type)
                    )

                    if is_ext_fetch and self.fetcher_execution_mode == "vps":
                        await run_writer(
                            self._run_ephemeral_vps_fetch,
                            block_name,
                            ctx,
                            registry,
                            storage,
                        )
                    else:
                        assert sbx is not None
                        try:
                            parsed = await run_writer(
                                self._run_block_inside_sandbox,
                                sbx,
                                block_name,
                                ctx,
                                cfg,
                                storage,
                                command_timeout_sec=current_timeout_sec,
                            )
                            num_clips = int(parsed.get("num_clips") or 0)
                            if num_clips > 0:
                                current_timeout_sec = max(
                                    current_timeout_sec,
                                    await drain_on_cancel(asyncio.to_thread(
                                        self._extend_sandbox_timeout, sbx, num_clips, ctx.job_id, guard_id
                                    )),
                                )
                        except Exception as exc:
                            if cancel_check and cancel_check():
                                raise RuntimeError(f"Job {ctx.job_id} was cancelled") from exc
                            if (
                                is_ext_fetch
                                and self.fetcher_execution_mode == "auto"
                                and not cfg.ytdlp_proxy.strip()
                                and _is_ytdlp_bot_block(str(exc))
                            ):
                                await run_writer(
                                    self._run_ephemeral_vps_fetch,
                                    block_name,
                                    ctx,
                                    registry,
                                    storage,
                                )
                            else:
                                raise

                    # If clip_fetcher just ran and 03_clips_plan.json exists, scale sandbox & command timeout
                    if block_name == "clip_fetcher" and sbx is not None and storage.exists(ctx.job_id, "03_clips_plan.json"):
                        try:
                            plan_raw = storage.read_json(ctx.job_id, "03_clips_plan.json")
                            plan = ClipsPlanArtifact.model_validate(plan_raw)
                            primary_count = int(plan.target_max_clips or len(plan.clips))
                            current_timeout_sec = max(
                                current_timeout_sec,
                                await drain_on_cancel(asyncio.to_thread(
                                    self._extend_sandbox_timeout, sbx, primary_count, ctx.job_id, guard_id
                                )),
                            )
                        except Exception:
                            pass

                    if on_block_complete:
                        on_block_complete(block_name)
            finally:
                try:
                    with self._sandbox_lock:
                        if sbx is None or self._running_sandboxes.get(ctx.job_id) is sbx:
                            self._running_sandboxes.pop(ctx.job_id, None)
                    if sbx is not None:
                        def terminate() -> None:
                            if self._terminate_sandbox(sbx) and not uncertain_publication:
                                finish_writer()
                            else:
                                logger.warning("Remote writer erasure guard retained, job_id=%s", ctx.job_id)

                        await drain_on_cancel(asyncio.to_thread(terminate))
                    elif not spawn_attempted and not uncertain_publication:
                        finish_writer()
                    else:
                        logger.warning("Writer erasure guard retained, job_id=%s", ctx.job_id)
                finally:
                    self._active -= 1


def create_compute_adapter(settings: Settings | None = None) -> ComputeAdapter:
    """Construct the active ComputeAdapter (`local` or `e2b`) from settings."""
    cfg = settings or get_settings()
    if cfg.compute_backend == "e2b":
        return E2BSandboxComputeAdapter(
            api_key=cfg.e2b_api_key,
            template_id=cfg.e2b_template_id,
            timeout_sec=cfg.e2b_sandbox_timeout_sec,
            max_active_sandboxes=cfg.max_active_sandboxes,
            fetcher_execution_mode=cfg.fetcher_execution_mode,
            settings=cfg,
        )
    return LocalComputeAdapter(max_concurrent=1)
