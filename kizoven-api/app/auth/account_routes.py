"""Authenticated account profile and lifecycle endpoints."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints

from app.auth.dependencies import SessionContext, get_erasure_session_context
from app.auth.passwords import hash_password, validate_password, verify_password
from app.auth.routes import _clear_auth_cookies, _get_auth_repo, _get_settings
from app.auth.store import (
    AuthenticatedUser,
    EmailPasswordUnavailableError,
    IncorrectCurrentPasswordError,
    UserInactiveError,
)

from app.storage.db import JobActiveError

router = APIRouter(prefix="/api/account", tags=["account"])

class ProfileUpdate(BaseModel):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)
    ] | None = None
    notify_job_finished: StrictBool | None = None
    notify_product_updates: StrictBool | None = None


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class AccountDeletion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation: Literal["DELETE"]


@router.get("")
def get_account(context: SessionContext) -> dict[str, Any]:
    _, user = context
    return user.to_public_dict()


@router.patch("/profile")
def update_profile(
    payload: ProfileUpdate, request: Request, context: SessionContext
) -> dict[str, Any]:
    session, user = context
    changes = payload.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=400, detail="Provide at least one profile field to update.")
    try:
        updated_user = _get_auth_repo(request).update_user_profile(
            user.user_id, session_id=session["session_id"], **changes
        )
    except UserInactiveError as exc:
        raise HTTPException(status_code=401, detail="Authentication required.") from exc
    return updated_user.to_public_dict()


@router.post("/password")
def change_password(
    payload: PasswordChange, request: Request, context: SessionContext
) -> dict[str, Any]:
    session, user = context

    def new_password_hash() -> str:
        new_password = validate_password(payload.new_password)
        if new_password == payload.current_password:
            raise ValueError("New password must differ from the current password.")
        return hash_password(new_password)

    try:
        revoked_count = _get_auth_repo(request).change_email_password(
            user.user_id,
            current_password=payload.current_password,
            new_password_hash_fn=new_password_hash,
            verify_password_fn=verify_password,
            current_session_id=session["session_id"],
        )
    except (EmailPasswordUnavailableError, IncorrectCurrentPasswordError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UserInactiveError as exc:
        raise HTTPException(status_code=401, detail="Authentication required.") from exc
    return {"password_updated": True, "revoked_other_sessions": revoked_count}


@router.get("/sessions")
def list_sessions(request: Request, context: SessionContext) -> dict[str, Any]:
    session, user = context
    sessions = _get_auth_repo(request).list_active_sessions(
        user.user_id, current_session_id=session["session_id"]
    )
    return {"sessions": sessions}


@router.delete("/sessions/{session_id}")
def revoke_session(
    session_id: str, request: Request, response: Response, context: SessionContext
) -> dict[str, Any]:
    session, user = context
    try:
        revoked = _get_auth_repo(request).revoke_session_by_id(
            user.user_id, session_id, current_session_id=session["session_id"]
        )
    except UserInactiveError as exc:
        raise HTTPException(status_code=401, detail="Authentication required.") from exc
    if not revoked:
        raise HTTPException(status_code=404, detail="Active session not found.")
    is_current = session_id == session["session_id"]
    if is_current:
        _clear_auth_cookies(response, _get_settings(request))
    return {"revoked": True, "session_id": session_id, "revoked_current": is_current}


@router.post("/sessions/revoke-all")
def revoke_all_sessions(
    request: Request, response: Response, context: SessionContext
) -> dict[str, Any]:
    session, user = context
    try:
        revoked_count = _get_auth_repo(request).revoke_all_sessions(
            user.user_id, current_session_id=session["session_id"]
        )
    except UserInactiveError as exc:
        raise HTTPException(status_code=401, detail="Authentication required.") from exc
    _clear_auth_cookies(response, _get_settings(request))
    return {"revoked_count": revoked_count, "logged_out": True}


@router.delete("")
async def delete_account(
    payload: AccountDeletion,
    request: Request,
    response: Response,
    context: Annotated[
        tuple[dict[str, Any], AuthenticatedUser], Depends(get_erasure_session_context)
    ],
) -> dict[str, bool]:
    session, user = context
    runner = request.app.state.runner
    try:
        job_ids = await run_in_threadpool(
            _get_auth_repo(request).erase_account,
            runner.repo, user.user_id, session["session_id"],
            is_live=runner.is_job_live,
            cleanup_location=runner.storage.cleanup_location(runner.jobs_dir),
            r2=runner.storage.backend_name == "r2",
        )
    except UserInactiveError as exc:
        raise HTTPException(status_code=401, detail="Authentication required.") from exc
    except JobActiveError as exc:
        raise HTTPException(status_code=409, detail="account_has_active_jobs") from exc

    _clear_auth_cookies(response, _get_settings(request))
    pending = await request.app.state.attempt_media_cleanup(job_ids)
    response.status_code = 202 if pending else 200
    return {"deleted": True, "cleanup_pending": pending}
