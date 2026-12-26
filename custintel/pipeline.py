"""Run the whole benchmark on the made-up business and write reports/.

    python -m custintel.pipeline

Train on three monthly cut-offs (July to September 2025), judge on 5 January 2026, a date the model
never saw, with the next 90 days (churn) and 180 days (revenue) as the answer.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from custintel import data, features, model, value

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
TRAIN_CUTOFFS = ("2025-07-07", "2025-08-04", "2025-09-01")
TEST_CUTOFF = "2026-01-05"
SCALE_CUTOFF = "2025-07-07"  # its 180-day window ends before the test date


def _frames(b: data.Business) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    build = lambda c: features.build(b.customers, b.transactions, b.interactions, pd.Timestamp(c))  # noqa: E731
    train = pd.concat([build(c) for c in TRAIN_CUTOFFS], ignore_index=True)
    return train, build(SCALE_CUTOFF), build(TEST_CUTOFF)


def run_all(seed: int = 7, out: Path | None = REPORTS) -> dict[str, Any]:
    b = data.generate(seed=seed)
    train, scale_frame, test = _frames(b)
    y_tr, y_te = train["stopped"].to_numpy(), test["stopped"].to_numpy()

    base = model.baseline().fit(train[features.NUMERIC + features.CATEGORICAL], y_tr)
    p_base = base.predict_proba(test[features.NUMERIC + features.CATEGORICAL])[:, 1]
    champ = model.ChurnModel.fit(train)
    p_te = champ.predict(test)

    scale = value.fit_scale(scale_frame, champ.predict(scale_frame))
    test = test.assign(p_stop=p_te)
    test["predicted_revenue_180d"] = value.raw_future_revenue(test, p_te) * scale
    test["value_at_risk_ngn"] = value.value_at_risk(test, p_te, scale)
    test["segment"] = value.rfm_segments(test)

    pred_total = float(test["predicted_revenue_180d"].sum())
    actual_total = float(test["revenue_next_180d"].sum())
    # Revenue by tenth of predicted value: do the customers we rank highest really spend most?
    deciles = pd.qcut(test["predicted_revenue_180d"].rank(method="first"), 10, labels=False)
    by_decile = test.groupby(deciles)[["predicted_revenue_180d", "revenue_next_180d"]].sum()

    calls = test.sort_values("value_at_risk_ngn", ascending=False).head(50).copy()
    calls["reasons"] = ["; ".join(r) for r in champ.reasons(calls)]
    call_cols = ["customer_id", "segment", "p_stop", "value_at_risk_ngn", "recency_days", "orders_90d",
                 "avg_basket_ngn", "reasons"]
    calls = calls[call_cols].round({"p_stop": 3, "value_at_risk_ngn": 0, "avg_basket_ngn": 0})

    metrics: dict[str, Any] = {
        "data": {
            "customers": int(len(b.customers)), "transactions": int(len(b.transactions)),
            "interactions": int(len(b.interactions)), "train_cutoffs": list(TRAIN_CUTOFFS),
            "test_cutoff": TEST_CUTOFF, "train_rows": int(len(train)), "test_customers": int(len(test)),
            "test_stop_rate": round(float(y_te.mean()), 4), "horizon_days": features.HORIZON,
        },
        "churn": {"baseline": model.evaluate(y_te, p_base), "champion": model.evaluate(y_te, p_te)},
        "revenue_180d": {
            "predicted_total_ngn": round(pred_total),
            "actual_total_ngn": round(actual_total),
            "error_pct": round((pred_total - actual_total) / max(actual_total, 1.0) * 100, 2),
            "top_decile_share_of_actual": round(float(by_decile["revenue_next_180d"].iloc[-1] / max(actual_total, 1)), 4),
        },
        "call_list": {
            "top_50_value_at_risk_ngn": round(float(calls["value_at_risk_ngn"].sum())),
            "top_50_actually_stopped": int(test.set_index("customer_id").loc[calls["customer_id"], "stopped"].sum()),
        },
        "segments": {k: int(v) for k, v in test["segment"].value_counts().sort_index().items()},
    }
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
        calls.to_csv(out / "call_list.csv", index=False)
    return metrics


if __name__ == "__main__":
    m = run_all()
    c = m["churn"]["champion"]
    print(f"Test {m['data']['test_cutoff']}: {m['data']['test_customers']} customers, "
          f"{m['data']['test_stop_rate']:.1%} stopped buying in the next 90 days")
    print(f"Champion PR-AUC {c['pr_auc']} (baseline {m['churn']['baseline']['pr_auc']}), ROC-AUC {c['roc_auc']}, "
          f"recall at 20% {c['recall_at_20pct']} of max {c['best_possible_recall_at_20pct']}")
    print(f"180-day revenue error {m['revenue_180d']['error_pct']}%")
