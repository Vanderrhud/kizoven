"""Signed local media grants and single-range file streaming."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import stat
import time
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import BinaryIO, Iterator

from fastapi import Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import StreamingResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.platform.storage.workspace import (
    InvalidArtifactPathError,
    JobWorkspace,
    validate_artifact_rel_path,
    validate_job_id,
)

STREAM_PREFIX = "/api/media/stream/"
_POSTER_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
_SAFE_FILENAME = re.compile(r"[A-Za-z0-9_-]{1,129}\.mp4")
_BYTE_RANGE = re.compile(r"bytes=([0-9]*)-([0-9]*)", re.IGNORECASE)


class MediaCORSMiddleware:
    """Use anonymous CORS on signed streams and session CORS on other API routes."""

    def __init__(self, app: ASGIApp, *, origins: list[str]) -> None:
        self.stream_app = CORSMiddleware(
            app,
            allow_origins=["*"],
            allow_methods=["GET", "HEAD"],
            allow_headers=["Range"],
            expose_headers=["Accept-Ranges", "Content-Range", "Content-Disposition"],
        )
        self.app = CORSMiddleware(
            app,
            allow_origins=origins,
            allow_credentials="*" not in origins,
            allow_methods=["*"],
            allow_headers=["*"],
        ) if origins else app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith(STREAM_PREFIX):
            await self.stream_app(scope, receive, send)
        else:
            await self.app(scope, receive, send)


def validate_media_path(rel_path: str) -> str:
    clean_rel = validate_artifact_rel_path(rel_path)
    if clean_rel.split("/", 1)[0] == "attempts" or "\x00" in clean_rel:
        raise InvalidArtifactPathError("Invalid media path")
    return clean_rel


def resolve_local_media(jobs_dir: Path, job_id: str, rel_path: str) -> Path:
    workspace = JobWorkspace(jobs_dir, job_id)
    target = workspace.resolve_artifact_path(validate_media_path(rel_path))
    # An alias inside the workspace must also stay outside the staging namespace.
    validate_media_path(target.relative_to(workspace.job_dir).as_posix())
    return target


def media_content_type(rel_path: str, *, poster: bool) -> str:
    suffix = Path(rel_path).suffix.lower()
    if poster and suffix in _POSTER_TYPES:
        return _POSTER_TYPES[suffix]
    if not poster and suffix == ".mp4":
        return "video/mp4"
    raise InvalidArtifactPathError("Invalid media file type")


def safe_download_filename(title: str, clip_id: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", title)[:96].strip("-_") or "clip"
    safe_id = re.sub(r"[^A-Za-z0-9_-]+", "-", clip_id)[:32].strip("-_") or "media"
    return f"{stem}-{safe_id}.mp4"


def content_disposition(disposition: str, filename: str) -> str:
    return f'attachment; filename="{filename}"' if disposition == "attachment" else "inline"


@dataclass(frozen=True)
class MediaGrant:
    j: str
    p: str
    d: str
    f: str
    c: str
    exp: int

    def __post_init__(self) -> None:
        validate_job_id(self.j)
        if validate_media_path(self.p) != self.p or type(self.exp) is not int:
            raise ValueError("Invalid media grant claims")
        if self.d == "attachment":
            if self.c != "video/mp4" or not _SAFE_FILENAME.fullmatch(self.f):
                raise ValueError("Invalid attachment claims")
        elif self.d != "inline" or self.f != "":
            raise ValueError("Invalid inline claims")
        if self.c != media_content_type(self.p, poster=self.c != "video/mp4"):
            raise ValueError("Invalid media content type")


def _encode(raw: bytes) -> bytes:
    return base64.urlsafe_b64encode(raw).rstrip(b"=")


def sign_media_grant(grant: MediaGrant, key: bytes) -> str:
    payload = _encode(json.dumps(asdict(grant), separators=(",", ":")).encode())
    signature = _encode(hmac.digest(key, payload, hashlib.sha256))
    return b".".join((payload, signature)).decode("ascii")


def verify_media_grant(token: str, key: bytes) -> MediaGrant:
    try:
        payload, signature = token.encode("ascii").split(b".")
        expected = _encode(hmac.digest(key, payload, hashlib.sha256))
        if not hmac.compare_digest(signature, expected):
            raise ValueError("Invalid media grant signature")
        decoded = base64.b64decode(payload + b"=" * (-len(payload) % 4), altchars=b"-_", validate=True)
        grant = MediaGrant(**json.loads(decoded))
        if grant.exp <= time.time():
            raise ValueError("Expired media grant")
        return grant
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid or expired media grant") from exc


def _parse_range(header: str, size: int) -> tuple[int, int]:
    match = _BYTE_RANGE.fullmatch(header)
    if not match or not size:
        raise ValueError("Invalid byte range")
    first, last = match.groups()

    def offset(value: str) -> int:
        # Saturate very large offsets without hitting Python's integer conversion limit.
        digits = value.lstrip("0")
        return size if len(digits) > len(str(size)) else int(digits or "0")

    if not first:
        length = offset(last)
        if not length:
            raise ValueError("Invalid suffix byte range")
        return max(0, size - length), size - 1

    start = offset(first)
    end = min(offset(last), size - 1) if last else size - 1
    if start > end:
        raise ValueError("Unsatisfiable byte range")
    return start, end


class _MediaFileResponse(StreamingResponse):
    def __init__(
        self, file: BinaryIO, start: int, length: int, status_code: int, headers: dict[str, str]
    ) -> None:
        self.file = file
        super().__init__(self._read_slice(start, length), status_code=status_code, headers=headers)

    def _read_slice(self, start: int, remaining: int) -> Iterator[bytes]:
        self.file.seek(start)
        while remaining:
            chunk = self.file.read(min(remaining, 64 * 1024))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.file.close()


def local_media_response(
    jobs_dir: Path, target: Path, grant: MediaGrant, method: str, range_header: str | None
) -> Response:
    with ExitStack() as cleanup:
        file = cleanup.enter_context(_open_media_file(jobs_dir, target))
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise FileNotFoundError(target)
        size = info.st_size
        headers = {
            "Accept-Ranges": "bytes",
            "Access-Control-Allow-Origin": "*",
            "Cache-Control": "private, no-store",
            "Content-Type": grant.c,
            "Content-Disposition": content_disposition(grant.d, grant.f),
        }
        start, end, status_code = 0, size - 1, 200
        if range_header is not None:
            try:
                start, end = _parse_range(range_header, size)
            except ValueError:
                headers["Content-Range"] = f"bytes */{size}"
                return Response(status_code=416, headers=headers)
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            status_code = 206

        length = end - start + 1
        headers["Content-Length"] = str(length)
        if method == "HEAD" or not length:
            return Response(status_code=status_code, headers=headers)

        response = _MediaFileResponse(file, start, length, status_code=status_code, headers=headers)
        # The streaming response owns the file through completion or disconnect.
        cleanup.pop_all()
        return response


def _open_media_file(jobs_dir: Path, target: Path) -> BinaryIO:
    # Open relative to directory descriptors to keep the path confined if a
    # component is replaced by a symlink after workspace resolution.
    root = jobs_dir.resolve()
    parts = target.relative_to(root).parts
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as directories:
        parent = os.open(root, dir_flags)
        directories.callback(os.close, parent)
        for component in parts[:-1]:
            parent = os.open(component, dir_flags, dir_fd=parent)
            directories.callback(os.close, parent)
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        return os.fdopen(fd, "rb")
