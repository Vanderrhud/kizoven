"""Unit and PostgreSQL API coverage for resumable local and R2 uploads."""

from hashlib import md5, sha256
from io import BytesIO
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from app.platform.storage.workspace import InvalidArtifactPathError, JobWorkspace
from app.platform.storage.adapter import LocalStorageAdapter, R2StorageAdapter, build_object_key
from tests.test_storage_adapter import FakeS3Client


class MultipartS3(FakeS3Client):
    """Keep staged objects and in-progress parts separate, as R2 does."""

    def __init__(self):
        super().__init__()
        self.uploads = {}
        self.calls = []
        self.next_id = 0

    def create_multipart_upload(self, *, Bucket, Key, ContentType=None):
        self.next_id += 1
        upload_id = f"upload-{self.next_id}"
        self.uploads[upload_id] = {"key": Key, "content_type": ContentType, "parts": {}}
        self.calls.append(("create", Key, upload_id))
        return {"UploadId": upload_id}

    def generate_presigned_url(self, ClientMethod, Params, ExpiresIn=3600):
        self.calls.append(("sign", ClientMethod, Params, ExpiresIn))
        return super().generate_presigned_url(ClientMethod, Params, ExpiresIn)

    def put_part(self, upload_id, number, data):
        parts = self.uploads[upload_id]["parts"]
        etag = f'"{md5(data, usedforsecurity=False).hexdigest()}"'
        parts[number] = (data, etag)
        return etag

    def complete_multipart_upload(self, *, Bucket, Key, UploadId, MultipartUpload):
        self.calls.append(("complete", Key, UploadId, MultipartUpload))
        self._require_upload(Key, UploadId, "CompleteMultipartUpload")
        upload = self.uploads[UploadId]
        chunks = []
        for part in MultipartUpload["Parts"]:
            stored = upload["parts"].get(part["PartNumber"])
            if stored is None or stored[1] != part["ETag"]:
                raise ClientError({"Error": {"Code": "InvalidPart"}}, "CompleteMultipartUpload")
            chunks.append(stored[0])
        self.put_object(Bucket, Key, b"".join(chunks), upload["content_type"])
        part_digests = b"".join(
            bytes.fromhex(part["ETag"].strip('"')) for part in MultipartUpload["Parts"]
        )
        digest = md5(part_digests, usedforsecurity=False).hexdigest()
        self.objects[Key]["ETag"] = f'"{digest}-{len(chunks)}"'
        del self.uploads[UploadId]
        return {"Key": Key}

    def abort_multipart_upload(self, *, Bucket, Key, UploadId):
        self.calls.append(("abort", Key, UploadId))
        self._require_upload(Key, UploadId, "AbortMultipartUpload")
        del self.uploads[UploadId]

    def _require_upload(self, key, upload_id, operation):
        if upload_id not in self.uploads or self.uploads[upload_id]["key"] != key:
            raise ClientError({"Error": {"Code": "NoSuchUpload"}}, operation)

    def list_multipart_uploads(self, *, Bucket, Prefix, KeyMarker="", UploadIdMarker=""):
        self.calls.append(("list_multipart", Prefix))
        uploads = sorted(
            (upload["key"], upload_id) for upload_id, upload in self.uploads.items()
            if upload["key"].startswith(Prefix) and (upload["key"], upload_id) > (KeyMarker, UploadIdMarker)
        )
        if not uploads:
            return {}
        key, upload_id = uploads[0]
        return {
            "Uploads": [{"Key": key, "UploadId": upload_id}], "IsTruncated": len(uploads) > 1,
            "NextKeyMarker": key, "NextUploadIdMarker": upload_id,
        }

    def head_object(self, Bucket, Key):
        self.calls.append(("head", Key))
        response = super().head_object(Bucket, Key)
        return {"ContentLength": len(response["Body"]), **response}

    def get_object(self, Bucket, Key):
        return {"Body": BytesIO(self.objects[Key]["Body"])}

    def copy_object(self, *, Bucket, Key, CopySource):
        self.calls.append(("copy", CopySource["Key"], Key))
        source = self.objects[CopySource["Key"]]
        self.put_object(Bucket, Key, source["Body"], source["ContentType"])

    def delete_object(self, Bucket, Key):
        self.calls.append(("delete", Key))
        super().delete_object(Bucket, Key)


