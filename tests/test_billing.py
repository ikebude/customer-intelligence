"""Stage 8: plans, limits on customers scored and people, and Paystack payments (Paystack is faked)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import pandas as pd
import pytest

from custintel import billing, store
from custintel.auth import get_control_plane

PW = "correct horse battery"
SECRET = "sk_test_" + "a" * 40


@pytest.fixture
def client(make_client, monkeypatch):
    for name in ("CUSTINTEL_PAYSTACK_SECRET_KEY", "CUSTINTEL_BILLING_ENFORCE"):
        monkeypatch.delenv(name, raising=False)
    return make_client(CUSTINTEL_ADMIN_EMAILS="admin@example.com", RATE_LIMIT_PER_MINUTE=1000)


@pytest.fixture
def small_plans(monkeypatch):
    monkeypatch.setenv("CUSTINTEL_BILLING_ENFORCE", "1")
    tiny = {"free": billing.Plan("free", "Starter", 0, 2, 2),
            "growth": billing.Plan("growth", "Growth", 15000, 50, 5),
            "business": billing.Plan("business", "Business", 45000, 500, 50)}
    monkeypatch.setattr(billing, "plans", lambda: tiny)


def signup(c, email, verified=True, business="Ada Stores"):
    r = c.post("/v1/auth/signup", json={"email": email, "password": PW, "business_name": business})
    assert r.status_code == 201, r.text
    if verified:
        with get_control_plane()._conn() as conn:
            conn.execute("UPDATE users SET email_verified = 1 WHERE email = ?", (email,))
    j = r.json()
    return {"Authorization": f"Bearer {j['token']}"}, j["workspaces"][0]["id"]


def signed(event):
    raw = json.dumps(event).encode()
    sig = hmac.new(SECRET.encode(), raw, hashlib.sha512).hexdigest()
    return raw, {"x-paystack-signature": sig, "Content-Type": "application/json"}


def charge(reference, amount, status="success", currency="NGN"):
    return {"event": "charge.success",
            "data": {"reference": reference, "amount": amount, "currency": currency, "status": status}}


def start_checkout(c, monkeypatch, auth, ws, plan="growth"):
    monkeypatch.setenv("CUSTINTEL_PAYSTACK_SECRET_KEY", SECRET)
    calls = []

    def fake(method, path, body=None):
        calls.append((method, path, body))
        return {"authorization_url": "https://checkout.paystack.com/abc123", "reference": body["reference"]}

    monkeypatch.setattr(billing, "_paystack", fake)
    r = c.post(f"/v1/workspaces/{ws}/billing/checkout", json={"plan": plan}, headers=auth)
    assert r.status_code == 200, r.text
    _, _, body = calls[0]
    assert body["currency"] == "NGN" and body["amount"] == billing.plans()[plan].price_ngn * 100
    assert body["callback_url"].endswith("/") and "#" not in body["callback_url"]
    return r.json()["reference"]


def sales(ws, customers):
    frame = pd.DataFrame({"customer_id": [f"C{i}" for i in range(customers)],
                          "date": pd.Timestamp("2026-01-01"), "amount_ngn": 1000.0, "payment_method": "Cash"})
    store.save(ws, "transactions", frame)


# ---- plans and limits ---------------------------------------------------------------------------

def test_new_businesses_start_on_starter(client):
    auth, ws = signup(client, "ada@example.com")
    sales(ws, 3)
    s = client.get(f"/v1/workspaces/{ws}/billing", headers=auth).json()
    assert s["plan"]["code"] == "free" and s["usage"] == {"customers": 3, "people": 1}
    assert s["enforced"] is False and s["payments_enabled"] is False
    assert [p["code"] for p in s["plans"]] == ["free", "growth", "business"]


def test_customer_limit_applies_to_training_and_refresh_when_switched_on(client, small_plans):
    auth, ws = signup(client, "ada@example.com")
    sales(ws, 3)
    r = client.post("/v1/model/train", headers={**auth, "X-Workspace-Id": ws})
    assert r.status_code == 402 and "Plan page" in r.json()["detail"]
    r = client.post("/v1/scores/refresh", headers={**auth, "X-Workspace-Id": ws})
    assert r.status_code == 422  # no model yet; the limit is checked once there is one


def test_people_limit_counts_invitations(client, small_plans):
    auth, ws = signup(client, "ada@example.com")
    assert client.post(f"/v1/workspaces/{ws}/members", json={"email": "new@example.com", "role": "agent"},
                       headers=auth).status_code == 201
    r = client.post(f"/v1/workspaces/{ws}/members", json={"email": "two@example.com", "role": "agent"}, headers=auth)
    assert r.status_code == 402


# ---- paying -------------------------------------------------------------------------------------

def test_checkout_needs_payments_set_up_a_confirmed_email_and_a_paid_plan(client, monkeypatch):
    auth, ws = signup(client, "ada@example.com", verified=False)
    url = f"/v1/workspaces/{ws}/billing/checkout"
    assert client.post(url, json={"plan": "growth"}, headers=auth).status_code == 503
    monkeypatch.setenv("CUSTINTEL_PAYSTACK_SECRET_KEY", SECRET)
    assert client.post(url, json={"plan": "growth"}, headers=auth).status_code == 403
    assert client.post(url, json={"plan": "free"}, headers=auth).status_code == 422


def test_only_owners_pay_or_see_payments(client, monkeypatch):
    owner, ws = signup(client, "ada@example.com")
    manager, _ = signup(client, "bo@example.com", business="Bo's own")
    client.post(f"/v1/workspaces/{ws}/members", json={"email": "bo@example.com", "role": "manager"}, headers=owner)
    monkeypatch.setenv("CUSTINTEL_PAYSTACK_SECRET_KEY", SECRET)
    assert client.post(f"/v1/workspaces/{ws}/billing/checkout", json={"plan": "growth"},
                       headers=manager).status_code == 403
    assert "payments" not in client.get(f"/v1/workspaces/{ws}/billing", headers=manager).json()
    stranger, _ = signup(client, "cy@example.com", business="Cy")
    assert client.get(f"/v1/workspaces/{ws}/billing", headers=stranger).status_code == 404


def test_checkout_only_sends_people_to_paystack(client, monkeypatch):
    auth, ws = signup(client, "ada@example.com")
    monkeypatch.setenv("CUSTINTEL_PAYSTACK_SECRET_KEY", SECRET)
    monkeypatch.setattr(billing, "_paystack", lambda *a, **k: {"authorization_url": "https://evil.example.com/pay"})
    r = client.post(f"/v1/workspaces/{ws}/billing/checkout", json={"plan": "growth"}, headers=auth)
    assert r.status_code == 502


def test_signed_webhook_upgrades_once(client, monkeypatch):
    auth, ws = signup(client, "ada@example.com")
    ref = start_checkout(client, monkeypatch, auth, ws)
    assert ref.startswith("ci_")
    amount = billing.plans()["growth"].price_ngn * 100
    raw, headers = signed(charge(ref, amount))
    bad = client.post("/v1/billing/paystack/webhook", content=raw, headers={**headers, "x-paystack-signature": "0" * 128})
    assert bad.status_code == 401
    assert client.post("/v1/billing/paystack/webhook", content=raw, headers=headers).status_code == 200
    s = client.get(f"/v1/workspaces/{ws}/billing", headers=auth).json()
    assert s["plan"]["code"] == "growth" and s["payments"][0]["status"] == "paid"
    end = s["current_period_end"]
    assert 29 * 86400 < end - time.time() <= 30 * 86400
    client.post("/v1/billing/paystack/webhook", content=raw, headers=headers)  # Paystack retries
    assert client.get(f"/v1/workspaces/{ws}/billing", headers=auth).json()["current_period_end"] == end


def test_wrong_amount_or_currency_does_not_upgrade(client, monkeypatch):
    auth, ws = signup(client, "ada@example.com")
    ref = start_checkout(client, monkeypatch, auth, ws)
    raw, headers = signed(charge(ref, 100))
    client.post("/v1/billing/paystack/webhook", content=raw, headers=headers)
    s = client.get(f"/v1/workspaces/{ws}/billing", headers=auth).json()
    assert s["plan"]["code"] == "free" and s["payments"][0]["status"] == "failed"
    ref2 = start_checkout(client, monkeypatch, auth, ws)
    raw, headers = signed(charge(ref2, billing.plans()["growth"].price_ngn * 100, currency="USD"))
    client.post("/v1/billing/paystack/webhook", content=raw, headers=headers)
    assert client.get(f"/v1/workspaces/{ws}/billing", headers=auth).json()["plan"]["code"] == "free"


def test_verify_asks_paystack_for_this_businesss_payment_only(client, monkeypatch):
    auth, ws = signup(client, "ada@example.com")
    ref = start_checkout(client, monkeypatch, auth, ws)
    amount = billing.plans()["growth"].price_ngn * 100
    monkeypatch.setattr(billing, "_paystack", lambda m, p, b=None: {"amount": amount, "currency": "NGN", "status": "success"})
    other, other_ws = signup(client, "bo@example.com", business="Bo")
    assert client.post(f"/v1/workspaces/{other_ws}/billing/verify", json={"reference": ref},
                       headers=other).status_code == 404
    r = client.post(f"/v1/workspaces/{ws}/billing/verify", json={"reference": ref}, headers=auth)
    assert r.status_code == 200 and r.json()["plan"]["code"] == "growth"


def test_lapsed_plan_falls_back_to_starter(client, monkeypatch):
    auth, ws = signup(client, "ada@example.com")
    ref = start_checkout(client, monkeypatch, auth, ws)
    raw, headers = signed(charge(ref, billing.plans()["growth"].price_ngn * 100))
    client.post("/v1/billing/paystack/webhook", content=raw, headers=headers)
    with get_control_plane()._conn() as conn:
        conn.execute("UPDATE subscriptions SET current_period_end = ?", (time.time() - 4 * 86400,))
    s = client.get(f"/v1/workspaces/{ws}/billing", headers=auth).json()
    assert s["plan"]["code"] == "free" and s["lapsed"] is True


def test_admin_can_give_a_plan_by_hand(client):
    admin, _ = signup(client, "admin@example.com", business="Admin")
    auth, ws = signup(client, "ada@example.com")
    r = client.post(f"/v1/admin/workspaces/{ws}/plan", json={"plan": "growth", "days": 60}, headers=admin)
    assert r.status_code == 200 and r.json()["plan"] == "growth"
    assert client.post(f"/v1/admin/workspaces/{ws}/plan", json={"plan": "growth", "days": 60},
                       headers=auth).status_code == 403
    listed = client.get("/v1/admin/workspaces", headers=admin).json()["workspaces"]
    assert any(w["id"] == ws and w["plan"] == "growth" for w in listed)
