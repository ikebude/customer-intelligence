"""The weekly email: who to call this week, for everyone who has it turned on.

    python -m custintel.weekly          # queue this week's emails and send what's waiting

Each person gets one email per business they're in: the top of the call list, how many customers
are expected to leave, open campaigns and whether the scores are out of date. Names and ids only,
no phone numbers or emails of customers, since emails pass through other people's servers.
Suspended businesses and businesses without scores are skipped. People who turned the email off
on their Account page get nothing.
"""

from __future__ import annotations

import sys
from typing import Any

from custintel import actions, mail, scoring
from custintel.accounts import ControlPlane

TOP = 10


def _naira(x: float) -> str:
    return f"₦{x:,.0f}"


def body_for(control: ControlPlane, ws: dict[str, Any]) -> str | None:
    try:
        st = scoring.status(ws["id"])
        seg = scoring.segments(ws["id"])
        calls = scoring.call_list(ws["id"], TOP)
    except scoring.NoScores:
        return None
    lines = [f"This week at {ws['name']}", "",
             f"{seg['customers']:,} customers scored (as of {st['scored_as_of']}). About {seg['expected_leavers']:,} "
             f"are expected to stop buying in the next 90 days, with {_naira(seg['value_at_risk_ngn'])} a year at risk.", ""]
    if st["stale"]:
        lines += ["The scores are out of date:"] + [f"- {r}" for r in st["stale_reasons"]] + [""]
    lines.append(f"Top {len(calls['customers'])} to call first:")
    for c in calls["customers"]:
        who = c["name"] or c["customer_id"]
        why = f" ({c['reasons'][0]})" if c["reasons"] else ""
        lines.append(f"{c['rank']}. {who}: {round(c['chance_of_stopping'] * 100)}% chance of stopping, "
                     f"{_naira(c['value_at_risk_ngn'])} at risk{why}")
    open_campaigns = [c for c in actions.list_campaigns(ws["id"]) if c["status"] == "open"]
    if open_campaigns:
        lines += ["", "Open campaigns:"]
        lines += [f"- {c['name']}: {c['done']} of {c['to_contact']} calls done" for c in open_campaigns]
    lines += ["", f"Open the call list: {mail.public_url()}/#/call-list",
              "", "You get this because the weekly email is on in your Account page. Turn it off there."]
    return "\n".join(lines)


def queue_all(control: ControlPlane) -> int:
    queued = 0
    for ws in control.admin_list_workspaces():
        if ws["suspended"]:
            continue
        body = body_for(control, ws)
        if body is None:
            continue
        for member in control.members(ws["id"]):
            if control.wants_digest(member["id"]):
                mail.enqueue(control, member["email"], f"Who to call this week at {ws['name']}", body, send_now=False)
                queued += 1
    return queued


def main() -> int:
    from custintel.auth import get_control_plane

    control = get_control_plane()
    n = queue_all(control)
    sent = mail.send_pending(control)
    print(f"Queued {n} weekly emails; sent {sent} waiting emails.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
