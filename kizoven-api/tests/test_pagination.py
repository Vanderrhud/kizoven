"""Cursor codec and PostgreSQL-backed Assets Library pagination tests."""

import base64
import json
from unittest.mock import Mock

import pytest

from app.tools.clipper.db import (
    InvalidPaginationCursorError,
    decode_pagination_cursor,
    encode_pagination_cursor,
)


CREATED_AT = "2026-12-15T12:00:00+00:00"
OLDER_CREATED_AT = "2026-12-14T12:00:00+00:00"
JOB_ORDER = ["page_d", "page_c", "page_b", "page_a", "page_z"]
CLIP_ORDER = [
    ("page_d", "clip_04"),
    ("page_d", "clip_03"),
    ("page_d", "clip_02"),
    ("page_d", "clip_01"),
    ("page_b", "clip_03"),
    ("page_b", "clip_01"),
    ("page_d", "clip_05"),
]
JOB_CLIP_ORDER = ["clip_01", "clip_02", "clip_03", "clip_04", "clip_05"]


def _base64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _json_token(payload) -> str:
    return _base64(json.dumps(payload).encode("utf-8"))


@pytest.mark.parametrize(
    ("kind", "fields"),
    [
        ("jobs", {"created_at": CREATED_AT, "job_id": "page_a"}),
        ("clips", {"created_at": CREATED_AT, "job_id": "page_a", "clip_id": "clip_01"}),
        ("job_clips", {"job_id": "page_a", "clip_id": "clip_01"}),
    ],
)
def test_codec_round_trip(kind, fields):
    token = encode_pagination_cursor(kind, **fields)
    assert all(c.isascii() and (c.isalnum() or c in "-_") for c in token)
    expected = {"v": 1, "kind": kind, **fields}
    assert json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))) == expected
    scope = {"job_id": fields["job_id"]} if kind == "job_clips" else {}
    assert decode_pagination_cursor(token, expected_kind=kind, **scope) == expected


@pytest.mark.parametrize(
    "token",
    [
        "",
        "a",
        "%%%bad_token%%% ",
        "e30=",
        _base64(b"\xff"),
        _base64(b'{"v":'),
        _base64(b"[" * 2000),
        _json_token([]),
        _json_token(None),
        encode_pagination_cursor("jobs", job_id="page_a", created_at=CREATED_AT) + "!",
    ],
)
def test_codec_rejects_corrupted_tokens(token):
    with pytest.raises(InvalidPaginationCursorError):
        decode_pagination_cursor(token, expected_kind="jobs")


@pytest.mark.parametrize("version", [None, 0, 2, True, 1.0, "1"])
def test_codec_rejects_invalid_version(version):
    token = _json_token({"v": version, "kind": "jobs", "created_at": CREATED_AT, "job_id": "page_a"})
    with pytest.raises(InvalidPaginationCursorError):
        decode_pagination_cursor(token, expected_kind="jobs")


@pytest.mark.parametrize("missing", ["v", "kind", "created_at", "job_id", "clip_id"])
def test_codec_rejects_missing_fields(missing):
    payload = {
        "v": 1, "kind": "clips", "created_at": CREATED_AT, "job_id": "page_a", "clip_id": "clip_01"
    }
    del payload[missing]
    with pytest.raises(InvalidPaginationCursorError):
        decode_pagination_cursor(_json_token(payload), expected_kind="clips")


@pytest.mark.parametrize("field", ["created_at", "job_id", "clip_id"])
@pytest.mark.parametrize("value", ["", None, 3, False, [], "\x00", "\ud800"])
def test_codec_rejects_invalid_key_types_and_values(field, value):
    payload = {
        "v": 1, "kind": "clips", "created_at": CREATED_AT, "job_id": "page_a", "clip_id": "clip_01"
    }
    payload[field] = value
    with pytest.raises(InvalidPaginationCursorError):
        decode_pagination_cursor(_json_token(payload), expected_kind="clips")


@pytest.mark.parametrize("kind", ["unknown", "job_clips", "clips", 1, ["jobs"]])
def test_codec_rejects_invalid_or_mismatched_kind(kind):
    token = _json_token({"v": 1, "kind": kind, "created_at": CREATED_AT, "job_id": "page_a"})
    with pytest.raises(InvalidPaginationCursorError):
        decode_pagination_cursor(token, expected_kind="jobs")


@pytest.mark.parametrize("job_id", ["page_b", None])
def test_codec_rejects_wrong_job_scope(job_id):
    token = encode_pagination_cursor("job_clips", job_id="page_a", clip_id="clip_01")
    with pytest.raises(InvalidPaginationCursorError):
        decode_pagination_cursor(token, expected_kind="job_clips", job_id=job_id)