def _r2_adapter(s3, jobs_dir=None):
    return R2StorageAdapter(
        account_id="test", access_key_id="", secret_access_key="", bucket_name="test",
        s3_client=s3, jobs_dir=jobs_dir,
    )


def test_unit_workspace_staging_paths_and_listings(tmp_path):
    ws = JobWorkspace(tmp_path, "job-one")
    part = ws.resolve_upload_part_path("upload-a", 2)
    assert ws.upload_staging_root == ws.job_dir / "uploads/.staging"
    assert part == ws.upload_staging_root / "upload-a/part_00002.bin"
    part.parent.mkdir(parents=True)
    part.write_bytes(b"part")
    attempt = ws.attempt_dir("attempt-a")
    attempt.mkdir(parents=True)
    (attempt / "test.json").touch()
    (ws.uploads_dir / "alias.bin").symlink_to(part)
    (ws.uploads_dir / "ready.mp4").touch()
    assert ws.list_artifacts() == ["uploads/ready.mp4"]
    assert LocalStorageAdapter(tmp_path).list_files("job-one") == ["uploads/ready.mp4"]
    ws.cleanup_upload_staging_dir("upload-a")
    ws.cleanup_upload_staging_dir("upload-a")
    assert not part.parent.exists()


@pytest.mark.parametrize("unsafe_path", ["uploads", "staging", "session", "part"])
def test_unit_workspace_rejects_symlinks_and_traversal(tmp_path, unsafe_path):
    ws = JobWorkspace(tmp_path / "jobs", "job-one")
    outside = tmp_path / "outside"
    outside.mkdir()
    kept = outside / "keep.bin"
    kept.write_bytes(b"kept")
    staging = ws.upload_staging_root / "upload-a"
    if unsafe_path == "uploads":
        ws.job_dir.mkdir(parents=True)
        ws.uploads_dir.symlink_to(outside, target_is_directory=True)
    elif unsafe_path == "staging":
        ws.uploads_dir.mkdir(parents=True)
        ws.upload_staging_root.symlink_to(outside, target_is_directory=True)
    elif unsafe_path == "session":
        sibling = ws.upload_staging_root / "upload-b"
        sibling.mkdir(parents=True)
        staging.symlink_to(sibling, target_is_directory=True)
    else:
        staging.mkdir(parents=True)
        (staging / "part_00001.bin").symlink_to(kept)
    for upload_id in ("", "../outside", "a/b", r"a\b"):
        with pytest.raises(InvalidArtifactPathError):
            ws.upload_staging_dir(upload_id)
    with pytest.raises(InvalidArtifactPathError):
        ws.resolve_upload_part_path("upload-a", 0)
    with pytest.raises(InvalidArtifactPathError):
        ws.resolve_upload_part_path("upload-a", 1)
    if unsafe_path != "part":
        with pytest.raises(InvalidArtifactPathError):
            ws.cleanup_upload_staging_dir("upload-a")
    assert kept.read_bytes() == b"kept"


def test_unit_local_assembly_streams_and_only_promotes_verified_bytes(tmp_path):
    storage = LocalStorageAdapter(tmp_path)
    ws = JobWorkspace(tmp_path, "job-one")
    chunk, tail = b"x" * (1024 * 1024 + 2), b"tail"
    expected = chunk + tail
    target = ws.uploads_dir / "source.mp4"
    size, digest = storage.write_upload_part("job-one", "upload-a", 1, BytesIO(chunk), len(chunk))
    assert (size, digest) == (len(chunk), sha256(chunk).hexdigest())
    with pytest.raises(ValueError, match="part 2 is missing"):
        storage.assemble_and_promote_upload("job-one", "upload-a", target.name, 2, len(expected))
    assert not target.exists()

    storage.write_upload_part("job-one", "upload-a", 2, BytesIO(tail), len(tail))
    for invalid in (b"short"[:2], b"too long"):
        with pytest.raises(ValueError, match="part size"):
            storage.write_upload_part("job-one", "upload-a", 2, BytesIO(invalid), len(tail))
    assert ws.resolve_upload_part_path("upload-a", 2).read_bytes() == tail
    assert storage.list_files("job-one") == []
    target.write_bytes(b"previous")
    with pytest.raises(ValueError, match="size"):
        storage.assemble_and_promote_upload("job-one", "upload-a", target.name, 2, len(expected) - 1)
    with pytest.raises(ValueError, match="SHA-256"):
        storage.assemble_and_promote_upload("job-one", "upload-a", target.name, 2, len(expected), "0" * 64)
    assert target.read_bytes() == b"previous"
    assert list(ws.uploads_dir.glob(".tmp_*")) == []

    expected_sha = sha256(expected).hexdigest()
    assert storage.assemble_and_promote_upload(
        "job-one", "upload-a", target.name, 2, len(expected), expected_sha,
    ) == (len(expected), expected_sha)
    assert target.read_bytes() == expected
    assert not ws.upload_staging_dir("upload-a").exists()


