"""Stage 3: a business uploads its own customers, sales and complaints, and trains and judges a
model on its own history. One business never sees another's data."""

from __future__ import annotations

import io
import zipfile
from datetime import date

import pandas as pd
import pytest

from custintel import ingest, store, training, xlsx
from custintel.auth import workspace_dir
from tests.test_accounts import PW, signup

MESSY_SALES = (
    "Ada Stores sales export\n"
    "Date,Customer Phone,Total (NGN),Payment\n"
    '05/03/2026,08031234567,"₦12,500.00",cash\n'
    "2026-03-06,08031234567,abc,Cash\n"
    ",08031234567,500,Cash\n"
    "07-Mar-2026,08090000000,(2000),POS\n"
    "08-Mar-2026,,700,POS\n"
    "09/03/2026,08090000000,N3500,Bank transfer\n"
    "01/01/1990,08090000000,100,POS\n"
)


# ---- reading files -------------------------------------------------------------------------

def test_messy_sales_file_is_cleaned_and_bad_rows_listed():
    p = ingest.parse("transactions", ingest.rows_from_csv(MESSY_SALES), today=date(2026, 3, 10))
    assert p.mapping == {"customer_id": "Customer Phone", "date": "Date", "amount_ngn": "Total (NGN)",
                         "payment_method": "Payment"}
    assert p.frame["amount_ngn"].tolist() == [12500.0, 3500.0]
    assert [d.date().isoformat() for d in p.frame["date"]] == ["2026-03-05", "2026-03-09"]  # day first
    assert p.frame["payment_method"].tolist() == ["Cash", "Transfer"]
    assert p.frame["customer_id"].tolist() == ["08031234567", "08090000000"]  # leading zero kept
    assert [(s["line"], s["reason"]) for s in p.skipped] == [
        (4, "no amount I can read"), (5, "no date I can read"),
        (6, "refund or zero amount (upload refunds as interactions)"), (7, "no customer"),
        (9, "date is out of range")]


def test_semicolons_named_columns_and_future_dates():
    text = "Kunde;When;Paid\nC1;2026-01-02;1000\nC2;2030-01-01;1000\n"
    with pytest.raises(ingest.IngestError, match="couldn't find the columns"):
        ingest.parse("transactions", ingest.rows_from_csv(text))
    p = ingest.parse("transactions", ingest.rows_from_csv(text),
                     {"customer_id": "Kunde", "date": "When", "amount_ngn": "Paid"}, today=date(2026, 3, 1))
    assert len(p.frame) == 1 and p.skipped == [{"line": 3, "reason": "date is out of range"}]


def test_complaint_words_and_customer_list():
    rows = ingest.rows_from_csv("customer,date,issue\nC1,2026-01-02,Order arrived 3 days late\n"
                                "C1,2026-01-03,Asked for money back\nC2,2026-01-04,Rude rider\n"
                                "C2,2026-01-05,Thank you note\n")
    p = ingest.parse("interactions", rows, today=date(2026, 2, 1))
    assert p.frame["kind"].tolist() == ["late_delivery", "refund", "complaint"]
    assert p.skipped[0]["reason"] == "not a complaint, late delivery or refund"
    rows = ingest.rows_from_csv("Customer ID,Name,City,Loyalty,Joined\nC1,Ada,Lagos,Yes,12/05/2025\nC2,Bo,,no,\n")
    c = ingest.parse("customers", rows).frame
    assert c["loyalty_member"].tolist() == [1, 0] and c["city"].tolist() == ["Lagos", "Unknown"]
    assert c["signup_date"].iloc[0] == pd.Timestamp("2025-05-12")


