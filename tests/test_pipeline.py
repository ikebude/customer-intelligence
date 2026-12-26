"""Stage 1: the made-up business, features that never look ahead, the time-split model and the call list."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from custintel import data, features, model, pipeline, value


@pytest.fixture(scope="module")
def biz():
    return data.generate(n_customers=1500, seed=11)


def test_data_is_reproducible_and_naira_sized(biz):
    again = data.generate(n_customers=1500, seed=11)
    pd.testing.assert_frame_equal(biz.transactions, again.transactions)
    assert set(biz.transactions.columns) == {"customer_id", "date", "amount_ngn", "payment_method"}
    assert 3_000 < biz.transactions["amount_ngn"].median() < 40_000
    assert biz.transactions["date"].max() < pd.Timestamp(data.START) + pd.Timedelta(weeks=data.WEEKS)
    assert set(biz.interactions["kind"]) <= {"complaint", "late_delivery", "refund"}


def test_features_never_use_the_future(biz):
    cutoff = pd.Timestamp("2025-11-03")
    full = features.build(biz.customers, biz.transactions, biz.interactions, cutoff, with_label=False)
    # Throw away everything after the cut-off: the features must not change.
    t = biz.transactions[biz.transactions["date"] < cutoff]
    i = biz.interactions[biz.interactions["date"] < cutoff]
    past_only = features.build(biz.customers, t, i, cutoff, with_label=False)
    pd.testing.assert_frame_equal(full, past_only)
    assert (full["recency_days"] >= 0).all() and (full["recency_days"] <= features.LOOKBACK).all()


def test_label_means_no_purchase_in_the_next_90_days(biz):
    cutoff = pd.Timestamp("2025-11-03")
    f = features.build(biz.customers, biz.transactions, biz.interactions, cutoff).set_index("customer_id")
    nxt = biz.transactions[(biz.transactions["date"] >= cutoff)
                           & (biz.transactions["date"] < cutoff + pd.Timedelta(days=90))]
    came_back = set(nxt["customer_id"])
    for cid in f.index[:200]:
        assert f.loc[cid, "stopped"] == int(cid not in came_back)


def test_budget_maths():
    y = np.array([1, 0, 1, 0, 0, 0, 0, 0, 0, 1])
    s = np.array([.9, .8, .7, .1, .1, .1, .1, .1, .1, .05])
    recall, precision = model.at_budget(y, s, 0.2)  # top 2 of 10
    assert (recall, precision) == (pytest.approx(1 / 3), 0.5)


def test_benchmark_beats_chance_on_a_later_date():
    m = pipeline.run_all(out=None)
    champ = m["churn"]["champion"]
    rate = m["data"]["test_stop_rate"]
    assert m["data"]["test_cutoff"] > max(m["data"]["train_cutoffs"])
    assert champ["pr_auc"] > rate + 0.3, "far better than ranking at random"
    assert champ["roc_auc"] > 0.8
    assert champ["brier"] < m["churn"]["baseline"]["brier"], "calibration is the champion's job"
    assert m["call_list"]["top_50_actually_stopped"] >= 35
    assert abs(m["revenue_180d"]["error_pct"]) < 35


def test_reasons_are_plain_words_and_point_the_right_way(biz):
    train = features.build(biz.customers, biz.transactions, biz.interactions, pd.Timestamp("2025-08-04"))
    cm = model.ChurnModel.fit(train)
    test = features.build(biz.customers, biz.transactions, biz.interactions, pd.Timestamp("2025-12-01"))
    p = cm.predict(test)
    riskiest = test.iloc[np.argsort(-p)[:20]]
    reasons = cm.reasons(riskiest)
    assert all(len(r) >= 1 for r in reasons)
    assert all(text in features.REASONS.values() for r in reasons for text in r)
    # Long-silent customers should be told so.
    assert sum("hasn't bought for a while" in r or "is overdue compared with their usual rhythm" in r
               for r in reasons) >= 10


def test_value_at_risk_and_segments(biz):
    f = features.build(biz.customers, biz.transactions, biz.interactions, pd.Timestamp("2025-12-01"))
    p = np.full(len(f), 0.5)
    v = value.value_at_risk(f, p, 1.0)
    assert (v >= 0).all()
    seg = value.rfm_segments(f)
    assert set(seg) <= {"Champions", "Loyal", "At risk, high value", "New or promising", "Needs attention",
                        "Drifting away"}
