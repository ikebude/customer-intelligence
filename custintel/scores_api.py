"""Endpoints for each business's scores, segments and call list (stage 4).

    GET  /v1/scores              customers with their chance of stopping, value at risk and reasons
    GET  /v1/scores/{customer}   one customer: score, reasons, recent orders and problems
    GET  /v1/segments            customers and value at risk by segment
    GET  /v1/call-list           who to call first, as JSON or a CSV for a spreadsheet
    POST /v1/scores/refresh      score again with the saved model after new sales (manager+)

Everyone in the workspace can read; refreshing needs a manager or owner. Every answer carries the
scores' status, which says when they are out of date and why.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from custintel import scoring
from custintel.auth import Principal, can_manage, can_read, get_control_plane
from custintel.security import rate_limit_default

router = APIRouter(dependencies=[Depends(rate_limit_default)])
Sort = Literal["value_at_risk", "risk", "revenue", "recency", "spend"]


def _status(ws: str) -> dict[str, Any]:
    try:
        return scoring.status(ws)
    except scoring.NoScores as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/v1/scores")
def scores(who: Principal = Depends(can_read), segment: Optional[str] = Query(None, max_length=40),
           min_risk: float = Query(0.0, ge=0.0, le=1.0), q: Optional[str] = Query(None, max_length=80),
           sort: Sort = "value_at_risk", limit: int = Query(50, ge=1, le=500),
           offset: int = Query(0, ge=0, le=1_000_000)) -> dict[str, Any]:
    st = _status(who.ws)
    return {"status": st, **scoring.query(who.ws, segment, min_risk, q, sort, limit, offset)}


@router.get("/v1/segments")
def segments(who: Principal = Depends(can_read)) -> dict[str, Any]:
    st = _status(who.ws)
    return {"status": st, **scoring.segments(who.ws)}


@router.get("/v1/call-list")
def call_list(who: Principal = Depends(can_read), size: int = Query(50, ge=1, le=1000),
              segment: Optional[str] = Query(None, max_length=40),
              format: Literal["json", "csv"] = "json") -> Any:
    st = _status(who.ws)
    if format == "csv":
        body = scoring.call_list_csv(who.ws, size, segment)
        name = f"call-list-{st['scored_as_of']}.csv"
        return Response(body, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    return {"status": st, **scoring.call_list(who.ws, size, segment)}


@router.get("/v1/scores/{customer_id}")
def one_customer(customer_id: str, who: Principal = Depends(can_read)) -> dict[str, Any]:
    if len(customer_id) > 80:
        raise HTTPException(404, "No customer with that id.")
    st = _status(who.ws)
    try:
        return {"status": st, **scoring.customer(who.ws, customer_id)}
    except scoring.NoScores as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/v1/scores/refresh")
async def refresh(who: Principal = Depends(can_manage)) -> dict[str, Any]:
    try:
        meta = await run_in_threadpool(scoring.refresh, who.ws)
    except scoring.NoScores as exc:
        raise HTTPException(422, str(exc)) from exc
    detail = f"{meta['customers_scored']} customers as of {meta['scored_as_of']}"
    get_control_plane().log(who.user, who.ws, "scores.refresh", detail if who.user else f"{detail} (API key)")
    return scoring.status(who.ws)
