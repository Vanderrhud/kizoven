"""Base Lego block adapter protocol and ordered BlockRegistry."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import BaseModel

from app.tools.clipper.contracts.schemas import AdapterMode, BLOCK_ORDER, ClipOverrides, JobConfig, SourceType
from app.platform.storage.workspace import JobWorkspace


class MissingPrerequisiteError(RuntimeError):
    """Raised when a block is triggered before its required upstream artifacts exist."""


@dataclass(frozen=True)
class BlockContext:
    """Immutable context passed to a BlockAdapter during execution."""

    job_id: str
    source_type: SourceType
    source_uri: str
    title: str | None
    workspace: JobWorkspace
    min_clip_sec: float = 30.0
    max_clip_sec: float = 75.0
    job_config: JobConfig = field(default_factory=JobConfig)
    target_clip_id: str | None = None
    clip_overrides: ClipOverrides | None = None
    allow_source_cache: bool | None = None
    cancel_check: Callable[[], bool] | None = None
    # Per-clip charge keys. The empty key is reserved for the analysis charge.
    billing_keys: dict[str, str] = field(default_factory=dict)


class BlockAdapter(ABC):
    """Contract implemented by every pluggable Lego block adapter."""

    block_name: str
    adapter_name: str
    description: str
    mode: AdapterMode = "stub"
    required_artifacts: tuple[str, ...] = ()
    output_artifact: str = ""

    def check_prerequisites(self, workspace: JobWorkspace) -> None:
        """Ensure every required upstream artifact exists before execution."""
        missing = [
            name for name in self.required_artifacts if not workspace.has_artifact(name)
        ]
        if missing:
            raise MissingPrerequisiteError(
                f"Block '{self.block_name}' requires missing artifact(s): {', '.join(missing)}"
            )

    @abstractmethod
    def run(self, ctx: BlockContext) -> BaseModel:
        """Execute the block and return its validated Pydantic artifact model."""

    def to_metadata(self) -> dict[str, Any]:
        """Return serializable adapter metadata for API and Web UI."""
        return {
            "block_name": self.block_name,
            "adapter_name": self.adapter_name,
            "description": self.description,
            "mode": self.mode,
            "required_artifacts": list(self.required_artifacts),
            "output_artifact": self.output_artifact,
        }


class BlockRegistry:
    """Ordered registry of the 6 Lego blocks and their swappable adapters."""

    def __init__(self) -> None:
        self._adapters: dict[str, dict[str, BlockAdapter]] = {
            name: {} for name in BLOCK_ORDER
        }
        self._active: dict[str, str] = {}

    def register(self, adapter: BlockAdapter, *, activate: bool = True) -> None:
        """Register an adapter under its block_name and optionally set it active."""
        if adapter.block_name not in self._adapters:
            raise ValueError(f"Unknown block_name: {adapter.block_name}")
        self._adapters[adapter.block_name][adapter.adapter_name] = adapter
        if activate or adapter.block_name not in self._active:
            self._active[adapter.block_name] = adapter.adapter_name

    def get_active(self, block_name: str) -> BlockAdapter:
        """Return the currently active adapter for a given block."""
        if block_name not in self._adapters:
            raise KeyError(f"Unknown block_name: {block_name}")
        active_name = self._active.get(block_name)
        if not active_name:
            raise KeyError(f"No active adapter registered for block: {block_name}")
        return self._adapters[block_name][active_name]

    def list_blocks(self) -> list[dict[str, Any]]:
        """Return all 6 blocks in pipeline order with active & available adapters."""
        result: list[dict[str, Any]] = []
        for idx, block_name in enumerate(BLOCK_ORDER, start=1):
            active = self.get_active(block_name)
            result.append(
                {
                    "order": idx,
                    "block_name": block_name,
                    "active_adapter": active.adapter_name,
                    "mode": active.mode,
                    "description": active.description,
                    "required_artifacts": list(active.required_artifacts),
                    "output_artifact": active.output_artifact,
                    "available_adapters": [
                        {
                            "adapter_name": a.adapter_name,
                            "mode": a.mode,
                            "description": a.description,
                        }
                        for a in self._adapters[block_name].values()
                    ],
                }
            )
        return result
