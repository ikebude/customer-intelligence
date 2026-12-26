"""Stage 5: campaigns, calls shared out, outcomes, drafts staff send themselves, and what
contacting customers saved against a group kept aside."""

from __future__ import annotations

from urllib.parse import unquote

import pandas as pd
import pytest

from custintel import actions, store
from tests.test_accounts import signup


def test_one_in_each_block_is_kept_aside():
    rows = pd.DataFrame({"x": range(100)})
    groups = actions._split(rows, 0.2, seed=1)
    assert groups.count("holdout") == 20
    assert all(groups[i:i + 5].count("holdout") == 1 for i in range(0, 100, 5))
    assert actions._split(rows, 0.0, seed=1).count("holdout") == 0


def test_message_fills_only_name_and_business():
    assert actions.fill("Hi {name}, {business} misses you {0} {__class__}", "ADA obi", "Ada Stores") == \
        "Hi Ada, Ada Stores misses you {0} {__class__}"
    assert actions.fill("Hi {name}", "", "X") == "Hi there"


@pytest.fixture
def shop(make_client):
    c = make_client()
    owner, ws = signup(c, "ada@example.com")
    owner = {**owner, "X-Workspace-Id": ws}
    team = {}
    for email, role in (("ag@example.com", "agent"), ("ag2@example.com", "agent"), ("vi@example.com", "viewer")):
        h, _ = signup(c, email, "Their own shop")
        c.post(f"/v1/workspaces/{ws}/members", json={"email": email, "role": role}, headers=owner)
        team[role if role not in team else "agent2"] = {**h, "X-Workspace-Id": ws}
    ids = {m["email"]: m["id"] for m in c.get(f"/v1/workspaces/{ws}/members", headers=owner).json()["members"]}
    c.post("/v1/data/sample", headers=owner)
    assert c.post("/v1/model/train", headers=owner).status_code == 200
    return c, owner, ws, team, ids


def test_campaign_calls_drafts_and_outcomes(shop):
    c, owner, ws, team, ids = shop
    body = {"name": "December win-back", "size": 50, "holdout_share": 0.2,
            "message": "Hello {name}, it's {business}. We have something for you this week."}
    assert c.post("/v1/campaigns", json=body, headers=team["viewer"]).status_code == 403
    assert c.post("/v1/campaigns", json={**body, "holdout_share": 0.33}, headers=owner).status_code == 422
    camp = c.post("/v1/campaigns", json=body, headers=owner).json()
    assert (camp["to_contact"], camp["kept_aside"]) == (40, 10)
    cid = camp["id"]

    # A customer on the list gets a name, a phone and an email, then the scores are refreshed.
    first = next(x for x in camp["customers"] if x["group"] == "contact")["customer_id"]
    held = next(x for x in camp["customers"] if x["group"] == "holdout")["customer_id"]
    c.put("/v1/data/customers", content=f"Customer ID,Name,Phone,Email\n{first},Ada Obi,0803 123 4567,ada@shop.ng\n".encode(),
          headers=owner)
    assert c.post("/v1/campaigns", json={**body, "name": "Too soon"}, headers=owner).status_code == 409  # stale
    c.post("/v1/scores/refresh", headers=owner)

    # Only agents and above can take calls; they're shared out in turn.
    assert c.post(f"/v1/campaigns/{cid}/assign", json={"user_ids": [ids["vi@example.com"]]},
                  headers=owner).status_code == 422
    r = c.post(f"/v1/campaigns/{cid}/assign", json={"user_ids": [ids["ag@example.com"], ids["ag2@example.com"]]},
               headers=owner)
    assert r.json() == {"assigned": 40}
    mine = c.get("/v1/my-calls", headers=team["agent"]).json()["calls"]
    theirs = c.get("/v1/my-calls", headers=team["agent2"]).json()["calls"]
    assert len(mine) == len(theirs) == 20
    assert held not in {x["customer_id"] for x in mine + theirs}  # the group kept aside is never handed out
    call = next(x for x in mine + theirs if x["customer_id"] == first)
    assert call["message"] == "Hello Ada, it's Ada Stores. We have something for you this week."
    assert call["whatsapp_link"].startswith("https://wa.me/2348031234567?text=Hello%20Ada")
    assert unquote(call["email_link"]).startswith("mailto:ada@shop.ng?subject=A note from Ada Stores")
    assert c.get("/v1/my-calls", headers=team["viewer"]).status_code == 403

    # Agents record their own calls only, never the group kept aside.
    agent_h = team["agent"] if call in mine else team["agent2"]
    other_h = team["agent2"] if call in mine else team["agent"]
    out = {"customer_id": first, "outcome": "promised_to_buy", "note": "Wants the new stock"}
    assert c.post(f"/v1/campaigns/{cid}/outcomes", json=out, headers=other_h).status_code == 403
    assert c.post(f"/v1/campaigns/{cid}/outcomes", json=out, headers=agent_h).json()["label"].startswith("Spoke")
    assert c.post(f"/v1/campaigns/{cid}/outcomes", json={**out, "customer_id": held},
                  headers=owner).status_code == 409
    assert c.post(f"/v1/campaigns/{cid}/outcomes", json={**out, "outcome": "sold"}, headers=owner).status_code == 422
    assert len(c.get("/v1/my-calls", headers=agent_h).json()["calls"]) == 19
    detail = c.get(f"/v1/campaigns/{cid}", headers=team["viewer"]).json()
    assert detail["done"] == 1 and detail["outcomes"] == {"promised_to_buy": 1}

    # Someone who asks not to be contacted stays off later campaigns until a manager says otherwise.
    second = mine[1]["customer_id"] if call is not mine[1] else mine[2]["customer_id"]
    c.post(f"/v1/campaigns/{cid}/outcomes", json={"customer_id": second, "outcome": "do_not_contact"}, headers=owner)
    assert [x["customer_id"] for x in c.get("/v1/do-not-contact", headers=owner).json()["customers"]] == [second]
    c.post(f"/v1/campaigns/{cid}/close", headers=owner)
    assert c.post(f"/v1/campaigns/{cid}/outcomes", json=out, headers=owner).status_code == 409
    nxt = c.post("/v1/campaigns", json={**body, "name": "January", "size": 2000}, headers=owner).json()
    assert second not in {x["customer_id"] for x in nxt["customers"]}
    assert c.delete(f"/v1/do-not-contact/{second}", headers=owner).status_code == 204
    exported = c.get(f"/v1/workspaces/{ws}/data", headers=owner).json()
    assert len(exported["campaigns"]) == 2 and exported["campaigns"][1]["name"] == "December win-back"