def test_unit_r2_multipart_promotion_and_staging_visibility():
    s3 = MultipartS3()
    storage = _r2_adapter(s3)
    job_id, staging, target = "job-one", "uploads/.staging/one/episode.mp4", "uploads/episode.mp4"
    staging_key = build_object_key(job_id, staging)
    target_key = build_object_key(job_id, target)
    upload_id = storage.create_multipart_upload(job_id, staging)
    assert s3.uploads[upload_id]["content_type"] == "video/mp4"
    url = storage.get_presigned_upload_part_url(job_id, staging, upload_id, 1, 300)
    assert "method=upload_part" in url
    assert s3.calls[-1] == (
        "sign", "upload_part",
        {"Bucket": "test", "Key": staging_key, "UploadId": upload_id, "PartNumber": 1}, 300,
    )
    etag = s3.put_part(upload_id, 1, b"video")
    parts = [{"PartNumber": 1, "ETag": etag}]
    storage.complete_multipart_upload(job_id, staging, upload_id, parts)
    assert storage.complete_multipart_upload(job_id, staging, upload_id, parts) == {}
    storage.abort_multipart_upload(job_id, staging, upload_id)
    assert storage.list_files(job_id) == []
    storage.update_artifact_cache(job_id, [staging])
    assert storage.list_files(job_id) == []
    with pytest.raises(ValueError, match="size"):
        storage.verify_and_promote_upload(job_id, staging, target, 4)
    with pytest.raises(ValueError, match="SHA-256"):
        storage.verify_and_promote_upload(job_id, staging, target, 5, expected_sha256="0" * 64)
    assert target_key not in s3.objects
    assert storage.verify_and_promote_upload(
        job_id, staging, target, 5, expected_sha256=sha256(b"video").hexdigest()
    ) == 5
    assert s3.objects[target_key]["Body"] == b"video"
    assert staging_key not in s3.objects
    assert storage.list_files(job_id) == [target]
    assert s3.calls[-3:] == [("head", staging_key), ("copy", staging_key, target_key), ("delete", staging_key)]


def test_unit_r2_cleanup_aborts_only_matching_job_and_paginates():
    s3 = MultipartS3()
    storage = _r2_adapter(s3)
    for job_id in ("job-one", "job-two"):
        for upload in ("one", "two"):
            staging = f"uploads/.staging/{upload}/episode.mp4"
            storage.create_multipart_upload(job_id, staging)
            s3.put_object("test", build_object_key(job_id, staging), b"incomplete")
    storage.delete_job_storage("job-one")
    assert s3.calls.count(("list_multipart", "temp/jobs/job-one/")) == 2
    assert len(s3.uploads) == 2
    assert all(record["key"].startswith("temp/jobs/job-two/") for record in s3.uploads.values())
    assert len(s3.objects) == 2
    assert all(key.startswith("temp/jobs/job-two/") for key in s3.objects)