@pytest.fixture
def pagination_data(tmp_path):
    from fastapi.testclient import TestClient

    from tests.test_api import _issue_auth_cookies, _make_app

    app = _make_app(tmp_path)
    repo = app.state.repo
    try:
        cookies, owner = _issue_auth_cookies(app, credits=0)
        _, other = _issue_auth_cookies(app, email="other@example.com", credits=0)
        for job_id in ("page_b", "page_z", "page_d", "page_a", "page_c", "page_other"):
            user_id = other.user_id if job_id == "page_other" else owner.user_id
            repo.create_job(
                job_id=job_id,
                source_type="uploaded_media",
                source_uri=f"{job_id}.mp4",
                title=job_id,
                block_defaults=[],
                user_id=user_id,
            )
            with repo._connect() as conn:
                conn.execute(
                    "UPDATE jobs SET created_at = %s WHERE job_id = %s",
                    (OLDER_CREATED_AT if job_id == "page_z" else CREATED_AT, job_id),
                )

        for job_id, user_id, clip_ids in (
            ("page_d", owner.user_id, ("clip_02", "clip_05", "clip_01", "clip_04", "clip_03")),
            ("page_b", owner.user_id, ("clip_01", "clip_03")),
            ("page_other", other.user_id, ("clip_03",)),
        ):
            repo.save_job_clips(
                job_id,
                user_id,
                [
                    {
                        "clip_id": clip_id,
                        "video_key": f"{clip_id}.mp4",
                        "subtitle_key": f"{clip_id}.ass",
                        "created_at": OLDER_CREATED_AT if clip_id == "clip_05" else CREATED_AT,
                    }
                    for clip_id in clip_ids
                ],
            )

        with repo._connect() as conn:
            conn.execute(
                """INSERT INTO clip_revisions (revision_id, job_id, clip_id)
                   SELECT revision_id, job_id, clip_id FROM job_clips
                   WHERE job_id = 'page_d' AND clip_id = 'clip_04'"""
            )
            conn.execute(
                """INSERT INTO clip_exports (
                       export_id, job_id, clip_id, revision_id, status, output_resolution, start_block
                   )
                   SELECT 'page_export', job_id, clip_id, revision_id, 'completed', '720p', 'clip_fetcher'
                   FROM clip_revisions WHERE job_id = 'page_d' AND clip_id = 'clip_04'"""
            )

        client = TestClient(app, cookies=cookies)
        try:
            yield app, client, owner.user_id, other.user_id
        finally:
            client.close()
    finally:
        try:
            repo.clear_all()
            app.state.auth_repo.clear_all()
        finally:
            repo.close()


def _clip_keys(clips):
    return [(clip["job_id"], clip["clip_id"]) for clip in clips]


def test_repository_pagination_indexes_and_legacy_order(pagination_data):
    app, _, owner_id, _ = pagination_data
    repo = app.state.repo
    with repo._connect() as conn:
        indexes = conn.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"
        ).fetchall()
    assert {"idx_jobs_user_created_id", "idx_job_clips_user_created_id"} <= {
        row["indexname"] for row in indexes
    }
    assert [job["job_id"] for job in repo.list_jobs(user_id=owner_id)] == JOB_ORDER
    assert _clip_keys(repo.list_job_clips(user_id=owner_id)) == CLIP_ORDER
    assert [clip["clip_id"] for clip in repo.list_job_clips(job_id="page_d")] == JOB_CLIP_ORDER


def test_repository_jobs_cursor_survives_deleted_anchor(pagination_data):
    app, _, owner_id, _ = pagination_data
    repo = app.state.repo
    first = repo.list_jobs_page(user_id=owner_id, limit=2)
    assert [job["job_id"] for job in first["jobs"]] == JOB_ORDER[:2]
    assert first["has_more"] is True
    assert first["next_cursor"]
    assert repo.delete_job(JOB_ORDER[1])

    final = repo.list_jobs_page(user_id=owner_id, limit=3, cursor=first["next_cursor"])
    assert [job["job_id"] for job in final["jobs"]] == JOB_ORDER[2:]
    assert final["limit"] == 3
    assert final["has_more"] is False
    assert final["next_cursor"] is None


def test_repository_attaches_exports_only_to_returned_clips(pagination_data, monkeypatch):
    app, _, owner_id, _ = pagination_data
    repo = app.state.repo
    attach = Mock(wraps=repo._attach_clip_exports)
    monkeypatch.setattr(repo, "_attach_clip_exports", attach)

    first = repo.list_job_clips_page(user_id=owner_id, limit=1)
    assert _clip_keys(first["clips"]) == CLIP_ORDER[:1]
    assert first["has_more"] is True
    assert first["next_cursor"]
    assert first["clips"][0]["latest_export"]["export_id"] == "page_export"
    attach.assert_called_once()
    assert _clip_keys(attach.call_args.args[1]) == CLIP_ORDER[:1]


