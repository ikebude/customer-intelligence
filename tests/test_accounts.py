"""Stage 2: accounts, business workspaces, four roles, API keys, the admin side, and one
business's customers kept from another."""

from __future__ import annotations

import pytest

from custintel import store
from custintel.auth import get_control_plane, workspace_dir

PW = "correct horse battery"


def signup(c, email, business="Ada Stores"):
    r = c.post("/v1/auth/signup", json={"email": email, "password": PW, "business_name": business})
    assert r.status_code == 201, r.text
    j = r.json()
    return {"Authorization": f"Bearer {j['token']}"}, j["workspaces"][0]["id"]


def outbox_links(kind):
    with get_control_plane()._conn() as conn:
        bodies = [r["body"] for r in conn.execute("SELECT body FROM outbox ORDER BY id")]
    marker = f"#{kind}="
    return [b.split(marker, 1)[1].split()[0] for b in bodies if marker in b]


# ---- sign-up, sign-in, passwords -----------------------------------------------------------

def test_signup_creates_the_business_and_its_own_data_folder(make_client):
    c = make_client()
    auth, ws = signup(c, "ada@example.com", "Ada Stores Ikeja")
    me = c.get("/v1/me", headers=auth).json()
    assert me["workspaces"] == [{"id": ws, "name": "Ada Stores Ikeja", "suspended": False, "role": "owner"}]
    folder = workspace_dir(ws)
    assert folder.is_dir() and oct(folder.stat().st_mode)[-3:] == "700"
    assert outbox_links("verify"), "a confirm-your-email link is queued"
    assert c.get("/v1/workspace", headers={**auth, "X-Workspace-Id": ws}).json()["role"] == "owner"


def test_login_logout_and_wrong_password(make_client):
    c = make_client()
    signup(c, "ada@example.com")
    assert c.post("/v1/auth/login", json={"email": "ada@example.com", "password": "nope-nope-nope"}).status_code == 401
    assert c.post("/v1/auth/login", json={"email": "nobody@example.com", "password": PW}).status_code == 401
    tok = c.post("/v1/auth/login", json={"email": " ADA@example.com", "password": PW}).json()["token"]
    auth = {"Authorization": f"Bearer {tok}"}
    assert c.get("/v1/me", headers=auth).status_code == 200
    assert c.post("/v1/auth/logout", headers=auth).status_code == 204
    assert c.get("/v1/me", headers=auth).status_code == 401


def test_bad_signups(make_client):
    c = make_client()
    signup(c, "ada@example.com")
    body = {"password": PW, "business_name": "X"}
    assert c.post("/v1/auth/signup", json={"email": "ada@example.com", **body}).status_code == 409
    assert c.post("/v1/auth/signup", json={"email": "bo@example.com", "password": "short",
                                           "business_name": "X"}).status_code == 422
    assert c.post("/v1/auth/signup", json={"email": "not-an-email", **body}).status_code == 422
    assert c.post("/v1/auth/signup", json={"email": "cy@example.com", "password": PW}).status_code == 422
    closed = make_client(ALLOW_SIGNUP="0")
    assert closed.post("/v1/auth/signup", json={"email": "dee@example.com", **body}).status_code == 403


def test_password_reset_says_the_same_for_unknown_emails(make_client):
    c = make_client()
    signup(c, "ada@example.com")
    same = c.post("/v1/auth/password-reset", json={"email": "ghost@example.com"}).json()
    assert c.post("/v1/auth/password-reset", json={"email": "ada@example.com"}).json() == same
    token = outbox_links("reset")[-1]
    new_pw = "a brand new password"
    assert c.post("/v1/auth/password-reset/confirm", json={"token": token, "password": new_pw}).status_code == 200
    assert c.post("/v1/auth/password-reset/confirm", json={"token": token, "password": new_pw}).status_code == 400
    assert c.post("/v1/auth/login", json={"email": "ada@example.com", "password": new_pw}).status_code == 200


def test_login_throttle_and_rate_limit(make_client):
    c = make_client(AUTH_RATE_LIMIT_PER_MINUTE=100)
    signup(c, "ada@example.com")
    for _ in range(5):
        c.post("/v1/auth/login", json={"email": "ada@example.com", "password": "wrong-wrong-wrong"})
    assert c.post("/v1/auth/login", json={"email": "ada@example.com", "password": PW}).status_code == 429
    tight = make_client(AUTH_RATE_LIMIT_PER_MINUTE=3)
    codes = [tight.post("/v1/auth/password-reset", json={"email": "x@example.com"}).status_code for _ in range(4)]
    assert codes[-1] == 429


