"""Safe per-job filesystem workspace and atomic JSON artifact I/O."""

import os
import re
import shutil
import stat
import tempfile
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

JOB_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]+$")
UPLOAD_STAGING_PREFIX = "uploads/.staging"
T = TypeVar("T", bound=BaseModel)


class InvalidJobIdError(ValueError):
    """Raised when a job_id violates safe filename characters."""


class InvalidArtifactPathError(ValueError):
    """Raised when an artifact path attempts traversal or escapes the job directory."""


def validate_job_id(job_id: str) -> str:
    """Ensure job_id contains only safe alphanumeric, underscore, or hyphen characters."""
    if not job_id or not JOB_ID_PATTERN.fullmatch(job_id):
        raise InvalidJobIdError(
            f"Invalid job_id '{job_id}': must match ^[a-zA-Z0-9_-]+$"
        )
    return job_id


def validate_attempt_token(attempt_token: str) -> str:
    """Ensure attempt_token contains only safe alphanumeric, underscore, or hyphen characters."""
    if not attempt_token or not JOB_ID_PATTERN.fullmatch(attempt_token):
        raise InvalidArtifactPathError(
            f"Invalid attempt_token '{attempt_token}': must match ^[a-zA-Z0-9_-]+$"
        )
    return attempt_token


def validate_artifact_rel_path(relative_name: str) -> str:
    """Validate and normalize a relative artifact path without touching the local filesystem."""
    if not relative_name or relative_name.strip() == "":
        raise InvalidArtifactPathError("Artifact path must not be empty")
    normalized = relative_name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
        raise InvalidArtifactPathError("Absolute artifact paths are forbidden")
    parts = [p for p in normalized.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise InvalidArtifactPathError("Path traversal ('..') is forbidden")
    return "/".join(parts)


def validate_upload_filename(filename: str) -> str:
    """Validate a single upload filename without changing it."""
    if (
        not filename.strip()
        or filename in (".", "..")
        or any(char in filename for char in ("\x00", "/", "\\", ":"))
    ):
        raise InvalidArtifactPathError("Upload filename must be a single filename component")
    return filename


def extract_upload_filename(source_uri: str, *, expected_job_id: str | None = None) -> str:
    """Extract a filename from a supported upload reference."""
    uri = source_uri.strip()
    parts = uri.split("/")
    if (
        not uri
        or uri.startswith(("/", "~"))
        or any(char in uri for char in ("\x00", "\\", ":"))
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise InvalidArtifactPathError("Invalid uploaded media source URI")

    match parts:
        case [filename] | ["uploads", filename]:
            return validate_upload_filename(filename)
        case ["temp", "jobs", job_id, filename] | ["temp", "jobs", job_id, "uploads", filename]:
            try:
                validate_job_id(job_id)
            except InvalidJobIdError as exc:
                raise InvalidArtifactPathError(str(exc)) from exc
            if expected_job_id is not None and job_id != expected_job_id:
                raise InvalidArtifactPathError("Uploaded media source URI belongs to another job")
            return validate_upload_filename(filename)
        case _:
            raise InvalidArtifactPathError("Invalid uploaded media source URI")


def remove_workspace_path(path: Path) -> None:
    """Remove one trusted workspace entry without following directory symlinks."""
    try:
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            shutil.rmtree(path)
        else:
            path.unlink()
    except FileNotFoundError:
        pass
    try:
        path.lstat()
    except FileNotFoundError:
        return
    raise OSError("Workspace path still exists after cleanup")


def cleanup_job_workspace(jobs_root: Path, job_id: str) -> None:
    """Erase the exact local workspace and attributable legacy VPS scratch."""
    validate_job_id(job_id)
    remove_workspace_path(Path(jobs_root).resolve() / job_id)
    # Older VPS fetches used tempfile's eight-character suffix in the host temp root.
    scratch_name = re.compile(rf"autoclipper_fetch_{re.escape(job_id)}_[a-z0-9_]{{8}}")
    for entry in Path(tempfile.gettempdir()).iterdir():
        if scratch_name.fullmatch(entry.name):
            remove_workspace_path(entry)


class JobWorkspace:
    """Manages `jobs/<job_id>/` directories and strictly contained artifact I/O."""

    def __init__(self, jobs_root: Path, job_id: str) -> None:
        validate_job_id(job_id)
        self.jobs_root = Path(jobs_root).resolve()
        self.job_id = job_id
        self.job_dir = (self.jobs_root / job_id).resolve()
        if self.job_dir != self.jobs_root / job_id:
            raise InvalidJobIdError(f"Job directory escapes jobs_root: {job_id}")

    @property
    def clips_raw_dir(self) -> Path:
        return self.job_dir / "clips_raw"

    @property
    def output_dir(self) -> Path:
        return self.job_dir / "output"

    @property
    def uploads_dir(self) -> Path:
        return self.job_dir / "uploads"

    @property
    def attempts_dir(self) -> Path:
        return self.job_dir / "attempts"

    @property
    def upload_staging_root(self) -> Path:
        return self.job_dir / UPLOAD_STAGING_PREFIX

    def upload_staging_dir(self, upload_id: str) -> Path:
        safe_id = validate_attempt_token(upload_id)
        root = self.upload_staging_root
        candidate = root / safe_id
        if any(path.is_symlink() for path in (self.job_dir, self.uploads_dir, root, candidate)):
            raise InvalidArtifactPathError("Upload staging directory must stay in its own namespace")
        if (root.exists() and not root.is_dir()) or (candidate.exists() and not candidate.is_dir()):
            raise InvalidArtifactPathError("Upload staging path must be a directory")
        return candidate

    def resolve_upload_part_path(self, upload_id: str, part_number: int) -> Path:
        if not 1 <= part_number <= 10_000:
            raise InvalidArtifactPathError("Upload part number is out of range")
        candidate = self.upload_staging_dir(upload_id) / f"part_{part_number:05d}.bin"
        if candidate.is_symlink():
            raise InvalidArtifactPathError("Upload part path must stay in its own namespace")
        return candidate

    def cleanup_upload_staging_dir(self, upload_id: str) -> None:
        remove_workspace_path(self.upload_staging_dir(upload_id))

    def attempt_dir(self, attempt_token: str) -> Path:
        """Resolve and return the attempt-scoped staging directory `jobs/<job_id>/attempts/<attempt_token>`."""
        safe_token = validate_attempt_token(attempt_token)
        attempts_root = (self.job_dir / "attempts").resolve()
        if attempts_root != self.jobs_root / self.job_id / "attempts":
            raise InvalidArtifactPathError(
                "Attempts directory must not resolve outside job namespace"
            )
        candidate = (attempts_root / safe_token).resolve()
        if not candidate.is_relative_to(attempts_root) or candidate == attempts_root:
            raise InvalidArtifactPathError(
                f"Attempt path escapes attempts directory: {safe_token}"
            )
        return candidate

    def cleanup_attempt_dir(self, attempt_token: str) -> None:
        """Remove an attempt-scoped staging directory from disk if present."""
        remove_workspace_path(self.attempt_dir(attempt_token))

    def ensure_dirs(self) -> None:
        """Create the canonical per-job directory structure."""
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self.clips_raw_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)

    def resolve_upload_path(self, filename: str) -> Path:
        """Resolve a filename within the job's dedicated upload directory."""
        safe_name = validate_upload_filename(filename)
        uploads_root = self.uploads_dir.resolve()
        if uploads_root != self.jobs_root / self.job_id / "uploads":
            raise InvalidArtifactPathError("Upload directory must not resolve outside its namespace")
        candidate = (self.uploads_dir / safe_name).resolve()
        if not candidate.is_relative_to(uploads_root):
            raise InvalidArtifactPathError(f"Upload path escapes upload directory: {safe_name}")
        return candidate

    def resolve_artifact_path(self, relative_name: str) -> Path:
        """Resolve a relative artifact path strictly within `jobs/<job_id>/`."""
        if not relative_name or relative_name.strip() == "":
            raise InvalidArtifactPathError("Artifact path must not be empty")
        if relative_name.startswith("/") or relative_name.startswith("\\"):
            raise InvalidArtifactPathError("Absolute artifact paths are forbidden")
        if ".." in Path(relative_name).parts:
            raise InvalidArtifactPathError("Path traversal ('..') is forbidden")

        candidate = (self.job_dir / relative_name).resolve()
        if not candidate.is_relative_to(self.job_dir):
            raise InvalidArtifactPathError(
                f"Artifact path escapes job workspace: {relative_name}"
            )
        return candidate

    def write_json_artifact(self, relative_name: str, model: BaseModel) -> Path:
        """Atomically persist a validated Pydantic model as formatted JSON."""
        target = self.resolve_artifact_path(relative_name)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = model.model_dump_json(indent=2) + "\n"

        fd, tmp_name = tempfile.mkstemp(
            dir=str(target.parent), prefix=".tmp_", suffix=".json"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return target

    def read_json_artifact(self, relative_name: str, model_cls: type[T]) -> T:
        """Read and validate a JSON artifact into its typed Pydantic model."""
        target = self.resolve_artifact_path(relative_name)
        if not target.is_file():
            raise FileNotFoundError(f"Artifact not found: {relative_name}")
        return model_cls.model_validate_json(target.read_text(encoding="utf-8"))

    def has_artifact(self, relative_name: str) -> bool:
        """Return True if the artifact file exists inside the job workspace."""
        try:
            return self.resolve_artifact_path(relative_name).is_file()
        except InvalidArtifactPathError:
            return False

    def list_artifacts(self) -> list[str]:
        """List all artifact files inside the job workspace as POSIX relative paths."""
        if not self.job_dir.exists():
            return []
        files: list[str] = []
        for root, dirs, names in os.walk(self.job_dir):
            directory = Path(root)
            rel = directory.relative_to(self.job_dir)
            dirs[:] = [
                name for name in dirs
                if not name.startswith(".tmp_")
                and not is_private_job_path((rel / name).as_posix())
            ]
            for name in names:
                candidate = directory / name
                if name.startswith(".tmp_") or is_private_job_path((rel / name).as_posix()):
                    continue
                if candidate.is_symlink() and candidate.resolve().is_relative_to(self.upload_staging_root):
                    continue
                if candidate.is_file():
                    files.append((rel / name).as_posix())
        return sorted(files)

    def cleanup(self) -> None:
        """Remove the entire job workspace directory from disk."""
        cleanup_job_workspace(self.jobs_root, self.job_id)


def is_private_job_path(relative_name: str) -> bool:
    return (
        relative_name == UPLOAD_STAGING_PREFIX
        or relative_name.startswith((f"{UPLOAD_STAGING_PREFIX}/", "attempts/"))
    )
