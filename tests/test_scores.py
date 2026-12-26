"""Stage 4: each business's scores, segments and call list, with honest staleness."""

from __future__ import annotations

import io

import pandas as pd
import pytest

from custintel import scoring
from tests.test_accounts import signup


@pytest.fixture
def trained(make_client):
    c = make_client()
    owner, ws = signup(c, "ada@example.com")
    owner = {**owner, "X-Workspace-Id": ws}
    viewer, _ = signup(c, "vi@example.com", "Their own shop")
    c.post(f"/v1/workspaces/{ws}/members", json={"email": "vi@example.com", "role": "viewer"}, headers=owner)
    viewer = {**viewer, "X-Workspace-Id": ws}
    assert c.get("/v1/scores", headers=owner).status_code == 404  # nothing yet, said plainly
    c.post("/v1/data/sample", headers=owner)
    assert c.post("/v1/model/train", headers=owner).status_code == 200
    return c, owner, viewer, ws


def test_phone_numbers():
    assert scoring.nigerian_phone("0803 123 4567") == "+2348031234567"
    assert scoring.nigerian_phone("+2349012345678") == "+2349012345678"
    assert scoring.nigerian_phone("C00012") == "" and scoring.nigerian_phone("0603123456") == ""


def test_scores_segments_and_one_customer(trained):
    c, owner, viewer, _ = trained
    r = c.get("/v1/scores?limit=5", headers=viewer).json()
    assert r["status"]["stale"] is False and r["status"]["customers_scored"] == r["total"] > 1000
    rows = r["customers"]
    assert [x["value_at_risk_ngn"] for x in rows] == sorted((x["value_at_risk_ngn"] for x in rows), reverse=True)
    assert all(0 <= x["chance_of_stopping"] <= 1 and isinstance(x["reasons"], list) for x in rows)
    risky = c.get("/v1/scores?sort=risk&min_risk=0.8&limit=500", headers=viewer).json()
    assert risky["total"] > 0 and all(x["chance_of_stopping"] >= 0.8 for x in risky["customers"])
    page2 = c.get("/v1/scores?limit=5&offset=5", headers=viewer).json()["customers"]
    assert {x["customer_id"] for x in page2}.isdisjoint(x["customer_id"] for x in rows)

    seg = c.get("/v1/segments", headers=viewer).json()
    assert sum(s["customers"] for s in seg["segments"]) == seg["customers"]
    assert abs(sum(s["share_of_value_at_risk"] for s in seg["segments"]) - 1) < 0.01
    name = seg["segments"][0]["segment"]
    only = c.get("/v1/scores", params={"segment": name, "limit": 500}, headers=viewer).json()
    assert only["total"] == seg["segments"][0]["customers"] and {x["segment"] for x in only["customers"]} == {name}

    first = rows[0]["customer_id"]
    one = c.get(f"/v1/scores/{first}", headers=viewer).json()
    assert one["scored"] and one["call_list_rank"] == 1 and len(one["recent_orders"]) >= 1
    assert c.get(f"/v1/scores/{first}", params={}, headers=owner).json()["customer_id"] == first
    assert c.get("/v1/scores/C99999", headers=viewer).status_code == 404
    assert c.get("/v1/scores", params={"q": first.lower()}, headers=viewer).json()["total"] == 1
    assert c.get("/v1/scores?sort=nonsense", headers=viewer).status_code == 422


def test_call_list_and_csv(trained):
    c, _, viewer, _ = trained
    j = c.get("/v1/call-list?size=50", headers=viewer).json()
    assert j["size"] == 50 and [x["rank"] for x in j["customers"]] == list(range(1, 51))
    assert 0 < j["share_of_all_value_at_risk"] < 1 and j["expected_leavers_on_list"] > 10
    r = c.get("/v1/call-list?size=20&format=csv", headers=viewer)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    table = pd.read_csv(io.BytesIO(r.content), encoding="utf-8-sig")
    assert len(table) == 20 and table["rank"].tolist() == list(range(1, 21))
    assert c.get("/v1/call-list?size=0", headers=viewer).status_code == 422


def test_formula_in_a_name_is_not_run_by_a_spreadsheet(make_client, trained):
    c, owner, _, _ = trained
    top = c.get("/v1/call-list?size=1", headers=owner).json()["customers"][0]["customer_id"]
    c.put("/v1/data/customers", content=f'customer id,name\n{top},"=HYPERLINK(""http://x"",""hi"")"\n'.encode(),
          headers=owner)
    c.post("/v1/scores/refresh", headers=owner)
    body = c.get("/v1/call-list?size=1&format=csv", headers=owner).content.decode("utf-8-sig")
    assert "'=HYPERLINK" in body


def test_new_data_marks_scores_stale_until_refreshed(trained):
    c, owner, viewer, ws = trained
    before = c.get("/v1/scores?limit=1", headers=viewer).json()["status"]
    last = pd.Timestamp(before["scored_as_of"])
    new_sale = f"customer,date,amount\nC00001,{last.date().isoformat()},25000\n"
    assert c.put("/v1/data/transactions", content=new_sale.encode(), headers=owner).json()["saved"] == 1
    st = c.get("/v1/scores?limit=1", headers=viewer).json()["status"]
    assert st["stale"] and "Refresh the scores" in st["stale_reasons"][0]
    assert c.post("/v1/scores/refresh", headers=viewer).status_code == 403
    after = c.post("/v1/scores/refresh", headers=owner).json()
    assert after["stale"] is False and after["model_trained_at"] == before["model_trained_at"]
    audit = c.get(f"/v1/workspaces/{ws}/audit", headers=owner).json()["entries"]
    assert any(e["action"] == "scores.refresh" for e in audit)


def test_old_sales_are_flagged(trained, monkeypatch):
    c, owner, viewer, _ = trained
    # The made-up shop's last sale is in mid 2026; pretend today is much later.
    real = pd.Timestamp.now
    monkeypatch.setattr(pd.Timestamp, "now", classmethod(lambda cls, tz=None: real(tz) + pd.Timedelta(days=400)))
    st = c.get("/v1/segments", headers=viewer).json()["status"]
    assert st["stale"] and "days old" in st["stale_reasons"][-1]


def test_another_business_sees_none_of_it(trained):
    c, _, _, ws = trained
    other, other_ws = signup(c, "bo@example.com", "Bo Foods")
    assert c.get("/v1/call-list", headers={**other, "X-Workspace-Id": other_ws}).status_code == 404
    assert c.get("/v1/call-list", headers={**other, "X-Workspace-Id": ws}).status_code == 404
