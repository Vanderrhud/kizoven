"""Authenticated credit balance and ledger reads."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from app.auth.dependencies import get_current_user
from app.auth.store import AuthenticatedUser
from app.billing.pricing import render_cost

router = APIRouter(prefix="/api/billing", tags=["billing"])
CurrentUser = Annotated[AuthenticatedUser, Depends(get_current_user)]


@router.get("/balance")
def get_balance(request: Request, user: CurrentUser) -> dict[str, Any]:
    cfg = request.app.state.settings
    return {
        "balance": request.app.state.billing.get_balance(user.user_id),
        "rates": {
            "analysis_per_minute": cfg.credit_analysis_per_minute,
            "render_per_clip": {"720p": render_cost("720p", cfg), "1080p": render_cost("1080p", cfg)},
        },
    }


@router.get("/ledger")
def get_ledger(
    request: Request,
    user: CurrentUser,
    cursor: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    entries, next_cursor = request.app.state.billing.list_ledger(
        user.user_id, limit=limit, cursor=cursor
    )
    for entry in entries:
        entry.pop("id")
    return {"entries": entries, "next_cursor": str(next_cursor) if next_cursor is not None else None}
