"""Speed check: time the busiest requests for a business with the made-up shop's 3,000 customers.

    python -m custintel.speed            # print the table and write reports/speed.json
    python -m custintel.speed --check    # also fail if anything is slower than its budget

Runs in-process against throwaway databases, so it measures the app, not the network. Budgets are
the 95th percentile in milliseconds, set for a small shared server.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import tempfile
import time
from pathlib import Path

RUNS = 30
BUDGET_MS = {
    "upload 44,000 sales": 15_000,
    "train on 78 weeks of sales": 60_000,
    "customers page (50)": 300,
    "customers search": 300,
    "segments": 300,
    "call list (200)": 400,
    "call list as CSV (500)": 600,
    "one customer": 400,
    "my calls (50)": 600,
    "record a call": 200,
}


def _p95(values: list[float]) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(round(0.95 * (len(values) - 1))))]


def run(check: bool = False) -> dict:
    tmp = Path(tempfile.mkdtemp())
    os.environ.update({"CONTROL_DB_PATH": str(tmp / "control.db"), "CUSTINTEL_DATA_DIR": str(tmp / "ws"),
                       "RATE_LIMIT_PER_MINUTE": "100000", "AUTH_RATE_LIMIT_PER_MINUTE": "1000"})
    from fastapi.testclient import TestClient

    from custintel import api, auth, data

    auth.reset_control_planes()
    c = TestClient(api.app)
    j = c.post("/v1/auth/signup", json={"email": "speed@example.com", "password": "correct horse battery",
                                        "business_name": "Speed Shop"}).json()
    h = {"Authorization": f"Bearer {j['token']}", "X-Workspace-Id": j["workspaces"][0]["id"]}
    me = c.get("/v1/me", headers=h).json()["user"]["id"]
    results: dict[str, dict] = {}

    def once(name: str, fn) -> None:
        t = time.perf_counter()
        r = fn()
        assert r.status_code < 400, (name, r.status_code, r.text[:200])
        results[name] = {"p50_ms": round((time.perf_counter() - t) * 1000), "p95_ms": round((time.perf_counter() - t) * 1000)}

    def many(name: str, fn, runs: int = RUNS) -> None:
        times = []
        for i in range(runs):
            t = time.perf_counter()
            r = fn(i)
            assert r.status_code < 400, (name, r.status_code, r.text[:200])
            times.append((time.perf_counter() - t) * 1000)
        results[name] = {"p50_ms": round(statistics.median(times)), "p95_ms": round(_p95(times))}

    import pandas as pd

    b = data.generate(seed=7)
    # Move the made-up calendar so the last sale is this week, as a live business's would be.
    weeks = (pd.Timestamp.now().normalize() - pd.Timedelta(days=1) - b.transactions["date"].max()).days // 7
    for frame in (b.transactions, b.interactions):
        frame["date"] = frame["date"] + pd.Timedelta(weeks=max(weeks, 0))
    body = b.transactions.to_csv(index=False, date_format="%Y-%m-%d").encode()
    once("upload 44,000 sales", lambda: c.put("/v1/data/transactions", content=body, headers=h))
    c.put("/v1/data/interactions", content=b.interactions.to_csv(index=False, date_format="%Y-%m-%d").encode(), headers=h)
    once("train on 78 weeks of sales", lambda: c.post("/v1/model/train", headers=h))
    ids = [x["customer_id"] for x in c.get("/v1/scores?limit=500", headers=h).json()["customers"]]
    many("customers page (50)", lambda i: c.get(f"/v1/scores?limit=50&offset={(i % 10) * 50}", headers=h))
    many("customers search", lambda i: c.get(f"/v1/scores?q={ids[i][-3:]}", headers=h))
    many("segments", lambda i: c.get("/v1/segments", headers=h))
    many("call list (200)", lambda i: c.get("/v1/call-list?size=200", headers=h))
    many("call list as CSV (500)", lambda i: c.get("/v1/call-list?size=500&format=csv", headers=h), 15)
    many("one customer", lambda i: c.get(f"/v1/scores/{ids[i]}", headers=h))
    camp = c.post("/v1/campaigns", headers=h, json={"name": "Speed", "size": 80, "holdout_share": 0.2})
    assert camp.status_code == 201, camp.text
    cid = camp.json()["id"]
    c.post(f"/v1/campaigns/{cid}/assign", headers=h, json={"user_ids": [me]})
    many("my calls (50)", lambda i: c.get("/v1/my-calls", headers=h))
    calls = [x["customer_id"] for x in c.get("/v1/my-calls", headers=h).json()["calls"]]
    many("record a call", lambda i: c.post(f"/v1/campaigns/{cid}/outcomes", headers=h,
                                           json={"customer_id": calls[i], "outcome": "no_answer"}))

    rows = []
    failed = []
    for name, budget in BUDGET_MS.items():
        r = results[name]
        ok = r["p95_ms"] <= budget
        rows.append((name, r["p50_ms"], r["p95_ms"], budget, ok))
        if not ok:
            failed.append(name)
    width = max(len(n) for n in BUDGET_MS)
    print(f"{'request'.ljust(width)}  {'p50 ms':>8}  {'p95 ms':>8}  {'budget':>8}")
    for name, p50, p95, budget, ok in rows:
        print(f"{name.ljust(width)}  {p50:>8}  {p95:>8}  {budget:>8}  {'ok' if ok else 'TOO SLOW'}")
    out = Path("reports")
    out.mkdir(exist_ok=True)
    (out / "speed.json").write_text(json.dumps({"results": results, "budget_ms": BUDGET_MS}, indent=2) + "\n")
    if check and failed:
        raise SystemExit("Slower than budget: " + ", ".join(failed))
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    run(ap.parse_args().check)