def test_unit_r2_large_promotion_uses_managed_server_side_copy(monkeypatch):
    s3 = MultipartS3()
    storage = _r2_adapter(s3)
    job_id, staging, target = "job-one", "uploads/.staging/one/episode.mp4", "uploads/episode.mp4"
    size = 6 * 1024**3
    s3.head_object = Mock(return_value={"ContentLength": size, "ContentType": "video/mp4"})
    copy = Mock()
    monkeypatch.setattr(s3, "copy", copy, raising=False)
    assert storage.verify_and_promote_upload(job_id, staging, target, size) == size
    assert copy.call_args.args == (
        {"Bucket": "test", "Key": build_object_key(job_id, staging)}, "test", build_object_key(job_id, target)
    )
    assert copy.call_args.kwargs["ExtraArgs"] == {"ContentType": "video/mp4"}


@pytest.fixture
def upload_api(tmp_path):
    from tests.test_api import _make_app, _make_authed_client

    app = _make_app(tmp_path)
    app.state.runner.embedded_worker = False
    try:
        client, user = _make_authed_client(app)
        yield app, client, user
    finally:
        app.state.repo.close()


@pytest.fixture
def r2_api(upload_api):
    app, client, user = upload_api
    s3 = MultipartS3()
    app.state.storage = app.state.runner.storage = _r2_adapter(s3, app.state.runner.jobs_dir)
    app.state.settings.r2_min_part_size_bytes = 3
    return app, client, user, s3


def _create_job(client, *, source_type="uploaded_media", source_uri="original.mp4", **kwargs):
    response = client.post("/api/jobs", json={"source_type": source_type, "source_uri": source_uri, **kwargs})
    assert response.status_code == 201, response.text
    return response.json()["job_id"]


def _init(client, job_id, *, total=6, chunk=4, filename="episode.mp4", **kwargs):
    response = client.post(f"/api/jobs/{job_id}/uploads", json={
        "filename": filename, "total_size_bytes": total, "chunk_size_bytes": chunk, **kwargs,
    })
    assert response.status_code == 201, response.text
    receipt = response.json()
    return f"/api/jobs/{job_id}/uploads/{receipt['upload_id']}", receipt


def test_local_out_of_order_resume_seal_and_engine_gate(upload_api):
    app, client, _ = upload_api
    job_id = _create_job(client)
    job_url = f"/api/jobs/{job_id}"
    expected = sha256(b"abcdef").hexdigest()
    url, upload = _init(client, job_id, expected_sha256=expected.upper())
    assert upload["status"] == "uploading"
    assert upload["backend"] == "local"
    assert upload["total_parts"] == 2
    assert upload["expected_sha256"] == expected
    assert client.get(url).json()["missing_parts"] == [1, 2]
    for endpoint in ("enqueue", "run-all", "run/ingestor"):
        blocked = client.post(f"{job_url}/{endpoint}")
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["detail"] == "Upload session must be completed or aborted before processing can start"
    assert client.post(f"{job_url}/upload-url", json={}).status_code == 409
    assert client.put(f"{job_url}/upload-local", content=b"legacy").status_code == 409
    grant = client.post(f"{url}/parts/2/url").json()
    assert grant["upload_url"] == f"{url}/parts/2"
    assert grant["size_bytes"] == 2
    first = client.put(grant["upload_url"], content=b"ef")
    assert first.status_code == 200, first.text
    assert client.put(grant["upload_url"], content=b"ef").json() == first.json()
    inspected = client.get(url).json()
    assert inspected["missing_parts"] == [1]
    assert inspected["uploaded_parts"]["2"]["size_bytes"] == 2

    ws = JobWorkspace(app.state.runner.jobs_dir, job_id)
    staged = ws.resolve_upload_part_path(upload["upload_id"], 2)
    assert staged.read_bytes() == b"ef"
    assert app.state.runner.storage.list_files(job_id) == []
    staged_url = f"{job_url}/artifacts/{staged.relative_to(ws.job_dir).as_posix()}"
    assert client.get(staged_url).status_code == 404
    (ws.uploads_dir / "alias.mp4").symlink_to(staged)
    assert client.get(f"{job_url}/artifacts/uploads/alias.mp4").status_code == 404
    assert client.put(f"{url}/parts/1", content=b"abcd").status_code == 200
    completed = client.post(f"{url}/complete", json={"sha256": expected})
    assert completed.status_code == 200, completed.text
    sealed = completed.json()
    assert sealed["status"] == "sealed"
    assert sealed["missing_parts"] == []
    assert sealed["verified_size_bytes"] == 6
    assert sealed["verified_sha256"] == expected
    assert (ws.uploads_dir / "episode.mp4").read_bytes() == b"abcdef"
    assert not staged.parent.exists()
    job = app.state.repo.get_job(job_id)
    assert job["source_uri"] == "uploads/episode.mp4"
    assert job["upload_fingerprint"] == expected
    assert client.get(f"{job_url}/artifacts/uploads/episode.mp4").content == b"abcdef"
    assert client.post(f"{url}/complete").json() == sealed

    assert client.delete(url).status_code == 409
    assert client.put(f"{url}/parts/1", content=b"abcd").status_code == 409
    assert client.post(f"{url}/parts/1/url").status_code == 409
    assert client.post(f"{url}/parts/1/ack", json={"etag": "a", "size_bytes": 4}).status_code == 409
    assert client.post(f"{job_url}/uploads", json={"filename": "another.mp4", "total_size_bytes": 1}).status_code == 409
    assert client.post(f"{job_url}/upload-url", json={}).status_code == 409
    assert client.put(f"{job_url}/upload-local", content=b"overwrite").status_code == 409
    enqueued = client.post(f"{job_url}/enqueue")
    assert enqueued.status_code == 202, enqueued.text
    assert enqueued.json()["status"] == "queued"
    assert client.get(url).json() == sealed
    assert client.post(f"{url}/complete").json() == sealed


