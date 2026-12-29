"""Dec 2026 revamp: one buyer however their phone is written, item rows folded into orders,
dates read one way per column, naira amounts, and the account basics."""

from __future__ import annotations

from custintel import ingest
from tests.test_accounts import signup


def test_one_buyer_however_their_phone_is_written():
    rows = [["Customer Phone", "Date", "Amount"],
            ["08031234567", "03/12/2026", "5,000"],
            ["+234 803 123 4567", "10/12/2026", "N7,500"],
            ["8031234567", "17/12/2026", "2.5k"],  # Excel dropped the 0
            ["C-019", "18/12/2026", "1000"]]
    p = ingest.parse("transactions", rows)
    assert sorted(set(p.frame["customer_id"])) == ["08031234567", "C-019"]
    assert p.ids_merged == 2
    assert list(p.frame["amount_ngn"]) == [5000.0, 7500.0, 2500.0, 1000.0]


def test_item_rows_of_one_order_become_one_order():
    # Shopify: one row per item, the order's name repeated, the total on the first row only.
    rows = [["Name", "Order", "Customer", "Created at", "Total"],
            ["x", "#1001", "ada@shop.ng", "2026-12-01", "12000"],
            ["x", "#1001", "ada@shop.ng", "2026-12-01", ""],
            ["x", "#1002", "ada@shop.ng", "2026-12-05", "3000"],
            ["x", "#1002", "ada@shop.ng", "2026-12-05", "2000"]]  # a POS list with a price per line
    p = ingest.parse("transactions", rows)
    assert len(p.frame) == 2 and list(p.frame["amount_ngn"]) == [12000.0, 5000.0]
    assert p.lines_folded == 2 and p.skipped == []


def test_a_month_first_file_is_read_month_first_throughout():
    rows = [["Customer", "Date", "Amount"], ["A", "12/29/2026", "100"], ["B", "03/04/2026", "100"]]
    p = ingest.parse("transactions", rows)
    assert p.date_order == "mdy"
    assert [d.date().isoformat() for d in p.frame["date"]] == ["2026-12-29", "2026-03-04"]
    rows = [["Customer", "Date", "Amount"], ["A", "29/12/2026", "100"], ["B", "03/04/2026", "100"],
            ["C", "3rd Dec 2026", "100"], ["D", "03 Dec 2026, 14:22", "100"]]
    p = ingest.parse("transactions", rows)
    assert [d.date().isoformat() for d in p.frame["date"]] == ["2026-12-29", "2026-04-03", "2026-12-03", "2026-12-03"]


def test_the_preview_reports_merges_and_folds(make_client):
    c = make_client()
    h, ws = signup(c, "ada@example.com")
    body = "Customer,Date,Amount\n08031234567,03/12/2026,5000\n+2348031234567,04/12/2026,5000\n"
    r = c.post("/v1/data/transactions/preview", content=body.encode(), headers={**h, "X-Workspace-Id": ws})
    assert r.status_code == 200, r.text
    assert r.json()["customers_merged"] == 1 and r.json()["date_order"] == "dmy"


def test_sessions_audit_csv_legal_pages_and_passwords(make_client):
    c = make_client(CUSTINTEL_LEGAL_NAME="Example Ventures")
    h, ws = signup(c, "ada@example.com")
    assert len(c.get("/v1/me/sessions", headers=h).json()["sessions"]) == 1
    text = c.get(f"/v1/workspaces/{ws}/audit.csv", headers=h).text
    assert text.startswith("time_utc,") and "testclient" in text
    assert "Example Ventures" in c.get("/legal/privacy").text
    assert c.get("/.well-known/security.txt").text.startswith("Contact: mailto:")
    weak = c.post("/v1/auth/signup", json={"email": "b@example.com", "password": "password123", "business_name": "B"})
    assert weak.status_code == 422