def test_results_compare_contacted_with_kept_aside(shop):
    c, owner, ws, _, _ = shop
    camp = c.post("/v1/campaigns", json={"name": "Test", "size": 400, "holdout_share": 0.25}, headers=owner).json()
    cid = camp["id"]
    r = c.get(f"/v1/campaigns/{cid}/results", headers=owner).json()
    assert r["ready"] is False and "Too early" in r["detail"]
    # Later sales: every contacted customer buys again, half of those kept aside do.
    start = pd.Timestamp(camp["start_date"])
    contact = [x["customer_id"] for x in camp["customers"] if x["group"] == "contact"]
    held = [x["customer_id"] for x in camp["customers"] if x["group"] == "holdout"]
    buyers = contact + held[: len(held) // 2]
    later = pd.DataFrame({"customer_id": buyers, "date": start + pd.Timedelta(days=10), "amount_ngn": 5000.0,
                          "payment_method": "Cash"})
    later = pd.concat([later, later.head(1).assign(date=start + pd.Timedelta(days=40))])
    store.save(ws, "transactions", later)
    res = c.get(f"/v1/campaigns/{cid}/results", headers=owner).json()
    assert res["ready"] and res["contacted_group"]["rate"] == 1.0 and res["kept_aside_group"]["rate"] == 0.5
    assert res["difference"]["rate_95ci"][0] > 0 and res["verdict"].startswith("Contacting customers worked")
    assert res["difference"]["extra_customers_kept"] == pytest.approx(150, abs=1)


def test_nobody_kept_aside_means_no_measurement(shop):
    c, owner, _, _, _ = shop
    camp = c.post("/v1/campaigns", json={"name": "All", "size": 20, "holdout_share": 0.0}, headers=owner).json()
    assert camp["kept_aside"] == 0
    assert "can't be measured" in c.get(f"/v1/campaigns/{camp['id']}/results", headers=owner).json()["detail"]


def test_another_business_sees_no_campaigns(shop):
    c, owner, ws, _, _ = shop
    cid = c.post("/v1/campaigns", json={"name": "Mine", "size": 20}, headers=owner).json()["id"]
    other, other_ws = signup(c, "bo@example.com", "Bo Foods")
    h = {**other, "X-Workspace-Id": other_ws}
    assert c.get("/v1/campaigns", headers=h).json()["campaigns"] == []
    assert c.get(f"/v1/campaigns/{cid}", headers=h).status_code == 404
    assert c.get(f"/v1/campaigns/{cid}", headers={**other, "X-Workspace-Id": ws}).status_code == 404