def test_local_invalid_size_missing_parts_and_mismatched_checksum(upload_api):
    app, client, _ = upload_api
    job_id = _create_job(client)
    url, _ = _init(client, job_id, sha256="0" * 64)
    assert client.put(f"{url}/parts/0", content=b"abcd").status_code == 400
    assert client.post(f"{url}/parts/3/url").status_code == 400
    assert client.put(f"{url}/parts/1", content=b"abc").status_code == 400
    assert client.put(f"{url}/parts/2", content=b"toolong").status_code == 400
    assert client.get(url).json()["missing_parts"] == [1, 2]
    assert client.post(f"{url}/complete").status_code == 400
    assert client.put(f"{url}/parts/1", content=b"abcd").status_code == 200
    assert client.put(f"{url}/parts/2", content=b"ef").status_code == 200
    mismatch = client.post(f"{url}/complete")
    assert mismatch.status_code == 400
    assert "SHA-256" in mismatch.json()["detail"]
    assert app.state.runner.storage.list_files(job_id) == []
    assert client.get(url).json()["status"] == "uploading"
    assert app.state.repo.has_unsealed_upload_session(job_id)
    assert not app.state.repo.has_sealed_upload_session(job_id)


def test_abort_cleans_staging_allows_fresh_session_then_legacy_enqueue(upload_api):
    app, client, _ = upload_api
    job_id = _create_job(client)
    job_url = f"/api/jobs/{job_id}"
    url, upload = _init(client, job_id)
    request = {"filename": "episode.mp4", "total_size_bytes": 1}
    assert client.post(f"{job_url}/uploads", json=request).status_code == 409
    assert client.put(f"{url}/parts/2", content=b"ef").status_code == 200
    ws = JobWorkspace(app.state.runner.jobs_dir, job_id)
    stage = ws.upload_staging_dir(upload["upload_id"])
    assert stage.is_dir()
    aborted = client.delete(url)
    assert aborted.status_code == 200, aborted.text
    assert aborted.json()["status"] == "aborted"
    assert client.delete(url).json() == aborted.json()
    assert not stage.exists()

    second_url, second = _init(client, job_id)
    assert second["upload_id"] != upload["upload_id"]
    assert client.delete(second_url).status_code == 200
    assert client.post(f"{job_url}/upload-url", json={"filename": "original.mp4"}).status_code == 200
    assert client.put(f"{job_url}/upload-local", params={"filename": "original.mp4"}, content=b"old").status_code == 200
    assert (ws.uploads_dir / "original.mp4").read_bytes() == b"old"
    assert client.post(f"{job_url}/enqueue").status_code == 202
    assert client.post(f"{job_url}/uploads", json=request).status_code == 409
    assert client.get(second_url).status_code == 409


