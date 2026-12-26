"""Score a business's customers as of today with its own model, and answer questions about them.

Scores are worked out once (after training, or on refresh after new sales) and saved as
scores.csv beside the model, so reading them is quick. Each read says whether the scores are
out of date: data uploaded since, or the newest sale is old.
"""

from __future__ import annotations

import io
import json
import re
from typing import Any

import joblib
import numpy as np
import pandas as pd

from custintel import features, model, signing, store, value

SCORE_COLS = ["customer_id", "name", "phone", "segment", "p_stop", "value_at_risk_ngn", "predicted_revenue_180d",
              "recency_days", "orders_90d", "orders", "spend", "avg_basket_ngn", "complaints_90d", "reasons"]
SEGMENTS = ["Champions", "Loyal", "At risk, high value", "New or promising", "Needs attention", "Drifting away"]
_PHONE = re.compile(r"^(?:\+?234|0)([789][01]\d{8})$")


class NoScores(LookupError):
    pass


def nigerian_phone(raw: Any) -> str:
    """'08031234567', '+2348031234567' or '2348031234567' -> '+2348031234567'; anything else -> ''."""
    s = re.sub(r"[\s\-()]", "", str(raw or ""))
    m = _PHONE.match(s)
    return f"+234{m.group(1)}" if m else ""


def score_now(ws: str, final: model.ChurnModel, scale: float) -> pd.DataFrame:
    customers = store.load(ws, "customers")
    tx = store.load(ws, "transactions")
    inter = store.load(ws, "interactions")
    if len(tx) == 0:
        raise NoScores("Upload your sales first.")
    now = (tx["date"].max() + pd.Timedelta(days=1)).normalize()
    cur = features.build(customers, tx, inter, now, with_label=False)
    if len(cur) == 0:
        raise NoScores("No customer bought in the six months before your last sale.")
    p = final.predict(cur)
    cur = cur.assign(p_stop=p)
    cur["predicted_revenue_180d"] = value.raw_future_revenue(cur, p) * scale
    cur["value_at_risk_ngn"] = value.value_at_risk(cur, p, scale)
    cur["segment"] = value.rfm_segments(cur) if len(cur) >= 4 else "Not enough customers"
    cur["reasons"] = ["; ".join(r) for r in final.reasons(cur)]
    names = customers.set_index("customer_id")["name"] if len(customers) else pd.Series(dtype=str)
    cur["name"] = cur["customer_id"].map(names).fillna("")
    phones = customers.set_index("customer_id")["phone"] if len(customers) else pd.Series(dtype=str)
    listed = cur["customer_id"].map(phones).fillna("")
    cur["phone"] = [nigerian_phone(p) or nigerian_phone(c) for p, c in zip(listed, cur["customer_id"])]
    cur["cutoff"] = now
    return cur[SCORE_COLS + ["cutoff"]].sort_values("value_at_risk_ngn", ascending=False, kind="stable")


def save_scores(ws: str, scores: pd.DataFrame, trained_at: str, version: int) -> dict[str, Any]:
    meta = {"scored_as_of": scores["cutoff"].iloc[0].date().isoformat(), "customers_scored": int(len(scores)),
            "model_trained_at": trained_at, "data_version": version,
            "scored_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds")}
    body = scores.drop(columns="cutoff").round(4).to_csv(index=False).encode()
    folder = store.folder(ws)
    store.write_bytes(folder / "scores.csv", body)
    store.write_bytes(folder / "scores.json", (json.dumps(meta, indent=2) + "\n").encode())
    return meta


def refresh(ws: str) -> dict[str, Any]:
    """Score again with the saved model, for new sales since it was trained (no retraining)."""
    path = store.folder(ws) / "model.joblib"
    if not path.exists():
        raise NoScores("No model yet. Upload your sales and train one.")
    from custintel import billing
    from custintel.auth import get_control_plane

    billing.check_customers(get_control_plane(), ws, billing.active_customers(ws))
    version = store.data_version(ws)
    try:
        raw = signing.verified_bytes(path)  # refuse a model file that was changed on disk
    except signing.BadSignature as exc:
        raise NoScores(str(exc)) from exc
    saved = joblib.load(io.BytesIO(raw))
    scores = score_now(ws, saved["model"], saved["scale"])
    return save_scores(ws, scores, saved.get("trained_at", ""), version)


def status(ws: str) -> dict[str, Any]:
    path = store.folder(ws) / "scores.json"
    if not path.exists():
        raise NoScores("No scores yet. Upload your sales and train a model.")
    meta = json.loads(path.read_text())
    stale = []
    if meta.get("data_version") != store.data_version(ws):
        stale.append("Data was uploaded or removed after these scores were made. Refresh the scores.")
    age = (pd.Timestamp.now().normalize() - pd.Timestamp(meta["scored_as_of"])).days
    if age > 14:
        stale.append(f"The newest sale is {age} days old. Upload recent sales so the scores are about today.")
    return {**meta, "stale": bool(stale), "stale_reasons": stale}


def load(ws: str) -> pd.DataFrame:
    path = store.folder(ws) / "scores.csv"
    if not path.exists():
        raise NoScores("No scores yet. Upload your sales and train a model.")
    return store.cached_csv(path, lambda p: pd.read_csv(p, dtype={"customer_id": str, "phone": str, "name": str},
                                                         keep_default_na=False))


