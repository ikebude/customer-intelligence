"""The action loop: campaigns, calls, outcomes, and what the calls actually saved.

A campaign takes the top of the call list. A share of it (20% unless set otherwise) is kept aside
at random and not contacted, so later sales can show whether contacting customers made a
difference. Customers are taken in blocks of similar value at risk and one in each block is kept
aside, so the two groups are alike.

Staff do the contacting themselves. This module only prepares a WhatsApp link or email draft
with the business's own words; it never sends anything.

Each workspace keeps its campaigns in its own SQLite file (actions.db) inside its data folder, so
closing the workspace removes them with everything else.
"""

from __future__ import annotations

import hashlib
import math
import random
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Iterator, Optional
from urllib.parse import quote

import pandas as pd

from custintel import scoring, store

OUTCOMES = {
    "reached": "Spoke to them",
    "promised_to_buy": "Spoke to them; they said they'll buy again",
    "unhappy": "Spoke to them; they're unhappy",
    "no_answer": "No answer",
    "wrong_number": "Wrong number",
    "already_left": "They've moved to another shop",
    "do_not_contact": "Asked not to be contacted",
}
HOLDOUT_SHARES = (0.0, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5)
MAX_TEMPLATE = 1000
MEASURE_DAYS = 90
MIN_DAYS_TO_MEASURE = 21

SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    start_date TEXT NOT NULL,
    holdout_share REAL NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    closed_at REAL
);
CREATE TABLE IF NOT EXISTS campaign_customers (
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    customer_id TEXT NOT NULL,
    grp TEXT NOT NULL CHECK (grp IN ('contact', 'holdout')),
    p_stop REAL NOT NULL,
    value_at_risk REAL NOT NULL,
    assigned_to INTEGER,
    outcome TEXT,
    note TEXT NOT NULL DEFAULT '',
    outcome_by INTEGER,
    outcome_at REAL,
    PRIMARY KEY (campaign_id, customer_id)
);
CREATE INDEX IF NOT EXISTS cc_assigned ON campaign_customers (assigned_to, outcome);
CREATE TABLE IF NOT EXISTS do_not_contact (
    customer_id TEXT PRIMARY KEY,
    added_at REAL NOT NULL,
    added_by TEXT NOT NULL
);
"""


class ActionError(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.message, self.status = message, status


@contextmanager
def _db(ws: str) -> Iterator[sqlite3.Connection]:
    path = store.folder(ws) / "actions.db"
    new = not path.exists()
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        if new:
            path.chmod(0o600)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _split(rows: pd.DataFrame, share: float, seed: int) -> list[str]:
    """Group for each row: one in every block of similar value is kept aside, chosen at random."""
    groups = ["contact"] * len(rows)
    if share <= 0:
        return groups
    block = max(2, round(1 / share))
    rng = random.Random(seed)
    for start in range(0, len(rows), block):
        members = list(range(start, min(start + block, len(rows))))
        if len(members) == block or rng.random() < len(members) / block:
            groups[rng.choice(members)] = "holdout"
    return groups


def create(ws: str, name: str, size: int, created_by: str, holdout_share: float = 0.2,
           segment: Optional[str] = None, min_risk: float = 0.0, message: str = "") -> dict[str, Any]:
    name = " ".join((name or "").split())[:80]
    if not name:
        raise ActionError("Give the campaign a name.")
    if holdout_share not in HOLDOUT_SHARES:
        raise ActionError("Keep aside 0, 10, 15, 20, 25, 30, 40 or 50 percent.")
    if len(message) > MAX_TEMPLATE:
        raise ActionError(f"The message can be at most {MAX_TEMPLATE} characters.")
    st = scoring.status(ws)
    if st["stale"]:
        raise ActionError("The scores are out of date. Refresh them before starting a campaign. "
                          + " ".join(st["stale_reasons"]), 409)
    frame = scoring.load(ws)
    if segment:
        frame = frame[frame["segment"] == segment]
    if min_risk:
        frame = frame[frame["p_stop"] >= min_risk]
    with _db(ws) as conn:
        blocked = {r[0] for r in conn.execute("SELECT customer_id FROM do_not_contact")}
        busy = {r[0] for r in conn.execute(
            "SELECT cc.customer_id FROM campaign_customers cc JOIN campaigns c ON c.id = cc.campaign_id "
            "WHERE c.status = 'open'")}
        frame = frame[~frame["customer_id"].isin(blocked | busy)].head(size)
        if len(frame) < 10:
            raise ActionError("Fewer than 10 customers fit (others may be in an open campaign or asked "
                              "not to be contacted).")
        cur = conn.execute(
            "INSERT INTO campaigns (name, created_at, created_by, start_date, holdout_share, message) "
            "VALUES (?, ?, ?, ?, ?, ?)", (name, time.time(), created_by, st["scored_as_of"], holdout_share, message))
        cid = int(cur.lastrowid)
        seed = int.from_bytes(hashlib.sha256(f"{ws}:{cid}:{time.time_ns()}".encode()).digest()[:4], "big")
        groups = _split(frame, holdout_share, seed)
        conn.executemany(
            "INSERT INTO campaign_customers (campaign_id, customer_id, grp, p_stop, value_at_risk) VALUES (?, ?, ?, ?, ?)",
            [(cid, r.customer_id, g, float(r.p_stop), float(r.value_at_risk_ngn))
             for r, g in zip(frame.itertuples(index=False), groups)])
    return get(ws, cid)


def _campaign(conn: sqlite3.Connection, cid: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM campaigns WHERE id = ?", (cid,)).fetchone()
    if row is None:
        raise ActionError("No campaign with that number.", 404)
    return row


def _summary(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    counts = conn.execute(
        "SELECT grp, COUNT(*) n, SUM(value_at_risk) v, SUM(outcome IS NOT NULL) done, "
        "SUM(assigned_to IS NOT NULL) assigned FROM campaign_customers WHERE campaign_id = ? GROUP BY grp",
        (row["id"],)).fetchall()
    by = {r["grp"]: r for r in counts}
    contact, holdout = by.get("contact"), by.get("holdout")
    outcomes = {r["outcome"]: r["n"] for r in conn.execute(
        "SELECT outcome, COUNT(*) n FROM campaign_customers WHERE campaign_id = ? AND outcome IS NOT NULL "
        "GROUP BY outcome", (row["id"],))}
    return {
        "id": row["id"], "name": row["name"], "status": row["status"], "start_date": row["start_date"],
        "created_by": row["created_by"], "holdout_share": row["holdout_share"], "message": row["message"],
        "to_contact": contact["n"] if contact else 0, "kept_aside": holdout["n"] if holdout else 0,
        "assigned": contact["assigned"] if contact else 0, "done": contact["done"] if contact else 0,
        "value_at_risk_ngn": round((contact["v"] if contact else 0) + (holdout["v"] if holdout else 0)),
        "outcomes": outcomes,
    }


def list_campaigns(ws: str) -> list[dict[str, Any]]:
    with _db(ws) as conn:
        return [_summary(conn, r) for r in conn.execute("SELECT * FROM campaigns ORDER BY id DESC")]


def get(ws: str, cid: int) -> dict[str, Any]:
    with _db(ws) as conn:
        out = _summary(conn, _campaign(conn, cid))
        rows = conn.execute(
            "SELECT customer_id, grp, p_stop, value_at_risk, assigned_to, outcome, note, outcome_at "
            "FROM campaign_customers WHERE campaign_id = ? ORDER BY value_at_risk DESC", (cid,)).fetchall()
    out["customers"] = [{"customer_id": r["customer_id"], "group": r["grp"],
                         "chance_of_stopping": round(r["p_stop"], 3), "value_at_risk_ngn": round(r["value_at_risk"]),
                         "assigned_to": r["assigned_to"], "outcome": r["outcome"], "note": r["note"]} for r in rows]
    return out


def assign(ws: str, cid: int, user_ids: list[int], customer_ids: Optional[list[str]] = None) -> dict[str, Any]:
    """Share the not-yet-assigned calls out in turn (or give the named customers to one person)."""
    if not user_ids:
        raise ActionError("Say who should make the calls.")
    with _db(ws) as conn:
        if _campaign(conn, cid)["status"] != "open":
            raise ActionError("This campaign is closed.", 409)
        if customer_ids:
            if len(user_ids) != 1:
                raise ActionError("Give named customers to one person at a time.")
            q = ",".join("?" * len(customer_ids))
            n = conn.execute(f"UPDATE campaign_customers SET assigned_to = ? WHERE campaign_id = ? AND grp = 'contact' "
                             f"AND outcome IS NULL AND customer_id IN ({q})", (user_ids[0], cid, *customer_ids)).rowcount
        else:
            todo = [r[0] for r in conn.execute(
                "SELECT customer_id FROM campaign_customers WHERE campaign_id = ? AND grp = 'contact' "
                "AND assigned_to IS NULL ORDER BY value_at_risk DESC", (cid,))]
            conn.executemany("UPDATE campaign_customers SET assigned_to = ? WHERE campaign_id = ? AND customer_id = ?",
                             [(user_ids[i % len(user_ids)], cid, c) for i, c in enumerate(todo)])
            n = len(todo)
    return {"assigned": n}


def _first_name(name: str) -> str:
    return name.split()[0].title() if name.strip() else ""


def fill(template: str, name: str, business: str) -> str:
    """Only {name} and {business} are filled in; anything else is left as typed."""
    first = _first_name(name)
    text = template.replace("{name}", first or "there").replace("{business}", business)
    return text.replace("  ", " ").strip()


def _drafts(text: str, phone: str, email: str, business: str) -> dict[str, Any]:
    out: dict[str, Any] = {"message": text}
    if phone:
        out["whatsapp_link"] = f"https://wa.me/{phone.lstrip('+')}?text={quote(text)}"
        out["call_link"] = f"tel:{phone}"
    if email:
        out["email_link"] = f"mailto:{quote(email, safe='@')}?subject={quote('A note from ' + business)}&body={quote(text)}"
    return out


def my_calls(ws: str, user_id: int, business: str) -> list[dict[str, Any]]:
    """The calls given to one person in open campaigns, with drafts they can send themselves."""
    with _db(ws) as conn:
        rows = conn.execute(
            "SELECT c.id cid, c.name cname, c.message, cc.customer_id FROM campaign_customers cc "
            "JOIN campaigns c ON c.id = cc.campaign_id WHERE c.status = 'open' AND cc.assigned_to = ? "
            "AND cc.grp = 'contact' AND cc.outcome IS NULL ORDER BY cc.value_at_risk DESC", (user_id,)).fetchall()
    if not rows:
        return []
    scores = scoring.load(ws).set_index("customer_id")
    customers = store.load(ws, "customers").set_index("customer_id")
    out = []
    for r in rows:
        cust = r["customer_id"]
        s = scores.loc[cust] if cust in scores.index else None
        name = s["name"] if s is not None else ""
        phone = s["phone"] if s is not None else scoring.nigerian_phone(cust)
        email = customers.at[cust, "email"] if cust in customers.index else ""
        default = "Hello {name}, it's {business}. We haven't seen you in a while and wanted to check all is well."
        text = fill(r["message"] or default, name, business)
        out.append({"campaign_id": r["cid"], "campaign": r["cname"], "customer_id": cust, "name": name,
                    "phone": phone, "reasons": [x for x in str(s["reasons"]).split("; ") if x] if s is not None else [],
                    "days_since_last_order": int(s["recency_days"]) if s is not None else None,
                    "average_basket_ngn": round(float(s["avg_basket_ngn"])) if s is not None else None,
                    **_drafts(text, phone, email, business)})
    return out


def record(ws: str, cid: int, customer_id: str, outcome: str, note: str, user_id: Optional[int],
           can_override: bool, actor: str) -> dict[str, Any]:
    if outcome not in OUTCOMES:
        raise ActionError("Outcome must be one of: " + ", ".join(OUTCOMES) + ".")
    note = (note or "").strip()[:500]
    with _db(ws) as conn:
        if _campaign(conn, cid)["status"] != "open":
            raise ActionError("This campaign is closed.", 409)
        row = conn.execute("SELECT grp, assigned_to FROM campaign_customers WHERE campaign_id = ? AND customer_id = ?",
                           (cid, customer_id)).fetchone()
        if row is None:
            raise ActionError("That customer isn't in this campaign.", 404)
        if row["grp"] == "holdout":
            raise ActionError("This customer is in the group kept aside. Contacting them would spoil the "
                              "measurement.", 409)
        if not can_override and row["assigned_to"] != user_id:
            raise ActionError("This call is given to someone else.", 403)
        conn.execute("UPDATE campaign_customers SET outcome = ?, note = ?, outcome_by = ?, outcome_at = ? "
                     "WHERE campaign_id = ? AND customer_id = ?", (outcome, note, user_id, time.time(), cid, customer_id))
        if outcome == "do_not_contact":
            conn.execute("INSERT OR IGNORE INTO do_not_contact (customer_id, added_at, added_by) VALUES (?, ?, ?)",
                         (customer_id, time.time(), actor))
    return {"customer_id": customer_id, "outcome": outcome, "label": OUTCOMES[outcome]}


def close(ws: str, cid: int) -> dict[str, Any]:
    with _db(ws) as conn:
        _campaign(conn, cid)
        conn.execute("UPDATE campaigns SET status = 'closed', closed_at = ? WHERE id = ? AND status = 'open'",
                     (time.time(), cid))
    return get(ws, cid)


def do_not_contact(ws: str) -> list[dict[str, Any]]:
    with _db(ws) as conn:
        return [{"customer_id": r["customer_id"], "added_by": r["added_by"],
                 "added_at": pd.Timestamp(r["added_at"], unit="s", tz="UTC").isoformat(timespec="seconds")}
                for r in conn.execute("SELECT * FROM do_not_contact ORDER BY added_at DESC")]


def allow_contact(ws: str, customer_id: str) -> bool:
    with _db(ws) as conn:
        return conn.execute("DELETE FROM do_not_contact WHERE customer_id = ?", (customer_id,)).rowcount > 0


def results(ws: str, cid: int) -> dict[str, Any]:
    """Did contacting customers keep more of them? Compare everyone picked for contact (reached or
    not) with the group kept aside, over the 90 days after the campaign started."""
    with _db(ws) as conn:
        camp = _campaign(conn, cid)
        rows = conn.execute("SELECT customer_id, grp FROM campaign_customers WHERE campaign_id = ?", (cid,)).fetchall()
    members = pd.DataFrame([dict(r) for r in rows])
    start = pd.Timestamp(camp["start_date"])
    tx = store.load(ws, "transactions")
    last = tx["date"].max() if len(tx) else start - pd.Timedelta(days=1)
    end = min(last + pd.Timedelta(days=1), start + pd.Timedelta(days=MEASURE_DAYS))
    days = max(int((end - start).days), 0)
    base = {"campaign_id": cid, "start_date": start.date().isoformat(), "days_measured": days}
    if (members["grp"] == "holdout").sum() == 0:
        return {**base, "ready": False, "detail": "Nobody was kept aside, so what the calls saved can't be measured."}
    if days < MIN_DAYS_TO_MEASURE:
        return {**base, "ready": False,
                "detail": f"Too early: your sales so far cover {days} days after the start. Upload sales up to at "
                          f"least {MIN_DAYS_TO_MEASURE} days after it."}
    after = tx[(tx["date"] >= start) & (tx["date"] < end)]
    spent = after.groupby("customer_id")["amount_ngn"].sum()
    members["bought"] = members["customer_id"].isin(spent.index).astype(int)
    members["revenue"] = members["customer_id"].map(spent).fillna(0.0)
    g = members.groupby("grp").agg(n=("bought", "size"), bought=("bought", "sum"), revenue=("revenue", "mean"))
    c, h = g.loc["contact"], g.loc["holdout"]
    p1, p2 = c["bought"] / c["n"], h["bought"] / h["n"]
    lift = p1 - p2
    se = math.sqrt(p1 * (1 - p1) / c["n"] + p2 * (1 - p2) / h["n"]) or 1e-9
    lo, hi = lift - 1.96 * se, lift + 1.96 * se
    extra_customers = lift * c["n"]
    extra_revenue = (c["revenue"] - h["revenue"]) * c["n"]
    if lo > 0:
        verdict = (f"Contacting customers worked: {p1:.0%} of those picked bought again against {p2:.0%} of those "
                   f"kept aside, about {extra_customers:.0f} more customers kept.")
    elif hi < 0:
        verdict = (f"Customers who were contacted bought again less often ({p1:.0%} against {p2:.0%}). Look at "
                   "the message and the notes before running another campaign like it.")
    else:
        verdict = (f"Can't tell yet whether contacting helped: {p1:.0%} bought again against {p2:.0%}, and the "
                   "difference could be chance. Bigger campaigns or more time make it clearer.")
    return {**base, "ready": True, "verdict": verdict,
            "contacted_group": {"customers": int(c["n"]), "bought_again": int(c["bought"]), "rate": round(p1, 3),
                                "revenue_per_customer_ngn": round(float(c["revenue"]))},
            "kept_aside_group": {"customers": int(h["n"]), "bought_again": int(h["bought"]), "rate": round(p2, 3),
                                 "revenue_per_customer_ngn": round(float(h["revenue"]))},
            "difference": {"rate": round(lift, 3), "rate_95ci": [round(lo, 3), round(hi, 3)],
                           "extra_customers_kept": round(extra_customers, 1),
                           "extra_revenue_ngn": round(float(extra_revenue))},
            "note": "Everyone picked for contact counts, reached or not, so the result is what running the "
                    "campaign was worth, not only the calls that got through."}


def export(ws: str) -> dict[str, Any]:
    if not (store.folder(ws) / "actions.db").exists():
        return {"campaigns": [], "do_not_contact": []}
    return {"campaigns": [get(ws, c["id"]) for c in list_campaigns(ws)], "do_not_contact": do_not_contact(ws)}