def test_upload_owner_source_and_size_validation(upload_api):
    from fastapi.testclient import TestClient
    from tests.test_api import _make_authed_client

    app, client, _ = upload_api
    other, _ = _make_authed_client(app, email="other@example.com")
    job_id = _create_job(client)
    job_url = f"/api/jobs/{job_id}"
    request = {"filename": "episode.mp4", "total_size_bytes": 1}
    assert TestClient(app).post(f"{job_url}/uploads", json=request).status_code == 401
    assert other.post(f"{job_url}/uploads", json=request).status_code == 404
    assert client.post("/api/jobs/missing/uploads", json=request).status_code == 404
    youtube = _create_job(client, source_type="youtube_url", source_uri="https://youtu.be/owned")
    assert client.post(f"/api/jobs/{youtube}/uploads", json=request).status_code == 400
    for filename in ("../episode.mp4", "sub/file.mp4", ".staging"):
        assert client.post(f"{job_url}/uploads", json={**request, "filename": filename}).status_code == 400
    for fields in ({"total_size_bytes": 0}, {"chunk_size_bytes": 0}, {"expected_sha256": "g" * 64}):
        assert client.post(f"{job_url}/uploads", json={**request, **fields}).status_code == 422
    assert client.post(f"{job_url}/uploads", json={
        **request, "total_size_bytes": 10_001, "chunk_size_bytes": 1,
    }).status_code == 400
    created = client.post(f"{job_url}/uploads", json={**request, "total_size_bytes": 8 * 1024**2 * 10_000})
    assert created.status_code == 201, created.text
    assert created.json()["total_parts"] == 10_000
    assert created.json()["chunk_size_bytes"] == 8 * 1024**2
    url = f"{job_url}/uploads/{created.json()['upload_id']}"
    assert client.get(f"{job_url}/uploads/unknown").status_code == 404
    assert other.get(url).status_code == 404
    assert other.post(f"{url}/parts/1/url").status_code == 404
    assert other.put(f"{url}/parts/1", content=b"a").status_code == 404
    assert other.post(f"{url}/parts/1/ack", json={"etag": "a", "size_bytes": 1}).status_code == 404
    assert other.post(f"{url}/complete").status_code == 404
    assert other.delete(url).status_code == 404
    assert client.delete(url).status_code == 200

    # Session sizes retain client values even above the native SQL integer ranges.
    large_chunk = 8 * 1024**3
    wide_url, wide = _init(client, job_id, total=2 * large_chunk, chunk=large_chunk)
    assert wide["chunk_size_bytes"] == large_chunk
    assert client.post(f"{wide_url}/parts/1/url").json()["size_bytes"] == large_chunk
    assert client.delete(wide_url).status_code == 200
    giant_size = 2**63 + 1
    _, giant = _init(client, job_id, total=giant_size, chunk=giant_size)
    assert giant["total_parts"] == 1
    assert giant["expected_size_bytes"] == giant["chunk_size_bytes"] == giant_size


def test_repository_session_transitions_and_job_cascade(upload_api):
    from app.tools.clipper.db import JobStateConflictError

    app, client, user = upload_api
    repo = app.state.repo
    job_id = _create_job(client, upload_fingerprint="existing-verified-reference")
    params = dict(
        job_id=job_id, user_id=user.user_id, filename="verified.mp4", backend="local",
        staging_key="uploads/.staging/repository", target_source_uri="uploads/verified.mp4",
        expected_size_bytes=1, chunk_size_bytes=1, total_parts=1,
    )
    assert repo.create_upload_session(upload_id="repository", **params)["missing_parts"] == [1]
    assert repo.get_upload_session(job_id, "repository", user_id="different-owner") is None
    assert repo.has_unsealed_upload_session(job_id)
    with pytest.raises(JobStateConflictError):
        repo.create_upload_session(upload_id="conflict", **params)
    with repo.locked_job(job_id, user_id=user.user_id) as (conn, _):
        part = repo.record_upload_part(conn, job_id, "repository", part_number=1, size_bytes=1, etag="tag")
        assert part["missing_parts"] == []
        assert repo.list_active_upload_sessions(job_id, conn)[0]["upload_id"] == "repository"
        receipt = repo.seal_upload_session(conn, job_id, "repository", verified_size_bytes=1, verified_sha256="a" * 64)
        assert receipt["sealed_at"]
        assert repo.has_sealed_upload_session(job_id, conn)
        assert not repo.has_unsealed_upload_session(job_id, conn)
        assert not repo.list_active_upload_sessions(job_id, conn)
    assert repo.get_job(job_id)["upload_fingerprint"] == "existing-verified-reference"
    with pytest.raises(JobStateConflictError), repo.locked_job(job_id) as (conn, _):
        repo.record_upload_part(conn, job_id, "repository", part_number=1, size_bytes=1, etag="changed")
    assert client.delete(f"/api/jobs/{job_id}").status_code == 200
    assert repo.get_upload_session(job_id, "repository") is None