# ---- one business's customers are its own ---------------------------------------------------

def test_another_business_gets_the_same_404_as_no_business(make_client):
    c = make_client()
    ada, ada_ws = signup(c, "ada@example.com")
    bo, _ = signup(c, "bo@example.com", "Bo Pharmacy")
    sneaky = {**bo, "X-Workspace-Id": ada_ws}
    fake = {**bo, "X-Workspace-Id": "ws_ffffffffffffffff"}
    assert c.get("/v1/workspace", headers=sneaky).status_code == 404
    assert c.get("/v1/workspace", headers=fake).status_code == 404
    for path in (f"/v1/workspaces/{ada_ws}/members", f"/v1/workspaces/{ada_ws}/data",
                 f"/v1/workspaces/{ada_ws}/api-keys", f"/v1/workspaces/{ada_ws}/audit"):
        assert c.get(path, headers=bo).status_code == 404
    assert c.get("/v1/workspace", headers=ada).status_code == 422, "a session must name its workspace"
    assert c.get("/v1/workspace").status_code == 401


# ---- roles and invitations ------------------------------------------------------------------

@pytest.fixture
def team(make_client):
    c = make_client()
    owner, ws = signup(c, "ada@example.com")
    people = {}
    for email, role in (("mo@example.com", "manager"), ("ag@example.com", "agent"), ("vi@example.com", "viewer")):
        h, _ = signup(c, email, "Their own shop")
        r = c.post(f"/v1/workspaces/{ws}/members", json={"email": email, "role": role}, headers=owner)
        assert r.json()["status"] == "added"
        people[role] = h
    return c, owner, ws, people


def test_roles_decide_who_can_do_what(team):
    c, owner, ws, people = team
    for role, h in people.items():
        assert c.get("/v1/workspace", headers={**h, "X-Workspace-Id": ws}).json()["role"] == role
    # Only owners manage people and keys.
    for role in ("manager", "agent", "viewer"):
        assert c.post(f"/v1/workspaces/{ws}/members", json={"email": "z@example.com", "role": "viewer"},
                      headers=people[role]).status_code == 403
        assert c.post(f"/v1/workspaces/{ws}/api-keys", json={"name": "k"}, headers=people[role]).status_code == 403
    # Everyone in the workspace can read who is in it.
    assert len(c.get(f"/v1/workspaces/{ws}/members", headers=people["viewer"]).json()["members"]) == 4
    # The last owner can't be removed.
    me = c.get("/v1/me", headers=owner).json()["user"]["id"]
    assert c.delete(f"/v1/workspaces/{ws}/members/{me}", headers=owner).status_code == 409


def test_invitation_for_someone_without_an_account(team):
    c, owner, ws, _ = team
    r = c.post(f"/v1/workspaces/{ws}/members", json={"email": "new@example.com", "role": "agent"}, headers=owner)
    assert r.json()["status"] == "invited"
    token = outbox_links("invite")[-1]
    j = c.post("/v1/invites/accept", json={"token": token, "password": PW}).json()
    assert j["new_account"] is True
    h = {"Authorization": f"Bearer {j['token']}", "X-Workspace-Id": ws}
    assert c.get("/v1/workspace", headers=h).json()["role"] == "agent"
    assert c.post("/v1/invites/accept", json={"token": token, "password": PW}).status_code == 400


def test_api_key_acts_on_its_own_workspace_as_a_manager(team):
    c, owner, ws, _ = team
    key = c.post(f"/v1/workspaces/{ws}/api-keys", json={"name": "Sales sync"}, headers=owner).json()
    assert key["key"].startswith("cik_")
    for h in ({"X-API-Key": key["key"]}, {"Authorization": f"Bearer {key['key']}"}):
        assert c.get("/v1/workspace", headers=h).json() == {"id": ws, "name": "Ada Stores", "role": "manager",
                                                             "via": "api_key"}
    # A key ignores any workspace header and can't manage people or keys.
    other = {"X-API-Key": key["key"], "X-Workspace-Id": "ws_ffffffffffffffff"}
    assert c.get("/v1/workspace", headers=other).json()["id"] == ws
    assert c.get(f"/v1/workspaces/{ws}/api-keys", headers={"Authorization": f"Bearer {key['key']}"}).status_code == 401
    listed = c.get(f"/v1/workspaces/{ws}/api-keys", headers=owner).json()["api_keys"]
    assert "key" not in listed[0]
    assert c.delete(f"/v1/workspaces/{ws}/api-keys/{key['id']}", headers=owner).status_code == 204
    assert c.get("/v1/workspace", headers={"X-API-Key": key["key"]}).status_code == 401


