"""Authenticated credit balance and ledger reads."""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request

from app.platform.identity.dependencies import SessionContext
from app.platform.identity.store import UserInactiveError

router = APIRouter(prefix="/api/billing", tags=["billing"])


@router.get("/balance")
def get_balance(request: Request, context: SessionContext) -> dict[str, Any]:
    cfg = request.app.state.settings
    session, user = context
    try:
        balance = request.app.state.billing.get_balance(user.user_id, session_id=session["session_id"])
    except UserInactiveError as exc:
        raise HTTPException(status_code=401, detail="Authentication required.") from exc
    return {
        "balance": balance,
        "rates": request.app.state.tools.rates(cfg),
    }


@router.get("/ledger")
def get_ledger(
    request: Request,
    context: SessionContext,
    cursor: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    session, user = context
    try:
        entries, next_cursor = request.app.state.billing.list_ledger(
            user.user_id, limit=limit, cursor=cursor, session_id=session["session_id"]
        )
    except UserInactiveError as exc:
        raise HTTPException(status_code=401, detail="Authentication required.") from exc
    for entry in entries:
        entry.pop("id")
    return {"entries": entries, "next_cursor": str(next_cursor) if next_cursor is not None else None}