def test_r2_multipart_resume_ack_explicit_etags_and_promotion(r2_api):
    app, client, _, s3 = r2_api
    job_id = _create_job(client)
    job_url = f"/api/jobs/{job_id}"
    assert client.post(f"{job_url}/uploads", json={
        "filename": "episode.mp4", "total_size_bytes": 6, "chunk_size_bytes": 2,
    }).status_code == 400
    sha = sha256(b"abcdefg").hexdigest()
    url, upload = _init(client, job_id, total=7, chunk=3, expected_sha256=sha)
    upload_id, staged = next(iter(s3.uploads.items()))
    staging_key = staged["key"]
    target_key = build_object_key(job_id, "uploads/episode.mp4")
    assert upload["backend"] == "r2"
    assert client.get(url).json()["missing_parts"] == [1, 2, 3]
    assert client.put(f"{url}/parts/1", content=b"abc").status_code == 400
    grant = client.post(f"{url}/parts/2/url")
    assert grant.status_code == 200, grant.text
    assert "method=upload_part" in grant.json()["upload_url"]
    assert s3.calls[-1][2]["UploadId"] == upload_id
    with app.state.repo.locked_job(job_id) as (_, job):
        assert job["r2_put_expires_at"] is not None

    etags = {n: s3.put_part(upload_id, n, data) for n, data in ((3, b"g"), (2, b"def"), (1, b"abc"))}
    assert client.post(f"{url}/parts/2/ack", json={"etag": etags[2], "size_bytes": 2}).status_code == 400
    ack = client.post(f"{url}/parts/2/ack", json={"etag": etags[2], "size_bytes": 3})
    assert ack.status_code == 200, ack.text
    assert client.get(url).json()["missing_parts"] == [1, 3]
    assert ack.json()["uploaded_parts"]["2"]["etag"] == etags[2]
    assert client.post(f"{url}/complete").status_code == 400
    completed = client.post(f"{url}/complete", json={"parts": [
        {"part_number": 3, "etag": etags[3]}, {"PartNumber": 1, "ETag": etags[1]},
    ]})
    assert completed.status_code == 200, completed.text
    assert completed.json()["verified_size_bytes"] == 7
    assert completed.json()["verified_sha256"] == sha
    assert completed.json()["missing_parts"] == []
    assert s3.objects[target_key]["Body"] == b"abcdefg"
    assert staging_key not in s3.objects
    assert upload_id not in s3.uploads
    assert app.state.repo.get_job(job_id)["source_uri"] == target_key
    assert app.state.runner.storage.list_files(job_id) == ["uploads/episode.mp4"]
    private_path = staging_key.split(f"temp/jobs/{job_id}/", 1)[1]
    assert client.get(f"{job_url}/artifacts/{private_path}").status_code == 404
    assert client.post(f"{url}/complete").json() == completed.json()
    calls = [call for call in s3.calls if call[0] == "complete"]
    assert len(calls) == 1
    assert [part["PartNumber"] for part in calls[0][3]["Parts"]] == [1, 2, 3]


