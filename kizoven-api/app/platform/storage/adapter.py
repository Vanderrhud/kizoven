"""Pluggable StorageAdapter (`local` filesystem and Cloudflare `r2` S3-compatible bucket)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import mimetypes
import os
import shutil
import socket
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, BinaryIO, Iterable, Iterator
from urllib.parse import quote

import boto3
import urllib3.util.connection as _urllib3_connection
from boto3.s3.transfer import TransferConfig
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError
from pydantic import BaseModel

from app.platform.config import Settings, get_settings
from app.platform.storage.workspace import (
    JobWorkspace,
    UPLOAD_STAGING_PREFIX,
    cleanup_job_workspace,
    is_private_job_path,
    validate_artifact_rel_path,
    validate_attempt_token,
    validate_job_id,
    validate_upload_filename,
)


class StorageConfigurationError(RuntimeError):
    """Raised when an active storage backend is missing required configuration."""


UPLOAD_BUFFER_SIZE = 1024 * 1024
R2_MULTIPART_COPY_THRESHOLD = 4 * 1024**3


@contextlib.contextmanager
def _atomic_upload_file(target: Path) -> Iterator[BinaryIO]:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".tmp_", delete=False) as handle:
        tmp_path = Path(handle.name)
        try:
            yield handle
            handle.close()
            os.replace(tmp_path, target)
        finally:
            handle.close()
            tmp_path.unlink(missing_ok=True)


_EXPLICIT_CONTENT_TYPES: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".mp4": "video/mp4",
    ".ass": "text/plain; charset=utf-8",
    ".json": "application/json",
    ".mp3": "audio/mpeg",
    ".webp": "image/webp",
    ".png": "image/png",
}


def _infer_content_type(rel_path: str) -> str | None:
    """Return an accurate MIME content type for uploaded workspace artifacts."""
    suffix = Path(rel_path).suffix.lower()
    if suffix in _EXPLICIT_CONTENT_TYPES:
        return _EXPLICIT_CONTENT_TYPES[suffix]
    guessed, _ = mimetypes.guess_type(rel_path)
    return guessed


def prefer_ipv4_for_urllib3() -> None:
    """Resolve urllib3 (boto3/R2) connections over IPv4 only, avoiding hangs on hosts with broken IPv6 egress."""
    _urllib3_connection.allowed_gai_family = lambda: socket.AF_INET


def is_temp_artifact(rel_path: str) -> bool:
    """Return True if a relative job artifact belongs in the temporary R2 namespace."""
    norm = rel_path.strip("/").replace("\\", "/")
    return (
        norm.startswith("clips_raw/")
        or norm == "01_audio.mp3"
        or norm.startswith("input.")
        or norm.startswith("temp/")
        or norm.startswith("uploads/")
        or norm.startswith("attempts/")
    )


def build_attempt_rel_path(attempt_token: str, rel_path: str) -> str:
    """Build a validated attempt-scoped relative path `attempts/<attempt_token>/<rel_path>`."""
    safe_token = validate_attempt_token(attempt_token)
    clean_rel = validate_artifact_rel_path(rel_path)
    return f"attempts/{safe_token}/{clean_rel}"


def build_object_key(job_id: str, rel_path: str) -> str:
    """Map `(job_id, rel_path)` to canonical R2 key under `temp/jobs/` or `outputs/jobs/`."""
    validate_job_id(job_id)
    try:
        clean_rel = validate_artifact_rel_path(rel_path)
    except ValueError as exc:
        raise ValueError(f"Invalid artifact relative path: {rel_path}") from exc
    prefix = "temp" if is_temp_artifact(clean_rel) else "outputs"
    return f"{prefix}/jobs/{job_id}/{clean_rel}"


def _serialize_json_payload(data: Any) -> str:
    if isinstance(data, BaseModel):
        return data.model_dump_json(indent=2) + "\n"
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


class StorageCleanupError(RuntimeError):
    """Storage could not prove a job namespace is empty."""


class StorageAdapter(ABC):
    """Abstract storage interface for per-job artifacts and rendered outputs."""

    backend_name: str

    def cleanup_location(self, jobs_dir: Path) -> str:
        """Identify the configured location without storing configuration in the queue."""
        identity = (self.backend_name, str(jobs_dir.resolve()))
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    @abstractmethod
    def save_file(self, job_id: str, rel_path: str, local_path: Path) -> str:
        """Persist `local_path` under `(job_id, rel_path)` and return its storage key/path."""

    @abstractmethod
    def fetch_file(self, job_id: str, rel_path: str, dest_path: Path) -> Path:
        """Fetch `(job_id, rel_path)` from storage into `dest_path`."""

    @abstractmethod
    def read_json(self, job_id: str, rel_path: str) -> Any:
        """Read and parse a JSON artifact directly in memory."""

    @abstractmethod
    def write_json(self, job_id: str, rel_path: str, data: Any) -> str:
        """Serialize and write a JSON artifact directly from memory."""

    @abstractmethod
    def exists(self, job_id: str, rel_path: str, *, fresh: bool = False) -> bool:
        """Check artifact existence, bypassing any positive cache when fresh is set."""

    @abstractmethod
    def list_files(self, job_id: str) -> list[str]:
        """List all relative artifact paths stored for `job_id`."""

    @abstractmethod
    def get_presigned_upload_url(
        self, job_id: str, filename: str = "input.mp4", expires_sec: int = 3600
    ) -> dict[str, Any]:
        """Return presigned upload instructions (`upload_url`, `object_key`, `source_uri`)."""

    @abstractmethod
    def get_presigned_download_url(
        self, job_id: str, rel_path: str, expires_sec: int = 3600, *,
        response_content_disposition: str | None = None,
        response_content_type: str | None = None,
    ) -> str | None:
        """Return a presigned download/playback URL (or local API path in `local` mode)."""

    @abstractmethod
    def cleanup_temp_artifacts(
        self, job_id: str, *, preserve_raw_clips: bool = True
    ) -> int:
        """Purge intermediate temp audio and optionally raw clips for `job_id`."""

    @abstractmethod
    def cleanup_expired_outputs(self, retention_hours: int = 72) -> int:
        """Remove job output artifacts older than `retention_hours`."""

    @abstractmethod
    def delete_job_storage(self, job_id: str) -> None:
        """Delete all stored files belonging to `job_id`."""

    def stage_attempt_file(
        self, job_id: str, attempt_token: str, rel_path: str, local_path: Path
    ) -> str:
        """Stage a local file under `attempts/<attempt_token>/<rel_path>`."""
        staged_rel = build_attempt_rel_path(attempt_token, rel_path)
        return self.save_file(job_id, staged_rel, local_path)

    def stage_attempt_json(
        self, job_id: str, attempt_token: str, rel_path: str, data: Any
    ) -> str:
        """Stage a JSON artifact under `attempts/<attempt_token>/<rel_path>`."""
        staged_rel = build_attempt_rel_path(attempt_token, rel_path)
        return self.write_json(job_id, staged_rel, data)

    @abstractmethod
    def publish_attempt_artifact(
        self, job_id: str, attempt_token: str, rel_path: str
    ) -> str:
        """Promote a staged attempt artifact to its canonical committed path `<rel_path>`."""

    @abstractmethod
    def cleanup_attempt_artifacts(self, job_id: str, attempt_token: str) -> int:
        """Delete all staged artifacts under `attempts/<attempt_token>/` for `job_id`."""


class LocalStorageAdapter(StorageAdapter):
    """Filesystem storage adapter scoped to `jobs/<job_id>/`."""

    backend_name = "local"

    def __init__(self, jobs_dir: Path) -> None:
        self.jobs_dir = Path(jobs_dir)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    def _ws(self, job_id: str) -> JobWorkspace:
        return JobWorkspace(self.jobs_dir, job_id)

    def save_file(self, job_id: str, rel_path: str, local_path: Path) -> str:
        ws = self._ws(job_id)
        ws.ensure_dirs()
        target = ws.resolve_artifact_path(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        src = Path(local_path).resolve()
        if src != target:
            shutil.copy2(src, target)
        return rel_path

    def fetch_file(self, job_id: str, rel_path: str, dest_path: Path) -> Path:
        ws = self._ws(job_id)
        source = ws.resolve_artifact_path(rel_path)
        if not source.is_file():
            raise FileNotFoundError(f"Local artifact not found: {job_id}/{rel_path}")
        dest = Path(dest_path).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        if source != dest:
            shutil.copy2(source, dest)
        return dest

    def read_json(self, job_id: str, rel_path: str) -> Any:
        ws = self._ws(job_id)
        target = ws.resolve_artifact_path(rel_path)
        if not target.is_file():
            raise FileNotFoundError(f"Local artifact not found: {job_id}/{rel_path}")
        return json.loads(target.read_text(encoding="utf-8"))

    def write_json(self, job_id: str, rel_path: str, data: Any) -> str:
        ws = self._ws(job_id)
        ws.ensure_dirs()
        target = ws.resolve_artifact_path(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_serialize_json_payload(data), encoding="utf-8")
        return rel_path

    def exists(self, job_id: str, rel_path: str, *, fresh: bool = False) -> bool:
        return self._ws(job_id).has_artifact(rel_path)

    def list_files(self, job_id: str) -> list[str]:
        return self._ws(job_id).list_artifacts()

    def write_upload_part(
        self,
        job_id: str,
        upload_id: str,
        part_number: int,
        source: BinaryIO,
        expected_size_bytes: int,
    ) -> tuple[int, str]:
        target = self._ws(job_id).resolve_upload_part_path(upload_id, part_number)
        count = 0
        digest = hashlib.sha256()
        with _atomic_upload_file(target) as tmp:
            while data := source.read(UPLOAD_BUFFER_SIZE):
                count += len(data)
                if count > expected_size_bytes:
                    raise ValueError("Upload part size does not match expected size")
                tmp.write(data)
                digest.update(data)
            if count != expected_size_bytes:
                raise ValueError("Upload part size does not match expected size")
        return count, digest.hexdigest()

    def assemble_and_promote_upload(
        self,
        job_id: str,
        upload_id: str,
        filename: str,
        total_parts: int,
        expected_size_bytes: int,
        expected_sha256: str | None = None,
        *,
        cleanup_staging: bool = True,
    ) -> tuple[int, str]:
        ws = self._ws(job_id)
        target = ws.resolve_upload_path(filename)
        if target != ws.uploads_dir / filename or is_private_job_path(f"uploads/{filename}"):
            raise ValueError("Upload target must be a canonical file in uploads")
        count = 0
        digest = hashlib.sha256()
        with _atomic_upload_file(target) as tmp:
            for number in range(1, total_parts + 1):
                part = ws.resolve_upload_part_path(upload_id, number)
                if not part.is_file():
                    raise ValueError(f"Upload part {number} is missing")
                with part.open("rb") as handle:
                    while data := handle.read(UPLOAD_BUFFER_SIZE):
                        count += len(data)
                        if count > expected_size_bytes:
                            raise ValueError("Upload size does not match expected size")
                        tmp.write(data)
                        digest.update(data)
            sha256 = digest.hexdigest()
            if count != expected_size_bytes:
                raise ValueError("Upload size does not match expected size")
            if expected_sha256 is not None and sha256 != expected_sha256.lower():
                raise ValueError("Upload SHA-256 does not match expected checksum")
        if cleanup_staging:
            ws.cleanup_upload_staging_dir(upload_id)
        return count, sha256

    def cleanup_upload_staging(self, job_id: str, upload_id: str) -> None:
        self._ws(job_id).cleanup_upload_staging_dir(upload_id)

    def get_presigned_upload_url(
        self, job_id: str, filename: str = "input.mp4", expires_sec: int = 3600
    ) -> dict[str, Any]:
        safe_name = validate_upload_filename(filename)
        ws = self._ws(job_id)
        ws.ensure_dirs()
        ws.resolve_upload_path(safe_name)
        source_uri = f"uploads/{safe_name}"
        return {
            "backend": "local",
            "upload_url": f"/api/jobs/{job_id}/upload-local?filename={quote(safe_name, safe='')}",
            "object_key": build_object_key(job_id, source_uri),
            "source_uri": source_uri,
            "expires_sec": expires_sec,
        }

    def get_presigned_download_url(
        self, job_id: str, rel_path: str, expires_sec: int = 3600, *,
        response_content_disposition: str | None = None,
        response_content_type: str | None = None,
    ) -> str | None:
        if not self.exists(job_id, rel_path):
            return None
        return f"/api/jobs/{job_id}/artifacts/{rel_path}"

    def cleanup_temp_artifacts(
        self, job_id: str, *, preserve_raw_clips: bool = True
    ) -> int:
        ws = self._ws(job_id)
        removed = 0
        if not preserve_raw_clips and ws.clips_raw_dir.is_dir():
            for f in list(ws.clips_raw_dir.rglob("*")):
                if f.is_file():
                    f.unlink()
                    removed += 1
        audio_file = ws.job_dir / "01_audio.mp3"
        if audio_file.is_file():
            audio_file.unlink()
            removed += 1
        return removed

    def cleanup_expired_outputs(self, retention_hours: int = 72) -> int:
        if not self.jobs_dir.is_dir():
            return 0
        cutoff = time.time() - (max(1, retention_hours) * 3600.0)
        removed_jobs = 0
        for child in list(self.jobs_dir.iterdir()):
            if not child.is_dir():
                continue
            try:
                mtime = child.stat().st_mtime
            except OSError:
                continue
            if mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed_jobs += 1
        return removed_jobs

    def delete_job_storage(self, job_id: str) -> None:
        cleanup_job_workspace(self.jobs_dir, job_id)

    def publish_attempt_artifact(
        self, job_id: str, attempt_token: str, rel_path: str
    ) -> str:
        clean_rel = validate_artifact_rel_path(rel_path)
        staged_rel = build_attempt_rel_path(attempt_token, clean_rel)
        ws = self._ws(job_id)
        ws.ensure_dirs()
        src = ws.resolve_artifact_path(staged_rel)
        if not src.is_file():
            raise FileNotFoundError(
                f"Staged attempt artifact not found: {job_id}/{staged_rel}"
            )
        dst = ws.resolve_artifact_path(clean_rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(dst.parent), prefix=".tmp_pub_")
        os.close(fd)
        try:
            shutil.copy2(src, tmp_name)
            os.replace(tmp_name, dst)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return clean_rel

    def cleanup_attempt_artifacts(self, job_id: str, attempt_token: str) -> int:
        ws = self._ws(job_id)
        attempt_path = ws.attempt_dir(attempt_token)
        if not attempt_path.exists():
            return 0
        count = sum(1 for p in attempt_path.rglob("*") if p.is_file())
        ws.cleanup_attempt_dir(attempt_token)
        return count


class R2StorageAdapter(StorageAdapter):
    """True zero-disk Cloudflare R2 S3-compatible storage adapter with in-memory JSON & artifact cache."""

    backend_name = "r2"

    def __init__(
        self,
        *,
        account_id: str,
        access_key_id: str,
        secret_access_key: str,
        bucket_name: str,
        endpoint_url: str = "",
        s3_client: Any | None = None,
        jobs_dir: Path | None = None,
        force_ipv4: bool = True,
        connect_timeout_sec: int = 5,
        read_timeout_sec: int = 60,
    ) -> None:
        self.jobs_dir = jobs_dir
        missing = [
            name
            for name, val in (
                ("R2_ACCOUNT_ID", account_id),
                ("R2_ACCESS_KEY_ID", access_key_id),
                ("R2_SECRET_ACCESS_KEY", secret_access_key),
                ("R2_BUCKET_NAME", bucket_name),
            )
            if not str(val or "").strip()
        ]
        if missing and s3_client is None:
            raise StorageConfigurationError(
                f"R2StorageAdapter requires non-empty configuration: {', '.join(missing)}"
            )

        self.bucket_name = bucket_name.strip()
        resolved_endpoint = (
            endpoint_url.strip()
            or f"https://{account_id.strip()}.r2.cloudflarestorage.com"
        )
        self.endpoint = resolved_endpoint.rstrip("/")
        if s3_client is None and force_ipv4:
            prefer_ipv4_for_urllib3()
        self.s3 = s3_client or boto3.client(
            "s3",
            endpoint_url=resolved_endpoint,
            aws_access_key_id=access_key_id.strip(),
            aws_secret_access_key=secret_access_key.strip(),
            region_name="auto",
            config=BotoConfig(
                signature_version="s3v4",
                connect_timeout=max(1, int(connect_timeout_sec)),
                read_timeout=max(1, int(read_timeout_sec)),
                retries={"total_max_attempts": 3, "mode": "standard"},
            ),
        )
        self._artifact_cache: dict[str, set[str]] = {}
        self._uploaded_signatures: dict[tuple[str, str], tuple[int, int]] = {}
        self._cache_lock = threading.Lock()
        self._listing_tokens: dict[str, object] = {}

    def cleanup_location(self, jobs_dir: Path) -> str:
        identity = (super().cleanup_location(jobs_dir), self.endpoint, self.bucket_name)
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def update_artifact_cache(
        self, job_id: str, artifacts: Iterable[str], *, replace: bool = False
    ) -> list[str]:
        """Update the in-memory artifact cache for `job_id` without hitting S3 list_objects_v2."""
        validate_job_id(job_id)
        cleaned = {validate_artifact_rel_path(a) for a in artifacts if str(a).strip()}
        if replace or job_id not in self._artifact_cache:
            self._artifact_cache[job_id] = cleaned
        else:
            self._artifact_cache[job_id].update(cleaned)
        return sorted(self._artifact_cache[job_id])

    def _list_s3_prefix(self, prefix: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {"Bucket": self.bucket_name, "Prefix": prefix}
        seen_tokens: set[str] = set()
        while True:
            resp = self.s3.list_objects_v2(**kwargs)
            items.extend(resp.get("Contents") or [])
            if not resp.get("IsTruncated"):
                break
            token = resp.get("NextContinuationToken")
            if not token or token in seen_tokens:
                raise StorageCleanupError("Incomplete object listing")
            seen_tokens.add(token)
            kwargs["ContinuationToken"] = token
        return items

    def save_file(self, job_id: str, rel_path: str, local_path: Path) -> str:
        clean_rel = validate_artifact_rel_path(rel_path)
        key = build_object_key(job_id, clean_rel)
        src = Path(local_path)
        stat = src.stat()
        sig = (int(stat.st_size), int(stat.st_mtime_ns))
        cache_key = (job_id, clean_rel)

        if (
            self._uploaded_signatures.get(cache_key) == sig
            and clean_rel in self._artifact_cache.get(job_id, set())
        ):
            return key

        content_type = _infer_content_type(clean_rel)
        if content_type:
            self.s3.upload_file(
                str(src),
                self.bucket_name,
                key,
                ExtraArgs={"ContentType": content_type},
            )
        else:
            self.s3.upload_file(str(src), self.bucket_name, key)
        self._uploaded_signatures[cache_key] = sig
        self._artifact_cache.setdefault(job_id, set()).add(clean_rel)
        return key

    def fetch_file(self, job_id: str, rel_path: str, dest_path: Path) -> Path:
        key = build_object_key(job_id, rel_path)
        dest = Path(dest_path).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.s3.download_file(self.bucket_name, key, str(dest))
        return dest

    def read_json(self, job_id: str, rel_path: str) -> Any:
        clean_rel = validate_artifact_rel_path(rel_path)
        key = build_object_key(job_id, clean_rel)
        try:
            resp = self.s3.get_object(Bucket=self.bucket_name, Key=key)
        except ClientError as exc:
            code = str((exc.response or {}).get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound"):
                raise FileNotFoundError(f"R2 artifact not found: {job_id}/{clean_rel}") from exc
            raise
        raw_body = resp["Body"].read()
        text = raw_body.decode("utf-8") if isinstance(raw_body, (bytes, bytearray)) else str(raw_body)
        return json.loads(text)

    def write_json(self, job_id: str, rel_path: str, data: Any) -> str:
        clean_rel = validate_artifact_rel_path(rel_path)
        key = build_object_key(job_id, clean_rel)
        payload = _serialize_json_payload(data).encode("utf-8")
        self.s3.put_object(
            Bucket=self.bucket_name,
            Key=key,
            Body=payload,
            ContentType="application/json",
        )
        self._artifact_cache.setdefault(job_id, set()).add(clean_rel)
        self._uploaded_signatures.pop((job_id, clean_rel), None)
        return key

    def exists(self, job_id: str, rel_path: str, *, fresh: bool = False) -> bool:
        clean_rel = validate_artifact_rel_path(rel_path)
        cached = self._artifact_cache.get(job_id)
        if not fresh and cached is not None and clean_rel in cached:
            return True
        key = build_object_key(job_id, clean_rel)
        try:
            self.s3.head_object(Bucket=self.bucket_name, Key=key)
            return True
        except ClientError:
            return False

    def list_files(self, job_id: str) -> list[str]:
        validate_job_id(job_id)
        token = object()
        with self._cache_lock:
            cached = self._artifact_cache.get(job_id)
            if cached is not None:
                return sorted(f for f in cached if not is_private_job_path(f))
            self._listing_tokens[job_id] = token

        files: set[str] = set()
        try:
            for prefix in (f"temp/jobs/{job_id}/", f"outputs/jobs/{job_id}/"):
                for obj in self._list_s3_prefix(prefix):
                    key = str(obj.get("Key") or "")
                    if key.startswith(prefix) and key != prefix:
                        rel = key[len(prefix):]
                        if not is_private_job_path(rel):
                            files.add(rel)
            with self._cache_lock:
                # A listing started before erasure cannot repopulate an invalidated cache.
                if files and self._listing_tokens.get(job_id) is token:
                    self._artifact_cache.setdefault(job_id, set()).update(files)
            return sorted(files)
        finally:
            with self._cache_lock:
                if self._listing_tokens.get(job_id) is token:
                    del self._listing_tokens[job_id]

    def get_presigned_upload_url(
        self, job_id: str, filename: str = "input.mp4", expires_sec: int = 3600
    ) -> dict[str, Any]:
        safe_name = validate_upload_filename(filename)
        key = build_object_key(job_id, f"uploads/{safe_name}")
        url = self.s3.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket_name, "Key": key},
            ExpiresIn=expires_sec,
        )
        return {
            "backend": "r2",
            "upload_url": url,
            "object_key": key,
            "source_uri": key,
            "expires_sec": expires_sec,
        }

    def get_presigned_download_url(
        self, job_id: str, rel_path: str, expires_sec: int = 3600, *,
        response_content_disposition: str | None = None,
        response_content_type: str | None = None,
    ) -> str | None:
        params = {"Bucket": self.bucket_name, "Key": build_object_key(job_id, rel_path)}
        if response_content_disposition is not None:
            params["ResponseContentDisposition"] = response_content_disposition
        if response_content_type is not None:
            params["ResponseContentType"] = response_content_type
        return str(
            self.s3.generate_presigned_url(
                "get_object",
                Params=params,
                ExpiresIn=expires_sec,
            )
        )

    @staticmethod
    def _upload_staging_key(job_id: str, staging_rel: str) -> str:
        clean_rel = validate_artifact_rel_path(staging_rel)
        if not clean_rel.startswith(f"{UPLOAD_STAGING_PREFIX}/"):
            raise ValueError("Multipart upload must use the upload staging namespace")
        return build_object_key(job_id, clean_rel)

    def create_multipart_upload(
        self, job_id: str, staging_rel: str, content_type: str | None = None
    ) -> str:
        key = self._upload_staging_key(job_id, staging_rel)
        params = {"Bucket": self.bucket_name, "Key": key}
        if mime_type := content_type or _infer_content_type(staging_rel):
            params["ContentType"] = mime_type
        return str(self.s3.create_multipart_upload(**params)["UploadId"])

    def get_presigned_upload_part_url(
        self, job_id: str, staging_rel: str, r2_upload_id: str, part_number: int,
        expires_sec: int = 3600,
    ) -> str:
        return str(self.s3.generate_presigned_url(
            "upload_part",
            Params={
                "Bucket": self.bucket_name,
                "Key": self._upload_staging_key(job_id, staging_rel),
                "UploadId": r2_upload_id,
                "PartNumber": part_number,
            },
            ExpiresIn=expires_sec,
        ))

    def complete_multipart_upload(
        self, job_id: str, staging_rel: str, r2_upload_id: str, parts: list[dict[str, Any]]
    ) -> dict[str, Any]:
        key = self._upload_staging_key(job_id, staging_rel)
        try:
            return self.s3.complete_multipart_upload(
                Bucket=self.bucket_name, Key=key, UploadId=r2_upload_id,
                MultipartUpload={"Parts": parts},
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code == "NoSuchUpload":
                # A previous completion can be retried only with the ETags of its actual parts.
                try:
                    head = self.s3.head_object(Bucket=self.bucket_name, Key=key)
                except ClientError as head_error:
                    if head_error.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                        raise ValueError("R2 multipart upload no longer exists") from exc
                    raise
                try:
                    part_digests = b"".join(bytes.fromhex(part["ETag"].strip('"')) for part in parts)
                except ValueError:
                    raise ValueError("R2 multipart ETags do not match the staged object") from exc
                checksum = hashlib.md5(part_digests, usedforsecurity=False).hexdigest()
                if str(head.get("ETag", "")).strip('"') != f"{checksum}-{len(parts)}":
                    raise ValueError("R2 multipart ETags do not match the staged object") from exc
                return {}
            if code in {"InvalidPart", "InvalidPartOrder", "EntityTooSmall", "EntityTooLarge"}:
                raise ValueError("R2 could not complete the supplied upload parts") from exc
            raise

    def _abort_multipart_key(self, key: str, upload_id: str) -> None:
        try:
            self.s3.abort_multipart_upload(Bucket=self.bucket_name, Key=key, UploadId=upload_id)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "NoSuchUpload":
                raise

    def abort_multipart_upload(self, job_id: str, staging_rel: str, r2_upload_id: str) -> None:
        self._abort_multipart_key(self._upload_staging_key(job_id, staging_rel), r2_upload_id)

    def cleanup_upload_staging(self, job_id: str, staging_rel: str) -> None:
        key = self._upload_staging_key(job_id, staging_rel)
        self.s3.delete_object(Bucket=self.bucket_name, Key=key)
        with self._cache_lock:
            self._artifact_cache.get(job_id, set()).discard(staging_rel)
            self._uploaded_signatures.pop((job_id, staging_rel), None)

    def verify_and_promote_upload(
        self, job_id: str, staging_rel: str, target_rel: str, expected_size_bytes: int, *,
        expected_sha256: str | None = None, cleanup_staging: bool = True,
    ) -> int:
        source_key = self._upload_staging_key(job_id, staging_rel)
        target_rel = validate_artifact_rel_path(target_rel)
        directory, _, filename = target_rel.rpartition("/")
        if directory != "uploads" or is_private_job_path(target_rel):
            raise ValueError("Upload target must be a canonical file in uploads")
        validate_upload_filename(filename)
        target_key = build_object_key(job_id, target_rel)
        source = {"Bucket": self.bucket_name, "Key": source_key}
        head = self.s3.head_object(**source)
        size = head["ContentLength"]
        if size != expected_size_bytes:
            raise ValueError("Upload size does not match expected size")
        if expected_sha256 is not None:
            digest = hashlib.sha256()
            with contextlib.closing(self.s3.get_object(**source)["Body"]) as body:
                while data := body.read(UPLOAD_BUFFER_SIZE):
                    digest.update(data)
            if digest.hexdigest() != expected_sha256.lower():
                raise ValueError("Upload SHA-256 does not match expected checksum")

        if size < R2_MULTIPART_COPY_THRESHOLD:
            self.s3.copy_object(Bucket=self.bucket_name, Key=target_key, CopySource=source)
        else:
            mime_type = head.get("ContentType")
            self.s3.copy(
                source, self.bucket_name, target_key,
                ExtraArgs={"ContentType": mime_type} if mime_type else None,
                Config=TransferConfig(
                    multipart_threshold=R2_MULTIPART_COPY_THRESHOLD,
                    multipart_chunksize=1024**3,
                ),
            )
        if cleanup_staging:
            self.cleanup_upload_staging(job_id, staging_rel)
        with self._cache_lock:
            self._artifact_cache.setdefault(job_id, set()).add(target_rel)
            self._uploaded_signatures.pop((job_id, target_rel), None)
        return size

    def cleanup_temp_artifacts(
        self, job_id: str, *, preserve_raw_clips: bool = True
    ) -> int:
        validate_job_id(job_id)
        removed = 0
        prefix = f"temp/jobs/{job_id}/"
        for obj in self._list_s3_prefix(prefix):
            key = obj.get("Key")
            if not key:
                continue
            rel = key[len(prefix) :] if key.startswith(prefix) else ""
            if preserve_raw_clips and rel != "01_audio.mp3" and not rel.startswith("_raw_audio."):
                continue
            self.s3.delete_object(Bucket=self.bucket_name, Key=key)
            removed += 1
            if rel:
                if job_id in self._artifact_cache:
                    self._artifact_cache[job_id].discard(rel)
                self._uploaded_signatures.pop((job_id, rel), None)
        return removed

    def cleanup_expired_outputs(self, retention_hours: int = 72) -> int:
        removed = 0
        cutoff = time.time() - (max(1, retention_hours) * 3600.0)
        for root_prefix in ("outputs/jobs/", "temp/jobs/"):
            for obj in self._list_s3_prefix(root_prefix):
                key = obj.get("Key")
                last_mod = obj.get("LastModified")
                if key and last_mod is not None:
                    ts = last_mod.timestamp() if hasattr(last_mod, "timestamp") else cutoff
                    if ts < cutoff:
                        self.s3.delete_object(Bucket=self.bucket_name, Key=key)
                        removed += 1
                        parts = str(key).split("/", 3)
                        if len(parts) == 4 and parts[1] == "jobs":
                            jid, rel = parts[2], parts[3]
                            if jid in self._artifact_cache:
                                self._artifact_cache[jid].discard(rel)
                            self._uploaded_signatures.pop((jid, rel), None)
        return removed

    def delete_job_storage(self, job_id: str) -> None:
        validate_job_id(job_id)
        with self._cache_lock:
            self._listing_tokens.pop(job_id, None)
            self._artifact_cache.pop(job_id, None)
            for key in tuple(self._uploaded_signatures):
                if key[0] == job_id:
                    self._uploaded_signatures.pop(key, None)

        if self.jobs_dir is not None:
            cleanup_job_workspace(self.jobs_dir, job_id)
        prefixes = (f"temp/jobs/{job_id}/", f"outputs/jobs/{job_id}/")
        self._abort_job_multipart_uploads(prefixes[0])
        for prefix in prefixes:
            for obj in self._list_s3_prefix(prefix):
                key = obj.get("Key")
                if not isinstance(key, str) or not key.startswith(prefix):
                    raise StorageCleanupError("Object listing escaped the job namespace")
                response = self.s3.delete_object(Bucket=self.bucket_name, Key=key)
                if response and response.get("Errors"):
                    raise StorageCleanupError("Object deletion failed")
        if any(self._list_s3_prefix(prefix) for prefix in prefixes):
            raise StorageCleanupError("Objects still exist after cleanup")

    def _abort_job_multipart_uploads(self, prefix: str) -> None:
        if not all(callable(getattr(self.s3, name, None)) for name in (
            "list_multipart_uploads", "abort_multipart_upload"
        )):
            return
        params = {"Bucket": self.bucket_name, "Prefix": prefix}
        if callable(getattr(self.s3, "get_paginator", None)):
            pages = self.s3.get_paginator("list_multipart_uploads").paginate(**params)
        else:
            pages = self._multipart_upload_pages(params)
        for page in pages:
            for upload in page.get("Uploads") or []:
                key, upload_id = upload["Key"], upload["UploadId"]
                if not key.startswith(prefix):
                    raise StorageCleanupError("Multipart upload listing escaped the job namespace")
                self._abort_multipart_key(key, upload_id)

    def _multipart_upload_pages(self, params: dict[str, str]) -> Iterable[dict[str, Any]]:
        seen: set[tuple[str, str]] = set()
        while True:
            page = self.s3.list_multipart_uploads(**params)
            yield page
            if not page.get("IsTruncated"):
                return
            marker = (page.get("NextKeyMarker"), page.get("NextUploadIdMarker"))
            if not all(marker) or marker in seen:
                raise StorageCleanupError("Incomplete multipart upload listing")
            seen.add(marker)
            params.update(KeyMarker=marker[0], UploadIdMarker=marker[1])

    def publish_attempt_artifact(
        self, job_id: str, attempt_token: str, rel_path: str
    ) -> str:
        clean_rel = validate_artifact_rel_path(rel_path)
        staged_rel = build_attempt_rel_path(attempt_token, clean_rel)
        src_key = build_object_key(job_id, staged_rel)
        dst_key = build_object_key(job_id, clean_rel)
        content_type = _infer_content_type(clean_rel)
        try:
            if hasattr(self.s3, "copy_object"):
                kwargs: dict[str, Any] = {
                    "Bucket": self.bucket_name,
                    "Key": dst_key,
                    "CopySource": {"Bucket": self.bucket_name, "Key": src_key},
                }
                if content_type:
                    kwargs["ContentType"] = content_type
                    kwargs["MetadataDirective"] = "REPLACE"
                self.s3.copy_object(**kwargs)
            else:
                resp = self.s3.get_object(Bucket=self.bucket_name, Key=src_key)
                body = resp["Body"].read()
                put_kwargs: dict[str, Any] = {
                    "Bucket": self.bucket_name,
                    "Key": dst_key,
                    "Body": body,
                }
                if content_type:
                    put_kwargs["ContentType"] = content_type
                self.s3.put_object(**put_kwargs)
        except ClientError as exc:
            code = str((exc.response or {}).get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound"):
                raise FileNotFoundError(
                    f"Staged R2 attempt artifact not found: {job_id}/{staged_rel}"
                ) from exc
            raise
        with self._cache_lock:
            self._artifact_cache.setdefault(job_id, set()).add(clean_rel)
            self._uploaded_signatures.pop((job_id, clean_rel), None)
        return dst_key

    def cleanup_attempt_artifacts(self, job_id: str, attempt_token: str) -> int:
        validate_job_id(job_id)
        safe_token = validate_attempt_token(attempt_token)
        removed = 0
        prefix = f"temp/jobs/{job_id}/attempts/{safe_token}/"
        job_temp_prefix = f"temp/jobs/{job_id}/"
        for obj in self._list_s3_prefix(prefix):
            key = obj.get("Key")
            if not key:
                continue
            self.s3.delete_object(Bucket=self.bucket_name, Key=key)
            removed += 1
            rel = key[len(job_temp_prefix):] if key.startswith(job_temp_prefix) else ""
            if rel:
                with self._cache_lock:
                    if job_id in self._artifact_cache:
                        self._artifact_cache[job_id].discard(rel)
                    self._uploaded_signatures.pop((job_id, rel), None)
        return removed


def create_storage_adapter(settings: Settings | None = None) -> StorageAdapter:
    """Construct the active StorageAdapter (`local` or `r2`) from settings."""
    cfg = settings or get_settings()
    if cfg.storage_backend == "r2":
        return R2StorageAdapter(
            account_id=cfg.r2_account_id,
            access_key_id=cfg.r2_access_key_id,
            secret_access_key=cfg.r2_secret_access_key,
            bucket_name=cfg.r2_bucket_name,
            endpoint_url=cfg.r2_endpoint_url,
            jobs_dir=cfg.jobs_dir,
            force_ipv4=cfg.r2_force_ipv4,
            connect_timeout_sec=cfg.r2_connect_timeout_sec,
            read_timeout_sec=cfg.r2_read_timeout_sec,
        )
    return LocalStorageAdapter(cfg.jobs_dir)