def test_close_workspace_removes_its_data_folder(team):
    c, owner, ws, people = team
    (workspace_dir(ws) / "sales.csv").write_text("x")
    assert c.post(f"/v1/workspaces/{ws}/close", json={"confirm_name": "wrong"}, headers=owner).status_code == 422
    assert c.post(f"/v1/workspaces/{ws}/close", json={"confirm_name": "Ada Stores"},
                  headers=people["manager"]).status_code == 403
    r = c.post(f"/v1/workspaces/{ws}/close", json={"confirm_name": "Ada Stores"}, headers=owner)
    assert r.status_code == 200 and r.json()["files_deleted"] == 1
    assert not workspace_dir(ws).exists()
    assert c.get("/v1/workspace", headers={**owner, "X-Workspace-Id": ws}).status_code == 404


# ---- your data and your account ------------------------------------------------------------

def test_owner_downloads_the_workspace(team):
    c, owner, ws, people = team
    r = c.get(f"/v1/workspaces/{ws}/data", headers=owner)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert len(r.json()["members"]) == 4
    assert c.get(f"/v1/workspaces/{ws}/data", headers=people["manager"]).status_code == 403


def test_delete_account(team):
    c, owner, ws, people = team
    # The only owner of a shared workspace has to hand it over first.
    r = c.post("/v1/me/delete", json={"password": PW, "confirm": "DELETE"}, headers=owner)
    assert r.status_code == 409 and "Ada Stores" in r.json()["detail"]
    # An agent leaving keeps the shared workspace and deletes only their own shop.
    agent_own_ws = c.get("/v1/me", headers=people["agent"]).json()["workspaces"]
    own = [w["id"] for w in agent_own_ws if w["id"] != ws]
    assert c.post("/v1/me/delete", json={"password": "wrong-wrong", "confirm": "DELETE"},
                  headers=people["agent"]).status_code == 403
    r = c.post("/v1/me/delete", json={"password": PW, "confirm": "DELETE"}, headers=people["agent"])
    assert r.status_code == 200 and r.json()["workspaces_deleted"] == 1
    assert not workspace_dir(own[0]).exists()
    assert len(c.get(f"/v1/workspaces/{ws}/members", headers=owner).json()["members"]) == 3
    assert c.get("/v1/me", headers=people["agent"]).status_code == 401


# ---- the admin side -------------------------------------------------------------------------

def test_admin_sees_workspaces_and_can_suspend(make_client):
    c = make_client(CUSTINTEL_ADMIN_EMAILS="root@example.com")
    ada, ws = signup(c, "ada@example.com")
    root, _ = signup(c, "root@example.com", "Platform")
    assert c.get("/v1/admin/workspaces", headers=ada).status_code == 403
    listed = c.get("/v1/admin/workspaces", headers=root).json()["workspaces"]
    assert {w["name"] for w in listed} == {"Ada Stores", "Platform"} and all("files" in w for w in listed)
    c.post(f"/v1/admin/workspaces/{ws}/suspend", json={"suspended": True}, headers=root)
    assert c.get("/v1/workspace", headers={**ada, "X-Workspace-Id": ws}).status_code == 403
    emails = c.get("/v1/admin/emails", headers=root).json()["emails"]
    assert emails and all("body" not in e for e in emails)


def test_store_refuses_anything_but_a_workspace_id(make_client):
    make_client()
    with pytest.raises(ValueError):
        store.delete_workspace_data("../../etc")


def test_headers_and_health(make_client):
    c = make_client()
    r = c.get("/health")
    assert r.json()["status"] == "ok"
    assert r.headers["x-frame-options"] == "DENY" and "frame-ancestors" in r.headers["content-security-policy"]
    assert c.get("/v1/me").headers["cache-control"] == "no-store"
    big = c.post("/v1/auth/login", content=b"{" + b" " * 70_000 + b"}", headers={"Content-Type": "application/json"})
    assert big.status_code == 413