def _xlsx(rows: list[list], extra: dict[str, str] | None = None) -> bytes:
    strings: list[str] = []
    cells = []
    for r, row in enumerate(rows, start=1):
        out = []
        for c, v in enumerate(row):
            ref = f"{chr(65 + c)}{r}"
            if isinstance(v, date):
                out.append(f'<c r="{ref}" s="1"><v>{(v - date(1899, 12, 30)).days}</v></c>')
            elif isinstance(v, (int, float)):
                out.append(f'<c r="{ref}"><v>{v}</v></c>')
            else:
                strings.append(v)
                out.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
        cells.append(f'<row r="{r}">{"".join(out)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    files = {
        "xl/workbook.xml": f'<workbook {ns} {rel}><sheets><sheet name="Sales" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                      '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/sharedStrings.xml": f'<sst {ns}>' + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>",
        "xl/styles.xml": f'<styleSheet {ns}><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>',
        "xl/worksheets/sheet1.xml": f'<worksheet {ns}><sheetData>{"".join(cells)}</sheetData></worksheet>',
        **(extra or {}),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, body in files.items():
            z.writestr(name, body)
    return buf.getvalue()


def test_excel_files_are_read_and_unsafe_ones_refused():
    raw = _xlsx([["Customer", "Order date", "Amount"], ["C1", date(2026, 2, 3), 4500], ["C2", date(2026, 2, 4), 120.5]])
    assert xlsx.read_rows(raw) == [["Customer", "Order date", "Amount"], ["C1", "2026-02-03", "4500"],
                                   ["C2", "2026-02-04", "120.5"]]
    evil = _xlsx([["a"]], {"xl/sharedStrings.xml": '<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><sst/>'})
    with pytest.raises(xlsx.XlsxError, match="aren't allowed"):
        xlsx.read_rows(evil)
    with pytest.raises(xlsx.XlsxError, match="isn't an Excel"):
        xlsx.read_rows(b"PK not really a zip")


# ---- saving ---------------------------------------------------------------------------------

def test_the_same_file_twice_is_not_counted_twice(make_client):
    make_client()
    ws = "ws_" + "1" * 16
    frame = pd.DataFrame({"customer_id": ["C1", "C1", "C2"], "date": pd.to_datetime(["2026-01-01"] * 3),
                          "amount_ngn": [500.0, 500.0, 900.0], "payment_method": ["Cash"] * 3})
    assert store.save(ws, "transactions", frame) == {"saved": 3, "already_there": 0, "total": 3}
    assert store.save(ws, "transactions", frame) == {"saved": 0, "already_there": 3, "total": 3}
    assert store.save(ws, "transactions", frame.head(1), "replace")["total"] == 1
    path = workspace_dir(ws) / "transactions.csv"
    assert oct(path.stat().st_mode)[-3:] == "600"
    assert store.load(ws, "transactions")["customer_id"].tolist() == ["C1"]


# ---- the API ----------------------------------------------------------------------------------

@pytest.fixture
def shop(make_client):
    c = make_client()
    owner, ws = signup(c, "ada@example.com")
    people = {}
    for email, role in (("mo@example.com", "manager"), ("vi@example.com", "viewer")):
        h, _ = signup(c, email, "Their own shop")
        c.post(f"/v1/workspaces/{ws}/members", json={"email": email, "role": role}, headers=owner)
        people[role] = {**h, "X-Workspace-Id": ws}
    return c, {**owner, "X-Workspace-Id": ws}, ws, people


def test_upload_preview_and_who_may_do_it(shop):
    c, owner, ws, people = shop
    body = MESSY_SALES.encode()
    r = c.post("/v1/data/transactions/preview", content=body, headers=people["manager"])
    assert r.status_code == 200 and r.json()["rows_ok"] == 2 and r.json()["rows_skipped"] == 5
    assert r.json()["sample"][0] == {"customer_id": "08031234567", "date": "2026-03-05", "amount_ngn": 12500.0,
                                     "payment_method": "Cash"}
    assert c.get("/v1/data", headers=owner).json()["tables"]["transactions"]["rows"] == 0  # preview saves nothing
    assert c.put("/v1/data/transactions", content=body, headers=people["viewer"]).status_code == 403
    r = c.put("/v1/data/transactions", content=body, headers=people["manager"])
    assert r.status_code == 200 and r.json()["saved"] == 2
    assert r.json()["skipped_by_reason"]["no customer"] == 1
    summary = c.get("/v1/data", headers=people["viewer"]).json()["tables"]["transactions"]
    assert summary == {"rows": 2, "from": "2026-03-05", "to": "2026-03-09", "customers": 2, "revenue_ngn": 16000}
    audit = c.get(f"/v1/workspaces/{ws}/audit", headers=owner).json()["entries"]
    assert any(e["action"] == "data.upload.transactions" for e in audit)


def test_bad_uploads_get_plain_answers(shop):
    c, owner, _, _ = shop
    assert c.put("/v1/data/transactions", content=b"", headers=owner).status_code == 422
    r = c.put("/v1/data/transactions", content=b"a,b\n1,2\n", headers=owner)
    assert r.status_code == 422 and "couldn't find the columns" in r.json()["detail"]
    r = c.put("/v1/data/transactions", content=b"customer,date,amount\nC1,someday,5\n", headers=owner)
    assert r.status_code == 422 and r.json()["detail"]["rows_skipped"] == 1
    assert c.put("/v1/data/transactions?columns=nope", content=b"x", headers=owner).status_code == 422
    assert c.put("/v1/data/payroll", content=b"x", headers=owner).status_code == 422
    # Uploads may be large; everything else stays small.
    assert c.post("/v1/auth/login", content=b"x" * 70_000, headers={"Content-Type": "application/json"}).status_code == 413


def test_excel_upload_through_the_api(shop):
    c, owner, _, _ = shop
    raw = _xlsx([["Customer", "Order date", "Amount"], ["C1", date(2026, 2, 3), 4500]])
    r = c.put("/v1/data/transactions", content=raw, headers=owner)
    assert r.status_code == 200 and r.json()["saved"] == 1


def test_one_business_never_sees_anothers_data(shop):
    c, owner, ws, _ = shop
    c.put("/v1/data/transactions", content=MESSY_SALES.encode(), headers=owner)
    other, other_ws = signup(c, "bo@example.com", "Bo Foods")
    assert c.get("/v1/data", headers={**other, "X-Workspace-Id": other_ws}).json()["tables"]["transactions"]["rows"] == 0
    assert c.get("/v1/data", headers={**other, "X-Workspace-Id": ws}).status_code == 404


def test_train_on_own_history_then_read_the_scorecard(shop):
    c, owner, ws, people = shop
    assert c.get("/v1/model/scorecard", headers=owner).status_code == 404
    r = c.post("/v1/model/train", headers=owner)
    assert r.status_code == 422 and "Upload your sales first" in r.json()["detail"]
    assert c.post("/v1/data/sample", headers=people["viewer"]).status_code == 403
    assert c.post("/v1/data/sample", headers=people["manager"]).json()["tables"]["transactions"]["saved"] > 40_000
    assert c.post("/v1/model/train", headers=people["viewer"]).status_code == 403
    card = c.post("/v1/model/train", headers=people["manager"]).json()
    assert card["test_date"] > max(card["learned_from_dates"])
    assert card["chosen_model"] in ("boosted", "simple")
    assert card["model"]["pr_auc"] > card["random_pick_pr_auc"] + 0.3  # far better than picking at random
    assert card["customers_scored"] > 1000 and card["limits"]
    assert c.get("/v1/model/scorecard", headers=people["viewer"]).json() == card
    scores = pd.read_csv(workspace_dir(ws) / "scores.csv")
    assert scores["value_at_risk_ngn"].is_monotonic_decreasing and scores["reasons"].notna().mean() > 0.5
    exported = c.get(f"/v1/workspaces/{ws}/data", headers=owner).json()
    assert len(exported["transactions"]) > 40_000 and exported["model_scorecard"]["test_date"] == card["test_date"]
    assert c.delete("/v1/data/interactions", headers=people["manager"]).status_code == 204
    assert c.get("/v1/data", headers=owner).json()["tables"]["interactions"]["rows"] == 0


def test_too_little_history_is_said_plainly(make_client):
    make_client()
    ws = "ws_" + "2" * 16
    frame = pd.DataFrame({"customer_id": ["C1", "C2"], "date": pd.to_datetime(["2026-01-01", "2026-03-01"]),
                          "amount_ngn": [500.0, 900.0], "payment_method": ["Cash", "POS"]})
    store.save(ws, "transactions", frame)
    with pytest.raises(training.NotEnoughData, match="cover 59 days"):
        training.train(ws)
    rng = pd.date_range("2025-01-01", "2026-03-01", freq="7D")
    small = pd.DataFrame({"customer_id": [f"C{i % 30}" for i in range(len(rng) * 3)],
                          "date": list(rng) * 3, "amount_ngn": 1000.0, "payment_method": "Cash"})
    store.save(ws, "transactions", small, "replace")
    with pytest.raises(training.NotEnoughData, match="Not enough customers"):
        training.train(ws)


def test_api_key_can_upload(shop):
    c, owner, ws, _ = shop
    key = c.post(f"/v1/workspaces/{ws}/api-keys", json={"name": "Till sync"}, headers=owner).json()["key"]
    r = c.put("/v1/data/transactions", content=MESSY_SALES.encode(), headers={"X-API-Key": key})
    assert r.status_code == 200
    audit = c.get(f"/v1/workspaces/{ws}/audit", headers=owner).json()["entries"]
    assert any("(API key)" in (e["detail"] or "") for e in audit)


