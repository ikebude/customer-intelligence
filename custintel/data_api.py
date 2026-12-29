"""Endpoints for a business's own data, its model and its scorecard.

The file is sent as the request body (CSV text, or an Excel .xlsx file), not as a form, so the
server needs no extra upload library and the body-size limit sees every byte.

    POST   /v1/data/{kind}/preview   what would be saved, without saving       manager+
    PUT    /v1/data/{kind}           save it (?mode=add or replace)             manager+
    DELETE /v1/data/{kind}           remove that table                          manager+
    POST   /v1/data/sample           fill the workspace with the made-up shop   manager+
    GET    /v1/data                  what the workspace holds                   everyone
    POST   /v1/model/train           train and judge a model on this data       manager+
    GET    /v1/model/scorecard       how the last model did, with its limits    everyone
"""

from __future__ import annotations

import json
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool

from custintel import ingest, store, training, xlsx
from custintel.auth import Principal, can_manage, can_read, get_control_plane
from custintel.security import limiter, rate_limit_default

router = APIRouter(dependencies=[Depends(rate_limit_default)])
Kind = Literal["customers", "transactions", "interactions"]
MAX_UPLOAD = 20 * 1024 * 1024
UPLOAD_PATHS = {f"/v1/data/{k}": MAX_UPLOAD for k in ingest.KINDS} | {
    f"/v1/data/{k}/preview": MAX_UPLOAD for k in ingest.KINDS}
SHOW_SKIPPED = 50
_training: set[str] = set()
TRAININGS_PER_HOUR = 10  # training takes a few seconds of the server's full attention


def _log(who: Principal, action: str, detail: str) -> None:
    get_control_plane().log(who.user, who.ws, action, detail if who.user else f"{detail} (API key)")


def _rows(raw: bytes) -> list[list[str]]:
    if not raw:
        raise HTTPException(422, "The file is empty.")
    try:
        if raw[:2] == b"PK":
            return xlsx.read_rows(raw, ingest.MAX_ROWS + 50)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
        return ingest.rows_from_csv(text)
    except (xlsx.XlsxError, ingest.IngestError) as exc:
        raise HTTPException(422, str(exc)) from exc


def _mapping(columns: Optional[str]) -> dict[str, str]:
    if not columns:
        return {}
    try:
        value = json.loads(columns)
    except ValueError as exc:
        raise HTTPException(422, "columns must be JSON, like {\"amount_ngn\": \"Total\"}.") from exc
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) and len(v) <= 100
                                              for k, v in value.items()):
        raise HTTPException(422, "columns must map field names to column names.")
    return value


def _parse(kind: str, raw: bytes, columns: Optional[str]) -> ingest.Parsed:
    try:
        return ingest.parse(kind, _rows(raw), _mapping(columns))
    except ingest.IngestError as exc:
        raise HTTPException(422, str(exc)) from exc


def _skipped(parsed: ingest.Parsed) -> dict[str, Any]:
    reasons: dict[str, int] = {}
    for s in parsed.skipped:
        reasons[s["reason"]] = reasons.get(s["reason"], 0) + 1
    return {"rows_skipped": len(parsed.skipped), "skipped_by_reason": reasons,
            "skipped_lines": parsed.skipped[:SHOW_SKIPPED],
            # Same customer written more than one way, item rows folded into their orders, and
            # how 03/04/2026 was read ("dmy" is 3 April).
            "customers_merged": parsed.ids_merged, "item_rows_folded": parsed.lines_folded,
            "date_order": parsed.date_order}


@router.get("/v1/data")
def data_summary(who: Principal = Depends(can_read)) -> dict[str, Any]:
    return {"tables": store.summary(who.ws), "model": training.scorecard(who.ws) is not None}


@router.post("/v1/data/{kind}/preview")
async def preview(kind: Kind, request: Request, columns: Optional[str] = Query(None, max_length=2000),
                  who: Principal = Depends(can_manage)) -> dict[str, Any]:
    parsed = await run_in_threadpool(_parse, kind, await request.body(), columns)
    sample = parsed.frame.head(5).astype(object)
    for col in ("date", "signup_date"):
        if col in sample:
            sample[col] = [d.date().isoformat() if hasattr(d, "date") and d == d else None for d in sample[col]]
    return {"kind": kind, "columns_used": parsed.mapping, "rows_ok": int(len(parsed.frame)),
            "sample": sample.where(sample.notna(), None).to_dict("records"), **_skipped(parsed)}


@router.put("/v1/data/{kind}")
async def upload(kind: Kind, request: Request, mode: Literal["add", "replace"] = "add",
                 columns: Optional[str] = Query(None, max_length=2000),
                 who: Principal = Depends(can_manage)) -> dict[str, Any]:
    parsed = await run_in_threadpool(_parse, kind, await request.body(), columns)
    if len(parsed.frame) == 0:
        raise HTTPException(422, {"message": "No usable rows in the file.", **_skipped(parsed)})
    result = await run_in_threadpool(store.save, who.ws, kind, parsed.frame, mode)
    _log(who, f"data.upload.{kind}", f"{mode}: {result['saved']} saved, {len(parsed.skipped)} skipped")
    return {"kind": kind, "mode": mode, "columns_used": parsed.mapping, **result, **_skipped(parsed),
            "model_is_stale": training.scorecard(who.ws) is not None}


@router.delete("/v1/data/{kind}", status_code=204)
def remove(kind: Kind, who: Principal = Depends(can_manage)) -> None:
    if store.clear(who.ws, kind):
        _log(who, f"data.delete.{kind}", "table removed")


@router.post("/v1/data/sample")
async def sample(who: Principal = Depends(can_manage)) -> dict[str, Any]:
    result = await run_in_threadpool(training.load_sample, who.ws)
    _log(who, "data.sample", "made-up shop loaded")
    return {"detail": "The made-up shop's data is loaded. Train a model to try it.", "tables": result}


@router.post("/v1/model/train")
async def train(who: Principal = Depends(can_manage)) -> dict[str, Any]:
    if who.ws in _training:
        raise HTTPException(409, "A model is already training for this workspace.")
    wait = limiter.hit(f"train:{who.ws}", TRAININGS_PER_HOUR, 3600)
    if wait is not None:
        raise HTTPException(429, f"You can train {TRAININGS_PER_HOUR} times an hour. Try again in "
                                 f"{max(1, round(wait / 60))} minutes.", headers={"Retry-After": str(int(wait) + 1)})
    _training.add(who.ws)
    try:
        card = await run_in_threadpool(training.train, who.ws)
    except training.NotEnoughData as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        _training.discard(who.ws)
    _log(who, "model.train", f"PR-AUC {card['model']['pr_auc']:.3f} on {card['test_customers']} customers")
    return card


@router.get("/v1/model/scorecard")
def scorecard(who: Principal = Depends(can_read)) -> dict[str, Any]:
    card = training.scorecard(who.ws)
    if card is None:
        raise HTTPException(404, "No model yet. Upload your sales and train one.")
    return card
