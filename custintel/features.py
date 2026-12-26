"""Describe each customer as of a cut-off date, using only what was known before it.

The label for training is whether the customer bought again in the HORIZON days after the cut-off.
Features never look past the cut-off, so a model trained on one date can be judged on a later one.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

HORIZON = 90  # days: "stopped buying" means no purchase in the next 90 days
LOOKBACK = 180  # only customers who bought in the 180 days before the cut-off are scored

NUMERIC = [
    "recency_days", "tenure_days", "orders_90d", "orders_prior_90d", "order_trend",
    "spend_90d", "avg_basket_ngn", "usual_gap_days", "recency_vs_usual_gap",
    "complaints_90d", "late_deliveries_90d", "refunds_180d", "loyalty_member", "share_cash",
]
CATEGORICAL = ["acquisition_channel", "city"]

# Plain words for each feature, used for the reasons shown beside a score.
REASONS = {
    "recency_days": "hasn't bought for a while",
    "recency_vs_usual_gap": "is overdue compared with their usual rhythm",
    "orders_90d": "is buying less often lately",
    "order_trend": "is buying less than in the months before",
    "spend_90d": "is spending less lately",
    "complaints_90d": "complained recently",
    "late_deliveries_90d": "had a late delivery recently",
    "refunds_180d": "asked for a refund",
    "loyalty_member": "isn't in the loyalty programme",
    "tenure_days": "is a fairly new customer",
    "usual_gap_days": "buys only now and then",
    "avg_basket_ngn": "usually buys small baskets",
    "share_cash": "mostly pays in cash",
    "orders_prior_90d": "was already buying less before",
    "acquisition_channel": "came through a channel that tends to leave",
    "city": "is in a city where more customers leave",
}


def build(customers: pd.DataFrame, transactions: pd.DataFrame, interactions: pd.DataFrame,
          cutoff: pd.Timestamp, with_label: bool = True) -> pd.DataFrame:
    """One row per customer who bought in the LOOKBACK days before ``cutoff``."""
    cutoff = pd.Timestamp(cutoff)
    past = transactions[transactions["date"] < cutoff]
    recent = past[past["date"] >= cutoff - pd.Timedelta(days=LOOKBACK)]
    active_ids = recent["customer_id"].unique()
    past = past[past["customer_id"].isin(active_ids)]

    g = past.groupby("customer_id")
    out = pd.DataFrame({
        "last": g["date"].max(),
        "first": g["date"].min(),
        "orders": g["date"].count(),
        "spend": g["amount_ngn"].sum(),
    })
    out["recency_days"] = (cutoff - out["last"]).dt.days
    out["tenure_days"] = (cutoff - out["first"]).dt.days + 1

    def window_counts(frame: pd.DataFrame, start_days: int, end_days: int, col: str, how: str) -> pd.Series:
        lo, hi = cutoff - pd.Timedelta(days=start_days), cutoff - pd.Timedelta(days=end_days)
        part = frame[(frame["date"] >= lo) & (frame["date"] < hi)].groupby("customer_id")[col]
        return part.count() if how == "count" else part.sum()

    out["orders_90d"] = window_counts(past, 90, 0, "date", "count")
    out["orders_prior_90d"] = window_counts(past, 180, 90, "date", "count")
    out["spend_90d"] = window_counts(past, 90, 0, "amount_ngn", "sum")
    out = out.fillna({"orders_90d": 0, "orders_prior_90d": 0, "spend_90d": 0.0})
    out["order_trend"] = (out["orders_90d"] + 1) / (out["orders_prior_90d"] + 1)
    out["avg_basket_ngn"] = out["spend"] / out["orders"]
    out["usual_gap_days"] = np.where(out["orders"] > 1,
                                     (out["last"] - out["first"]).dt.days / (out["orders"] - 1).clip(lower=1),
                                     out["tenure_days"])
    out["recency_vs_usual_gap"] = out["recency_days"] / out["usual_gap_days"].clip(lower=3)
    cash = past[past["payment_method"] == "Cash"].groupby("customer_id")["date"].count()
    out["share_cash"] = (cash.reindex(out.index).fillna(0) / out["orders"]).astype(float)

    inter = interactions[interactions["date"] < cutoff]
    for kind, days, name in (("complaint", 90, "complaints_90d"), ("late_delivery", 90, "late_deliveries_90d"),
                             ("refund", 180, "refunds_180d")):
        part = inter[(inter["kind"] == kind) & (inter["date"] >= cutoff - pd.Timedelta(days=days))]
        out[name] = part.groupby("customer_id")["date"].count().reindex(out.index).fillna(0).astype(int)

    prof = customers.set_index("customer_id")
    out = out.join(prof[["acquisition_channel", "city", "loyalty_member"]], how="left")
    out["loyalty_member"] = out["loyalty_member"].fillna(0).astype(int)
    out["acquisition_channel"] = out["acquisition_channel"].fillna("Unknown")
    out["city"] = out["city"].fillna("Unknown")

    if with_label:
        future = transactions[(transactions["date"] >= cutoff)
                              & (transactions["date"] < cutoff + pd.Timedelta(days=HORIZON))]
        came_back = set(future["customer_id"].unique())
        out["stopped"] = (~out.index.isin(came_back)).astype(int)
        future_180 = transactions[(transactions["date"] >= cutoff)
                                  & (transactions["date"] < cutoff + pd.Timedelta(days=180))]
        out["revenue_next_180d"] = future_180.groupby("customer_id")["amount_ngn"].sum().reindex(out.index).fillna(0.0)
    out["cutoff"] = cutoff
    return out.drop(columns=["last", "first"]).reset_index()