def _row(r: pd.Series) -> dict[str, Any]:
    return {
        "customer_id": r["customer_id"], "name": r["name"], "phone": r["phone"], "segment": r["segment"],
        "chance_of_stopping": round(float(r["p_stop"]), 3),
        "value_at_risk_ngn": round(float(r["value_at_risk_ngn"])),
        "expected_revenue_180d_ngn": round(float(r["predicted_revenue_180d"])),
        "days_since_last_order": int(r["recency_days"]), "orders_last_90d": int(r["orders_90d"]),
        "orders": int(r["orders"]), "spend_ngn": round(float(r["spend"])),
        "average_basket_ngn": round(float(r["avg_basket_ngn"])), "complaints_last_90d": int(r["complaints_90d"]),
        "reasons": [x for x in str(r["reasons"]).split("; ") if x],
    }


SORTS = {"value_at_risk": ("value_at_risk_ngn", False), "risk": ("p_stop", False),
         "revenue": ("predicted_revenue_180d", False), "recency": ("recency_days", False),
         "spend": ("spend", False)}


def query(ws: str, segment: str | None = None, min_risk: float = 0.0, q: str | None = None,
          sort: str = "value_at_risk", limit: int = 50, offset: int = 0) -> dict[str, Any]:
    frame = load(ws)
    if segment:
        frame = frame[frame["segment"] == segment]
    if min_risk:
        frame = frame[frame["p_stop"] >= min_risk]
    if q:
        needle = q.strip().lower()
        frame = frame[frame["customer_id"].str.lower().str.contains(needle, regex=False)
                      | frame["name"].str.lower().str.contains(needle, regex=False)
                      | frame["phone"].str.contains(needle.lstrip("0"), regex=False) & (needle.lstrip("0") != "")]
    col, asc = SORTS[sort]
    frame = frame.sort_values([col, "customer_id"], ascending=[asc, True], kind="stable")
    page = frame.iloc[offset:offset + limit]
    return {"total": int(len(frame)), "offset": offset, "limit": limit,
            "customers": [_row(r) for _, r in page.iterrows()]}


def customer(ws: str, customer_id: str) -> dict[str, Any]:
    frame = load(ws)
    hit = frame[frame["customer_id"] == customer_id]
    tx = store.load(ws, "transactions")
    mine = tx[tx["customer_id"] == customer_id]
    if hit.empty and mine.empty:
        raise NoScores("No customer with that id.")
    inter = store.load(ws, "interactions")
    trouble = inter[inter["customer_id"] == customer_id].sort_values("date", ascending=False)
    out: dict[str, Any] = {"customer_id": customer_id}
    if hit.empty:
        out["scored"] = False
        out["why_not_scored"] = "They haven't bought in the six months before your last sale, so they're counted as gone."
    else:
        out.update(scored=True, **_row(hit.iloc[0]))
        rank = int(np.flatnonzero(frame["customer_id"].to_numpy() == customer_id)[0]) + 1
        out["call_list_rank"] = rank
    out["recent_orders"] = [{"date": d.date().isoformat(), "amount_ngn": round(float(a)), "payment": m}
                            for d, a, m in mine.sort_values("date", ascending=False)
                            .head(10)[["date", "amount_ngn", "payment_method"]].itertuples(index=False)]
    out["recent_problems"] = [{"date": d.date().isoformat(), "kind": k}
                              for d, k in trouble.head(10)[["date", "kind"]].itertuples(index=False)]
    return out


def segments(ws: str) -> dict[str, Any]:
    frame = load(ws)
    total_var = float(frame["value_at_risk_ngn"].sum()) or 1.0
    out = []
    for name in SEGMENTS + sorted(set(frame["segment"]) - set(SEGMENTS)):
        part = frame[frame["segment"] == name]
        if part.empty:
            continue
        out.append({"segment": name, "customers": int(len(part)),
                    "average_chance_of_stopping": round(float(part["p_stop"].mean()), 3),
                    "value_at_risk_ngn": round(float(part["value_at_risk_ngn"].sum())),
                    "share_of_value_at_risk": round(float(part["value_at_risk_ngn"].sum()) / total_var, 3),
                    "expected_revenue_180d_ngn": round(float(part["predicted_revenue_180d"].sum()))})
    return {"customers": int(len(frame)), "value_at_risk_ngn": round(float(frame["value_at_risk_ngn"].sum())),
            "expected_leavers": round(float(frame["p_stop"].sum())), "segments": out}


def call_list(ws: str, size: int = 50, segment: str | None = None) -> dict[str, Any]:
    frame = load(ws)
    if segment:
        frame = frame[frame["segment"] == segment]
    total_var = float(frame["value_at_risk_ngn"].sum()) or 1.0
    top = frame.head(size)
    rows = [{"rank": i + 1, **_row(r)} for i, (_, r) in enumerate(top.iterrows())]
    return {"size": int(len(top)), "expected_leavers_on_list": round(float(top["p_stop"].sum()), 1),
            "value_at_risk_on_list_ngn": round(float(top["value_at_risk_ngn"].sum())),
            "share_of_all_value_at_risk": round(float(top["value_at_risk_ngn"].sum()) / total_var, 3),
            "customers": rows}


def _cell(v: Any) -> Any:
    """Stop a spreadsheet from running a cell as a formula (a name like '=HYPERLINK(...)')."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def call_list_csv(ws: str, size: int = 50, segment: str | None = None) -> bytes:
    rows = call_list(ws, size, segment)["customers"]
    cols = ["rank", "customer_id", "name", "phone", "segment", "chance_of_stopping", "value_at_risk_ngn",
            "days_since_last_order", "average_basket_ngn", "reasons"]
    out = io.StringIO()
    frame = pd.DataFrame([{c: _cell("; ".join(r[c]) if c == "reasons" else r[c]) for c in cols} for r in rows],
                         columns=cols)
    frame.to_csv(out, index=False)
    return out.getvalue().encode("utf-8-sig")  # the mark makes Excel read ₦ and accents correctly