def test_api_default_jobs_and_clips_lists(pagination_data):
    _, client, _, _ = pagination_data
    jobs_response = client.get("/api/jobs")
    clips_response = client.get("/api/clips")
    assert jobs_response.status_code == clips_response.status_code == 200
    jobs_page = jobs_response.json()
    clips_page = clips_response.json()
    assert [job["job_id"] for job in jobs_page.pop("jobs")] == JOB_ORDER
    assert _clip_keys(clips_page.pop("clips")) == CLIP_ORDER
    assert jobs_page == clips_page == {"limit": 50, "has_more": False, "next_cursor": None}


def _walk_pages(client, path, array_key, expected_count, **filters):
    params = {"limit": 2, **filters}
    for start in range(0, expected_count, 2):
        response = client.get(path, params=params)
        assert response.status_code == 200
        page = response.json()
        assert page["limit"] == 2
        items = page[array_key]
        assert len(items) == min(2, expected_count - start)
        has_more = start + len(items) < expected_count
        assert page["has_more"] is has_more
        cursor = page["next_cursor"]
        if has_more:
            assert isinstance(cursor, str) and cursor
            params["cursor"] = cursor
        else:
            assert cursor is None
        yield items


def test_api_walks_jobs_and_enriches_only_requested_page(pagination_data, monkeypatch):
    app, client, _, other_id = pagination_data
    runner = app.state.runner
    enrich = Mock(wraps=runner.enrich_job)
    monkeypatch.setattr(runner, "enrich_job", enrich)

    seen = []
    for jobs in _walk_pages(client, "/api/jobs", "jobs", len(JOB_ORDER), user_id=other_id):
        ids = [job["job_id"] for job in jobs]
        assert [call.args[0]["job_id"] for call in enrich.call_args_list] == ids
        assert all("artifacts" in job for job in jobs)
        seen.extend(ids)
        enrich.reset_mock()
    assert seen == JOB_ORDER


def test_api_walks_user_wide_clips_with_owner_isolation(pagination_data):
    _, client, owner_id, other_id = pagination_data
    seen = []
    for clips in _walk_pages(client, "/api/clips", "clips", len(CLIP_ORDER), user_id=other_id):
        assert all(clip["user_id"] == owner_id for clip in clips)
        seen.extend(_clip_keys(clips))
    assert seen == CLIP_ORDER


def test_api_walks_job_clips_in_clip_id_order(pagination_data):
    _, client, _, other_id = pagination_data
    seen = []
    for clips in _walk_pages(client, "/api/clips", "clips", len(JOB_CLIP_ORDER), job_id="page_d"):
        assert all(clip["job_id"] == "page_d" for clip in clips)
        seen.extend(clip["clip_id"] for clip in clips)
    assert seen == JOB_CLIP_ORDER

    response = client.get("/api/clips", params={"job_id": "page_other", "user_id": other_id})
    assert response.status_code == 200
    assert response.json() == {"clips": [], "limit": 50, "has_more": False, "next_cursor": None}


def test_api_rejects_limits_out_of_range(pagination_data):
    _, client, _, _ = pagination_data
    for path, filters in (
        ("/api/jobs", {}),
        ("/api/clips", {}),
        ("/api/clips", {"job_id": "page_d"}),
    ):
        for limit in (0, -1, 101):
            response = client.get(path, params={"limit": limit, **filters})
            assert response.status_code == 422, (path, filters, limit, response.text)
            assert response.json()["detail"][0]["loc"] == ["query", "limit"]


def test_api_rejects_invalid_and_mismatched_cursors(pagination_data):
    _, client, _, _ = pagination_data
    jobs_cursor = encode_pagination_cursor("jobs", job_id="page_d", created_at=CREATED_AT)
    clips_cursor = encode_pagination_cursor(
        "clips", job_id="page_d", created_at=CREATED_AT, clip_id="clip_01"
    )
    job_clips_cursor = encode_pagination_cursor("job_clips", job_id="page_d", clip_id="clip_01")
    for path, params in (
        ("/api/jobs", {"cursor": ""}),
        ("/api/jobs", {"cursor": "invalid!"}),
        ("/api/jobs", {"cursor": clips_cursor}),
        ("/api/clips", {"cursor": _base64(b'{"v":')}),
        ("/api/clips", {"cursor": jobs_cursor}),
        ("/api/clips", {"cursor": job_clips_cursor}),
        ("/api/clips", {"job_id": "page_d", "cursor": clips_cursor}),
        ("/api/clips", {"job_id": "page_b", "cursor": job_clips_cursor}),
    ):
        response = client.get(path, params=params)
        assert response.status_code == 400, (path, params, response.text)
        assert response.json()["detail"] == "Invalid pagination cursor."
