"""Endpoints for the action loop (stage 5).

    POST /v1/campaigns                          start one from the call list           manager+
    GET  /v1/campaigns, /v1/campaigns/{id}      list, or one with its customers         everyone
    POST /v1/campaigns/{id}/assign              share calls out to agents               manager+
    GET  /v1/my-calls                           my calls, with WhatsApp/email drafts    agent+ (signed in)
    POST /v1/campaigns/{id}/outcomes            record what happened on a call          agent+ (own calls)
    POST /v1/campaigns/{id}/close               stop the campaign                       manager+
    GET  /v1/campaigns/{id}/results             what contacting saved                   everyone
    GET  /v1/do-not-contact, DELETE .../{id}    customers who asked not to be contacted manager+
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from custintel import actions, scoring
from custintel.accounts import ROLE_RANK
from custintel.auth import Principal, can_manage, can_read, can_work, get_control_plane
from custintel.security import rate_limit_default

router = APIRouter(dependencies=[Depends(rate_limit_default)])


class CampaignIn(BaseModel):
    name: str = Field(..., max_length=80)
    size: int = Field(100, ge=10, le=2000)
    holdout_share: float = 0.2
    segment: Optional[str] = Field(None, max_length=40)
    min_risk: float = Field(0.0, ge=0.0, le=1.0)
    message: str = Field("", max_length=actions.MAX_TEMPLATE)


class AssignIn(BaseModel):
    user_ids: list[int] = Field(..., min_length=1, max_length=50)
    customer_ids: Optional[list[str]] = Field(None, max_length=2000)


class OutcomeIn(BaseModel):
    customer_id: str = Field(..., max_length=80)
    outcome: Literal[tuple(actions.OUTCOMES)]  # type: ignore[valid-type]
    note: str = Field("", max_length=500)


def _who(p: Principal) -> str:
    return p.user.email if p.user else "API key"


def _log(p: Principal, action: str, detail: str) -> None:
    get_control_plane().log(p.user, p.ws, action, detail if p.user else f"{detail} (API key)")


@router.post("/v1/campaigns", status_code=201)
async def start(body: CampaignIn, who: Principal = Depends(can_manage)) -> dict[str, Any]:
    try:
        out = await run_in_threadpool(actions.create, who.ws, body.name, body.size, _who(who), body.holdout_share,
                                      body.segment, body.min_risk, body.message)
    except scoring.NoScores as exc:
        raise HTTPException(404, str(exc)) from exc
    _log(who, "campaign.start", f"#{out['id']} {out['name']}: {out['to_contact']} to contact, {out['kept_aside']} kept aside")
    return out


@router.get("/v1/campaigns")
def list_all(who: Principal = Depends(can_read)) -> dict[str, Any]:
    return {"campaigns": actions.list_campaigns(who.ws), "outcomes": actions.OUTCOMES}


@router.get("/v1/campaigns/{cid}")
def one(cid: int, who: Principal = Depends(can_read)) -> dict[str, Any]:
    return actions.get(who.ws, cid)


@router.post("/v1/campaigns/{cid}/assign")
def assign(cid: int, body: AssignIn, who: Principal = Depends(can_manage)) -> dict[str, Any]:
    roles = {m["id"]: m["role"] for m in get_control_plane().members(who.ws)}
    for uid in body.user_ids:
        if ROLE_RANK.get(roles.get(uid, ""), -1) < ROLE_RANK["agent"]:
            raise HTTPException(422, "Calls can only go to people in this business with the agent role or above.")
    out = actions.assign(who.ws, cid, body.user_ids, body.customer_ids)
    _log(who, "campaign.assign", f"#{cid}: {out['assigned']} calls")
    return out


@router.get("/v1/my-calls")
def my_calls(who: Principal = Depends(can_work)) -> dict[str, Any]:
    if who.user is None:
        raise HTTPException(403, "Sign in as a person to see your calls.")
    calls = actions.my_calls(who.ws, who.user.id, who.workspace.name)
    return {"calls": calls, "outcomes": actions.OUTCOMES,
            "note": "Nothing is sent for you. Open the WhatsApp or email link to send the message yourself."}


@router.post("/v1/campaigns/{cid}/outcomes")
def outcome(cid: int, body: OutcomeIn, who: Principal = Depends(can_work)) -> dict[str, Any]:
    manager = ROLE_RANK[who.role] >= ROLE_RANK["manager"]
    out = actions.record(who.ws, cid, body.customer_id, body.outcome, body.note,
                         who.user.id if who.user else None, manager, _who(who))
    _log(who, "campaign.outcome", f"#{cid}: {body.outcome}")
    return out


@router.post("/v1/campaigns/{cid}/close")
def close(cid: int, who: Principal = Depends(can_manage)) -> dict[str, Any]:
    out = actions.close(who.ws, cid)
    _log(who, "campaign.close", f"#{cid}")
    return out


@router.get("/v1/campaigns/{cid}/results")
async def results(cid: int, who: Principal = Depends(can_read)) -> dict[str, Any]:
    return await run_in_threadpool(actions.results, who.ws, cid)


@router.get("/v1/do-not-contact")
def dnc(who: Principal = Depends(can_manage)) -> dict[str, Any]:
    return {"customers": actions.do_not_contact(who.ws)}


@router.delete("/v1/do-not-contact/{customer_id}", status_code=204)
def allow(customer_id: str, who: Principal = Depends(can_manage)) -> None:
    if len(customer_id) > 80 or not actions.allow_contact(who.ws, customer_id):
        raise HTTPException(404, "That customer isn't on the list.")
    _log(who, "do_not_contact.remove", customer_id)


async def action_error_handler(_: Request, exc: actions.ActionError) -> JSONResponse:
    return JSONResponse({"detail": exc.message}, status_code=exc.status)
