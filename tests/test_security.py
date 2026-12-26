"""Stage 7: every endpoint refuses strangers, other businesses and roles too low; saved models are
signed; training is limited; errors say nothing about the inside."""

from __future__ import annotations

import re

import pytest

from custintel import store, xlsx
from custintel.auth import workspace_dir
from tests.test_accounts import signup

OPEN = {"/health", "/", "/static/{name}", "/v1/auth/signup", "/v1/auth/login", "/v1/auth/password-reset",
        "/v1/auth/password-reset/confirm", "/v1/auth/verify-email/confirm", "/v1/invites/accept"}


def _routes():
    from custintel.api import app

    for path, methods in app.openapi()["paths"].items():
        for method in methods:
            yield method.upper(), path


def _fill(path: str, ws: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: ws if m.group(1) == "ws_id" else ("1" if m.group(1).endswith("id") and m.group(1) != "customer_id" else "C00001"), path)


def test_nothing_answers_a_stranger(make_client):
    c = make_client()
    _, ws = signup(c, "ada@example.com")
    checked = 0
    for method, path in _routes():
        if path in OPEN:
            continue
        r = c.request(method, _fill(path, ws), json={})
        assert r.status_code in (401, 403, 404, 422), f"{method} {path} answered {r.status_code} without signing in"
        assert r.status_code != 422 or "detail" in r.json()
        checked += 1
    assert checked > 40


def test_another_business_gets_not_found_everywhere(make_client):
    c = make_client()
    owner, ws = signup(c, "ada@example.com")
    c.post("/v1/data/sample", headers={**owner, "X-Workspace-Id": ws})
    other, _ = signup(c, "bo@example.com", "Bo Foods")
    for method, path in _routes():
        if path in OPEN or path.startswith("/v1/admin") or path.startswith("/v1/me") or path == "/v1/auth/logout" \
                or path == "/v1/auth/verify-email" or path == "/v1/workspaces":
            continue
        r = c.request(method, _fill(path, ws), json={}, headers={**other, "X-Workspace-Id": ws})
        assert r.status_code in (403, 404, 422), f"{method} {path} let another business in ({r.status_code})"
        if r.status_code == 422:  # the body was refused first; with a valid body it must still be refused
            assert "Workspace" not in r.text


def test_viewers_read_but_never_change(make_client):
    c = make_client()
    owner, ws = signup(c, "ada@example.com")
    vi, _ = signup(c, "vi@example.com", "Their own shop")
    c.post(f"/v1/workspaces/{ws}/members", json={"email": "vi@example.com", "role": "viewer"}, headers=owner)
    o, v = {**owner, "X-Workspace-Id": ws}, {**vi, "X-Workspace-Id": ws}
    c.post("/v1/data/sample", headers=o)
    c.post("/v1/model/train", headers=o)
    for path in ("/v1/data", "/v1/model/scorecard", "/v1/scores", "/v1/segments", "/v1/call-list", "/v1/campaigns"):
        assert c.get(path, headers=v).status_code == 200, path
    writes = [("PUT", "/v1/data/transactions", b"customer,date,amount\nC1,2026-01-01,5\n"),
              ("POST", "/v1/data/transactions/preview", b"x"), ("DELETE", "/v1/data/customers", None),
              ("POST", "/v1/data/sample", None), ("POST", "/v1/model/train", None), ("POST", "/v1/scores/refresh", None),
              ("GET", "/v1/do-not-contact", None), ("GET", "/v1/my-calls", None)]
    for method, path, body in writes:
        assert c.request(method, path, content=body, headers=v).status_code == 403, path
    assert c.post("/v1/campaigns", json={"name": "x", "size": 10}, headers=v).status_code == 403


def test_a_changed_model_file_is_refused(make_client):
    c = make_client()
    owner, ws = signup(c, "ada@example.com")
    o = {**owner, "X-Workspace-Id": ws}
    c.post("/v1/data/sample", headers=o)
    c.post("/v1/model/train", headers=o)
    assert c.post("/v1/scores/refresh", headers=o).status_code == 200
    model = workspace_dir(ws) / "model.joblib"
    assert oct(model.stat().st_mode)[-3:] == "600"
    model.write_bytes(model.read_bytes() + b"tampered")
    r = c.post("/v1/scores/refresh", headers=o)
    assert r.status_code == 422 and "doesn't match its signature" in r.json()["detail"]
    (workspace_dir(ws) / "model.joblib.sig").unlink()
    assert c.post("/v1/scores/refresh", headers=o).status_code == 422


def test_training_is_limited_per_hour(make_client, monkeypatch):
    from custintel import data_api, training

    c = make_client()
    owner, ws = signup(c, "ada@example.com")
    o = {**owner, "X-Workspace-Id": ws}
    monkeypatch.setattr(training, "train", lambda ws: {"model": {"pr_auc": 0.5}, "test_customers": 1})
    for _ in range(data_api.TRAININGS_PER_HOUR):
        assert c.post("/v1/model/train", headers=o).status_code == 200
    r = c.post("/v1/model/train", headers=o)
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_errors_tell_only_a_request_id(make_client, monkeypatch):
    from custintel import scoring

    c = make_client()
    owner, ws = signup(c, "ada@example.com")

    def boom(_ws):
        raise RuntimeError("secret path /srv/data/ws_x and a stack trace")

    monkeypatch.setattr(scoring, "status", boom)
    from fastapi.testclient import TestClient

    from custintel.api import app

    r = TestClient(app, raise_server_exceptions=False).get("/v1/segments", headers={**owner, "X-Workspace-Id": ws})
    assert r.status_code == 500
    body = r.json()
    assert "secret" not in r.text and len(body["request_id"]) == 16


def test_https_header_only_when_served_over_https(make_client, monkeypatch):
    c = make_client()
    assert "strict-transport-security" not in c.get("/health").headers
    monkeypatch.setenv("CUSTINTEL_PUBLIC_URL", "https://ci.example.ng")
    assert c.get("/health").headers["strict-transport-security"].startswith("max-age=31536000")
    assert len(c.get("/health").headers["x-request-id"]) == 16


def test_excel_bomb_is_refused(monkeypatch):
    from tests.test_data import _xlsx

    monkeypatch.setattr(xlsx, "MAX_UNPACKED", 1000)
    with pytest.raises(xlsx.XlsxError, match="too large once unpacked"):
        xlsx.read_rows(_xlsx([["x" * 2000]]))


def test_reads_are_cached_until_the_file_changes(make_client):
    make_client()
    ws = "ws_" + "3" * 16
    import pandas as pd

    frame = pd.DataFrame({"customer_id": ["C1"], "date": pd.to_datetime(["2026-01-01"]), "amount_ngn": [500.0],
                          "payment_method": ["Cash"]})
    store.save(ws, "transactions", frame)
    first = store.load(ws, "transactions")
    first.loc[0, "amount_ngn"] = 1  # changing a copy doesn't change what others read
    assert store.load(ws, "transactions")["amount_ngn"].tolist() == [500.0]
    store.save(ws, "transactions", frame.assign(amount_ngn=900.0))
    assert store.load(ws, "transactions")["amount_ngn"].tolist() == [500.0, 900.0]
