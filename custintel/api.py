"""The Customer Intelligence API.

    uvicorn custintel.api:app

Stage 2: accounts, workspaces, people, API keys and the admin side.
Stage 3: each business uploads its own customers, sales and complaints, and trains and judges a
model on its own history.
Stage 4: scores, segments and the call list for each business.
Stage 5: campaigns, calls, outcomes, and what the calls saved against a group kept aside.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from custintel import __version__
from custintel.account_api import router as account_router
from custintel.accounts import AccountError
from custintel.auth import Principal, can_read, get_control_plane
from custintel.bodylimit import BodySizeLimit
from custintel.data_api import UPLOAD_PATHS
from custintel.data_api import router as data_router
from custintel.scores_api import router as scores_router
from custintel.actions import ActionError
from custintel.actions_api import action_error_handler
from custintel.actions_api import router as actions_router
from custintel.config import check_settings, get_settings

log = logging.getLogger("custintel")


@asynccontextmanager
async def lifespan(_: FastAPI):
    for warning in check_settings(get_settings()):
        log.warning(warning)
    get_control_plane()  # creates the control database on first start
    yield


app = FastAPI(
    title="Customer Intelligence API",
    description="Which customers are about to stop buying, what each is worth, and who to call first.",
    version=__version__,
    lifespan=lifespan,
)

app.add_middleware(BodySizeLimit, max_bytes=64 * 1024, limits=UPLOAD_PATHS)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    h = response.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path not in ("/docs", "/redoc"):  # the API pages load their own scripts
        h.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.path.startswith("/v1/"):
        h.setdefault("Cache-Control", "no-store")  # customer data must not sit in shared caches
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().allowed_origins,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "X-API-Key", "Authorization", "X-Workspace-Id"],
    allow_credentials=False,
)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    """422 without echoing what was sent back to the caller."""
    errors = [{k: v for k, v in e.items() if k in ("type", "loc", "msg")} for e in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422)


@app.exception_handler(AccountError)
async def account_error_handler(_: Request, exc: AccountError) -> JSONResponse:
    return JSONResponse({"detail": exc.message}, status_code=exc.status)


@app.exception_handler(Exception)
async def unexpected_error(_: Request, exc: Exception) -> JSONResponse:
    """Log the details; tell the caller nothing about the inside of the server."""
    log.exception("Unhandled error", exc_info=exc)
    return JSONResponse({"detail": "Something went wrong on our side. Please try again."}, status_code=500)


app.include_router(account_router)
app.include_router(data_router)
app.include_router(scores_router)
app.include_router(actions_router)
app.add_exception_handler(ActionError, action_error_handler)


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": __version__}


@app.get("/v1/workspace")
def current_workspace(who: Principal = Depends(can_read)) -> dict[str, Any]:
    """The workspace this request acts on and the caller's role in it (works with a session or a key)."""
    return {"id": who.ws, "name": who.workspace.name, "role": who.role, "via": who.via}