@pytest.mark.parametrize("wrong", ["size", "checksum"])
def test_r2_verification_failure_leaves_upload_unsealed_and_abort_removes_object(r2_api, wrong):
    _, client, _, s3 = r2_api
    job_id = _create_job(client)
    checksum = "0" * 64 if wrong == "checksum" else None
    url, _ = _init(client, job_id, total=4, chunk=4, expected_sha256=checksum)
    upload_id, staged = next(iter(s3.uploads.items()))
    etag = s3.put_part(upload_id, 1, b"bad" if wrong == "size" else b"bad!")
    assert client.post(f"{url}/parts/1/ack", json={"etag": etag, "size_bytes": 4}).status_code == 200
    response = client.post(f"{url}/complete")
    assert response.status_code == 400, response.text
    assert staged["key"] in s3.objects
    assert build_object_key(job_id, "uploads/episode.mp4") not in s3.objects
    assert client.get(url).json()["status"] == "uploading"
    assert client.delete(url).status_code == 200
    assert staged["key"] not in s3.objects


def test_r2_abort_and_job_delete_abort_tracked_multipart_without_listing(r2_api, monkeypatch):
    app, client, _, s3 = r2_api
    job_id = _create_job(client)
    first_url, _ = _init(client, job_id)
    first_id = next(iter(s3.uploads))
    assert client.delete(first_url).status_code == 200
    assert first_id not in s3.uploads
    _, second = _init(client, job_id)
    second_id = next(iter(s3.uploads))
    key = s3.uploads[second_id]["key"]
    monkeypatch.setattr(s3, "list_multipart_uploads", None)
    deleted = client.delete(f"/api/jobs/{job_id}")
    assert deleted.status_code == 200, deleted.text
    assert ("abort", key, second_id) in s3.calls
    assert not s3.uploads
    assert app.state.repo.get_upload_session(job_id, second["upload_id"]) is None


def test_r2_completion_retries_after_seal_transaction_rolls_back(r2_api, monkeypatch):
    from app.tools.clipper.db import JobStateConflictError

    app, client, _, s3 = r2_api
    job_id = _create_job(client)
    url, _ = _init(client, job_id, total=1, chunk=1)
    upload_id, staged = next(iter(s3.uploads.items()))
    etag = s3.put_part(upload_id, 1, b"x")
    payload = {"parts": [{"part_number": 1, "etag": etag}]}
    seal = app.state.repo.seal_upload_session

    def fail_seal(*args, **kwargs):
        raise JobStateConflictError("Simulated seal transaction failure")

    with monkeypatch.context() as patch:
        patch.setattr(app.state.repo, "seal_upload_session", fail_seal)
        assert client.post(f"{url}/complete", json=payload).status_code == 409

    assert staged["key"] in s3.objects
    assert client.get(url).json()["missing_parts"] == [1]
    assert client.post(f"{url}/complete", json={
        "parts": [{"part_number": 1, "etag": "0" * 32}],
    }).status_code == 400
    assert app.state.repo.seal_upload_session == seal
    completed = client.post(f"{url}/complete", json=payload)
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "sealed"
    assert staged["key"] not in s3.objects


def test_legacy_r2_grant_stays_compatible_and_fences_resumable_promotion(r2_api):
    _, client, _, s3 = r2_api
    job_id = _create_job(client, source_uri="episode.mp4")
    job_url = f"/api/jobs/{job_id}"
    grant = client.post(f"{job_url}/upload-url", json={"filename": "episode.mp4"})
    assert grant.status_code == 200, grant.text
    assert "method=put_object" in grant.json()["upload_url"]
    target_key = grant.json()["object_key"]
    s3.put_object("test", target_key, b"legacy")
    url, _ = _init(client, job_id, total=1, chunk=1)
    upload_id = next(iter(s3.uploads))
    etag = s3.put_part(upload_id, 1, b"x")
    payload = {"parts": [{"part_number": 1, "etag": etag}]}
    assert client.post(f"{url}/complete", json=payload).status_code == 409
    assert s3.objects[target_key]["Body"] == b"legacy"
    assert client.delete(url).status_code == 200
    new_url, _ = _init(client, job_id, filename="resumed.mp4", total=1, chunk=1)
    upload_id = next(iter(s3.uploads))
    etag = s3.put_part(upload_id, 1, b"x")
    assert client.post(f"{new_url}/complete", json={
        "parts": [{"part_number": 1, "etag": etag}],
    }).status_code == 200
    assert s3.objects[build_object_key(job_id, "uploads/resumed.mp4")]["Body"] == b"x"
    assert s3.objects[target_key]["Body"] == b"legacy"
