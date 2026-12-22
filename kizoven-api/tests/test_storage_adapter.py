"""Unit tests for LocalStorageAdapter and decoupled zero-disk R2StorageAdapter."""

import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from app.platform.config import Settings
from app.platform.storage.workspace import InvalidArtifactPathError, InvalidJobIdError, JobWorkspace
from app.platform.storage.adapter import (
    LocalStorageAdapter,
    R2StorageAdapter,
    StorageCleanupError,
    StorageConfigurationError,
    build_object_key,
    create_storage_adapter,
)


class FakeS3Body:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data


class FakeS3Client:
    """In-memory fake S3/R2 client with call counting for deterministic unit testing."""

    def __init__(self, *, page_size: int | None = None) -> None:
        self.page_size = page_size
        self.objects: dict[str, dict[str, Any]] = {}
        self.upload_calls = 0
        self.list_calls = 0

    def upload_file(
        self,
        filename: str,
        bucket: str,
        key: str,
        ExtraArgs: dict[str, Any] | None = None,
    ) -> None:
        self.upload_calls += 1
        data = Path(filename).read_bytes()
        self.objects[key] = {
            "Body": data,
            "LastModified": datetime.now(timezone.utc),
            "Bucket": bucket,
            "ContentType": (ExtraArgs or {}).get("ContentType"),
        }

    def download_file(self, bucket: str, key: str, filename: str) -> None:
        if key not in self.objects:
            raise FileNotFoundError(key)
        Path(filename).write_bytes(self.objects[key]["Body"])

    def put_object(
        self, Bucket: str, Key: str, Body: bytes, ContentType: str = "application/json"
    ) -> None:
        self.objects[Key] = {
            "Body": bytes(Body),
            "LastModified": datetime.now(timezone.utc),
            "Bucket": Bucket,
            "ContentType": ContentType,
        }

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        from botocore.exceptions import ClientError

        if Key not in self.objects:
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "Not Found"}}, "GetObject"
            )
        return {"Body": FakeS3Body(self.objects[Key]["Body"])}

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        from botocore.exceptions import ClientError

        if Key not in self.objects:
            raise ClientError(
                {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
            )
        return self.objects[Key]

    def list_objects_v2(
        self, Bucket: str, Prefix: str = "", ContinuationToken: str | None = None
    ) -> dict[str, Any]:
        self.list_calls += 1
        contents = [
            {"Key": k, "LastModified": v["LastModified"]}
            for k, v in sorted(self.objects.items())
            if k.startswith(Prefix)
        ]
        if self.page_size is None:
            return {"Contents": contents} if contents else {}
        offset = int(ContinuationToken or 0)
        end = offset + self.page_size
        return {
            "Contents": contents[offset:end],
            "IsTruncated": end < len(contents),
            "NextContinuationToken": str(end) if end < len(contents) else None,
        }

    def delete_object(self, Bucket: str, Key: str) -> None:
        self.objects.pop(Key, None)

    def generate_presigned_url(
        self, ClientMethod: str, Params: dict[str, Any], ExpiresIn: int = 3600
    ) -> str:
        return f"https://r2.example.com/{Params['Bucket']}/{Params['Key']}?method={ClientMethod}&exp={ExpiresIn}"


def test_local_storage_adapter_lifecycle_and_cleanup(tmp_path: Path) -> None:
    storage = LocalStorageAdapter(tmp_path / "jobs")
    src = tmp_path / "sample.txt"
    src.write_text("hello storage", encoding="utf-8")

    storage.save_file("job_01", "01_meta.json", src)
    storage.save_file("job_01", "01_audio.mp3", src)
    storage.save_file("job_01", "clips_raw/clip_01.mp4", src)
    storage.save_file("job_01", "output/clip_01.mp4", src)
    storage.write_json("job_01", "custom.json", {"ok": True})

    assert storage.read_json("job_01", "custom.json") == {"ok": True}
    assert storage.exists("job_01", "01_meta.json")
    assert "clips_raw/clip_01.mp4" in storage.list_files("job_01")
    assert (
        storage.get_presigned_download_url("job_01", "output/clip_01.mp4")
        == "/api/jobs/job_01/artifacts/output/clip_01.mp4"
    )

    # Default cleanup preserves clips_raw/ while removing 01_audio.mp3
    removed_audio = storage.cleanup_temp_artifacts("job_01")
    assert removed_audio == 1
    assert not storage.exists("job_01", "01_audio.mp3")
    assert storage.exists("job_01", "clips_raw/clip_01.mp4")

    removed_temp = storage.cleanup_temp_artifacts("job_01", preserve_raw_clips=False)
    assert removed_temp == 1
    assert not storage.exists("job_01", "clips_raw/clip_01.mp4")
    assert storage.exists("job_01", "output/clip_01.mp4")

    # Test 72h TTL expiration cleanup
    job_dir = tmp_path / "jobs" / "job_01"
    old_ts = time.time() - (80 * 3600)
    os.utime(job_dir, (old_ts, old_ts))
    expired = storage.cleanup_expired_outputs(retention_hours=72)
    assert expired == 1
    assert not job_dir.exists()


@pytest.mark.parametrize(
    ("filename", "encoded"),
    [("podcast.mp4", "podcast.mp4"), ("my video (1)&.mp4", "my%20video%20%281%29%26.mp4")],
)
def test_local_upload_url_uses_upload_namespace(tmp_path: Path, filename: str, encoded: str) -> None:
    storage = LocalStorageAdapter(tmp_path)
    upload = storage.get_presigned_upload_url("job_01", filename)
    assert upload["upload_url"] == f"/api/jobs/job_01/upload-local?filename={encoded}"
    assert upload["object_key"] == f"temp/jobs/job_01/uploads/{filename}"
    assert upload["source_uri"] == f"uploads/{filename}"
    assert (tmp_path / "job_01" / "uploads").is_dir()


@pytest.mark.parametrize("filename", ["../01_meta.json", "sub/podcast.mp4"])
def test_local_upload_url_rejects_invalid_filenames(tmp_path: Path, filename: str) -> None:
    with pytest.raises(InvalidArtifactPathError):
        LocalStorageAdapter(tmp_path).get_presigned_upload_url("job_01", filename)


def test_r2_storage_zero_disk_cache_json_and_dirty_tracking(tmp_path: Path) -> None:
    with pytest.raises(StorageConfigurationError):
        create_storage_adapter(
            Settings(
                storage_backend="r2",
                jobs_dir=tmp_path,
                r2_account_id="",
                r2_access_key_id="",
                r2_secret_access_key="",
                r2_bucket_name="",
            )
        )

    fake_s3 = FakeS3Client()
    jobs_dir = tmp_path / "jobs"
    r2 = R2StorageAdapter(
        jobs_dir=jobs_dir,
        account_id="acc123",
        access_key_id="key123",
        secret_access_key="sec123",
        bucket_name="autoclipper",
        s3_client=fake_s3,
    )
    # Zero local directories created on VPS
    assert not jobs_dir.exists()

    # In-memory JSON read/write
    r2.write_json("job_r2_01", "01_meta.json", {"title": "Zero Disk"})
    assert r2.read_json("job_r2_01", "01_meta.json") == {"title": "Zero Disk"}
    assert not jobs_dir.exists()
    with pytest.raises(FileNotFoundError):
        r2.read_json("job_r2_01", "missing.json")

    up = r2.get_presigned_upload_url("job_r2_01", "podcast.mp4")
    assert up["backend"] == "r2"
    assert up["object_key"] == "temp/jobs/job_r2_01/uploads/podcast.mp4"
    assert up["source_uri"] == up["object_key"]
    assert "method=put_object" in up["upload_url"]

    # Dirty-tracking skips redundant upload when (size, mtime_ns) is unchanged
    sample = tmp_path / "clip.mp4"
    sample.write_bytes(b"video-bytes")
    key_audio = r2.save_file("job_r2_01", "01_audio.mp3", sample)
    key_raw = r2.save_file("job_r2_01", "clips_raw/clip_01.mp4", sample)
    key_out = r2.save_file("job_r2_01", "output/clip_01.mp4", sample)
    assert fake_s3.upload_calls == 3
    r2.save_file("job_r2_01", "output/clip_01.mp4", sample)
    assert fake_s3.upload_calls == 3  # skipped!

    assert key_raw == "temp/jobs/job_r2_01/clips_raw/clip_01.mp4"
    assert key_out == "outputs/jobs/job_r2_01/output/clip_01.mp4"
    assert fake_s3.objects[key_out]["ContentType"] == "video/mp4"

    poster_file = tmp_path / "clip_01.jpg"
    poster_file.write_bytes(b"\xff\xd8\xff\xe0dummy-jpeg")
    key_poster = r2.save_file("job_r2_01", "output/clip_01.jpg", poster_file)
    assert key_poster == "outputs/jobs/job_r2_01/output/clip_01.jpg"
    assert fake_s3.objects[key_poster]["ContentType"] == "image/jpeg"

    # Artifact list cache prevents redundant s3.list_objects_v2 calls
    list_calls_before = fake_s3.list_calls
    listed_1 = r2.list_files("job_r2_01")
    listed_2 = r2.list_files("job_r2_01")
    assert listed_1 == listed_2
    assert "output/clip_01.mp4" in listed_1
    assert fake_s3.list_calls == list_calls_before

    dl_url = r2.get_presigned_download_url("job_r2_01", "output/clip_01.mp4")
    assert dl_url is not None and "method=get_object" in dl_url

    # Default cleanup removes 01_audio.mp3 while preserving clips_raw/ for polish re-renders
    r2.cleanup_temp_artifacts("job_r2_01")
    assert key_audio not in fake_s3.objects
    assert key_raw in fake_s3.objects
    assert key_out in fake_s3.objects

    # Age both output and retained temp raw clip past 72h and run expired cleaner
    fake_s3.objects[key_out]["LastModified"] = datetime.now(timezone.utc) - timedelta(
        hours=75
    )
    fake_s3.objects[key_raw]["LastModified"] = datetime.now(timezone.utc) - timedelta(
        hours=75
    )
    r2.cleanup_expired_outputs(retention_hours=72)
    assert key_out not in fake_s3.objects
    assert key_raw not in fake_s3.objects


def test_build_object_key_blocks_traversal() -> None:
    with pytest.raises(ValueError):
        build_object_key("job_01", "../secret.txt")


def test_r2_client_prefers_ipv4_and_has_bounded_timeouts() -> None:
    import socket

    import urllib3.util.connection as urllib3_conn

    original = urllib3_conn.allowed_gai_family
    try:
        r2 = R2StorageAdapter(
            account_id="acc",
            access_key_id="key",
            secret_access_key="secret",
            bucket_name="bucket",
            endpoint_url="https://acc.r2.cloudflarestorage.com",
            connect_timeout_sec=4,
            read_timeout_sec=45,
        )
        assert urllib3_conn.allowed_gai_family() == socket.AF_INET
        cfg = r2.s3.meta.config
        assert cfg.connect_timeout == 4
        assert cfg.read_timeout == 45
        assert cfg.retries["total_max_attempts"] == 3
        assert cfg.retries["mode"] == "standard"
    finally:
        urllib3_conn.allowed_gai_family = original

def test_local_erasure_is_idempotent_and_does_not_follow_links(tmp_path, monkeypatch):
    jobs_root = tmp_path / "jobs"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr("app.platform.storage.workspace.tempfile.gettempdir", lambda: str(scratch))
    storage = LocalStorageAdapter(jobs_root)
    workspace = JobWorkspace(jobs_root, "job_1")
    workspace.ensure_dirs()
    sibling = jobs_root / "job_10"
    sibling.mkdir()
    marker = sibling / "keep.mp4"
    marker.write_bytes(b"keep")
    (workspace.job_dir / "escape").symlink_to(sibling, target_is_directory=True)
    remaining = scratch / "autoclipper_fetch_job_10_12345678"
    attributable = scratch / "autoclipper_fetch_job_1_12345678"
    remaining.mkdir()
    attributable.mkdir()
    (attributable / "source.mp4").write_bytes(b"scratch")

    storage.delete_job_storage("job_1")
    storage.delete_job_storage("job_1")
    assert not workspace.job_dir.exists()
    assert not attributable.exists()
    assert remaining.is_dir() and marker.is_file()

    (jobs_root / "job_1").symlink_to(sibling, target_is_directory=True)
    with pytest.raises(InvalidJobIdError):
        JobWorkspace(jobs_root, "job_1")
    storage.delete_job_storage("job_1")
    assert not (jobs_root / "job_1").is_symlink()
    assert marker.read_bytes() == b"keep"
    with pytest.raises(InvalidJobIdError):
        storage.delete_job_storage("../scratch")


@pytest.mark.parametrize("failure", [None, "missing_token", "looping_token", "delete_error", "relist", "sibling"])
def test_r2_erasure_paginates_verifies_and_invalidates_only_job_cache(tmp_path, monkeypatch, failure):
    fake = FakeS3Client(page_size=1)
    storage = R2StorageAdapter(
        account_id="acc", access_key_id="", secret_access_key="", bucket_name="bucket",
        s3_client=fake, jobs_dir=tmp_path / "jobs",
    )
    job_id, sibling = "job_1", "job_10"
    local_artifact = tmp_path / "jobs" / job_id / "leftover.mp4"
    local_artifact.parent.mkdir(parents=True)
    local_artifact.write_bytes(b"leftover")
    storage.save_file(job_id, "output/render.mp4", local_artifact)
    storage.save_file(sibling, "output/render.mp4", local_artifact)
    storage.write_json(job_id, "uploads/legacy.json", {})
    storage.write_json(job_id, "uploads/source.json", {})
    storage.write_json(job_id, "output/manifest.json", {})
    list_objects, delete_object = fake.list_objects_v2, fake.delete_object

    def broken_listing(**kwargs):
        if failure == "missing_token" and kwargs.get("ContinuationToken"):
            return {"IsTruncated": True}
        if failure == "looping_token" and kwargs.get("ContinuationToken"):
            return {"IsTruncated": True, "NextContinuationToken": kwargs["ContinuationToken"]}
        if failure == "sibling":
            return {"Contents": [{"Key": f"outputs/jobs/{sibling}/output/render.mp4"}]}
        return list_objects(**kwargs)

    def broken_delete(Bucket, Key):
        if Key.endswith("source.json"):
            if failure == "delete_error":
                return {"Errors": [{"Code": "AccessDenied"}]}
            if failure == "relist":
                return None
        return delete_object(Bucket=Bucket, Key=Key)

    if failure:
        with monkeypatch.context() as faults:
            faults.setattr(fake, "list_objects_v2", broken_listing)
            faults.setattr(fake, "delete_object", broken_delete)
            with pytest.raises(StorageCleanupError):
                storage.delete_job_storage(job_id)
        assert any(f"/{job_id}/" in key for key in fake.objects)
        assert job_id not in storage._artifact_cache
        assert all(key[0] != job_id for key in storage._uploaded_signatures)

    storage.delete_job_storage(job_id)
    storage.delete_job_storage(job_id)
    assert fake.list_calls >= 8
    assert set(fake.objects) == {f"outputs/jobs/{sibling}/output/render.mp4"}
    assert set(storage._artifact_cache) == {sibling}
    assert set(storage._uploaded_signatures) == {(sibling, "output/render.mp4")}
    assert not local_artifact.exists()
