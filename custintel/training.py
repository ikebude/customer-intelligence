"""Train and judge a model on one business's own history, then score its customers today.

The business's history decides the dates:
- the test date is 90 days before its last sale, so the following 90 days are the answer;
- the model learns from up to three earlier monthly dates whose 90 days end before the test date;
- if there are 15 months or more, predicted six-month revenue is checked too.

The scorecard says how the model did on the test date, next to the simpler baseline and next to
picking customers at random, and lists its limits in plain words. Then a final model learns from
every date and scores each active customer as of the day after the last sale.
"""

from __future__ import annotations

import json
import time
from io import BytesIO
from typing import Any

import joblib
import pandas as pd

from custintel import features, model, scoring, signing, store, value

MIN_TEST_CUSTOMERS = 100
MIN_CLASS = 20
MIN_HISTORY_DAYS = 270


class NotEnoughData(ValueError):
    pass


def _cutoffs(first: pd.Timestamp, last: pd.Timestamp) -> tuple[list[pd.Timestamp], pd.Timestamp]:
    span = (last - first).days
    if span < MIN_HISTORY_DAYS:
        raise NotEnoughData(
            f"Your sales cover {span} days. The model needs at least {MIN_HISTORY_DAYS} days (about 9 months): "
            "about 3 to learn from, 3 to see who came back, and 3 to check itself on."
        )
    test = (last - pd.Timedelta(days=features.HORIZON - 1)).normalize()
    train = []
    for k in range(3):
        c = test - pd.Timedelta(days=features.HORIZON + 30 * k)
        if (c - first).days >= 90:
            train.append(c)
    if not train:
        raise NotEnoughData("There isn't enough history before the test date to learn from.")
    return sorted(train), test


def train(ws: str, seed: int = 42) -> dict[str, Any]:
    customers = store.load(ws, "customers")
    tx = store.load(ws, "transactions")
    inter = store.load(ws, "interactions")
    if len(tx) == 0:
        raise NotEnoughData("Upload your sales first.")
    started = time.perf_counter()
    version = store.data_version(ws)
    from custintel import billing
    from custintel.auth import get_control_plane

    billing.check_customers(get_control_plane(), ws, billing.active_customers(ws))
    first, last = tx["date"].min(), tx["date"].max()
    train_cuts, test_cut = _cutoffs(first, last)
    build = lambda c, lab=True: features.build(customers, tx, inter, c, with_label=lab)  # noqa: E731
    tr = pd.concat([build(c) for c in train_cuts], ignore_index=True)
    te = build(test_cut)
    y_tr, y_te = tr["stopped"].to_numpy(), te["stopped"].to_numpy()
    problems = []
    if len(te) < MIN_TEST_CUSTOMERS:
        problems.append(f"only {len(te)} customers bought in the six months before the test date "
                        f"(it needs {MIN_TEST_CUSTOMERS})")
    for name, y in (("learning", y_tr), ("test", y_te)):
        if y.sum() < MIN_CLASS or (len(y) - y.sum()) < MIN_CLASS:
            problems.append(f"the {name} dates need at least {MIN_CLASS} customers who left and {MIN_CLASS} who stayed")
    if problems:
        raise NotEnoughData("Not enough customers to judge a model fairly: " + "; ".join(problems) + ".")

    boosted = model.ChurnModel.fit(tr, seed, "boosted")
    simple = model.ChurnModel.fit(tr, seed, "simple")
    p_boost, p_simple = boosted.predict(te), simple.predict(te)
    m_boost, m_simple = model.evaluate(y_te, p_boost), model.evaluate(y_te, p_simple)
    # The chances are multiplied by money, so they have to be accurate (low Brier score), not only
    # in the right order. The simpler model is used only when it ranks better and is as accurate.
    simple_ranks_better = m_simple["pr_auc"] > m_boost["pr_auc"] + 0.005
    simple_as_accurate = m_simple["brier"] <= m_boost["brier"] + 0.005
    chosen = "simple" if simple_ranks_better and simple_as_accurate else "boosted"
    judged = boosted if chosen == "boosted" else simple
    champ = m_boost if chosen == "boosted" else m_simple

    # Revenue: line predictions up with what really came in on the newest date with a full 180 days.
    scale_cut = (last - pd.Timedelta(days=179)).normalize()
    revenue_check: dict[str, Any] | None = None
    scale = 1.0
    if (scale_cut - first).days >= 90:
        sf = build(scale_cut)
        scale = value.fit_scale(sf, judged.predict(sf))
        older = (scale_cut - pd.Timedelta(days=180)).normalize()
        if (older - first).days >= 90:
            of, rf = build(older), sf
            k = value.fit_scale(of, judged.predict(of))
            pred = float((value.raw_future_revenue(rf, judged.predict(rf)) * k).sum())
            actual = float(rf["revenue_next_180d"].sum())
            revenue_check = {"date": scale_cut.date().isoformat(), "predicted_ngn": round(pred),
                             "actual_ngn": round(actual),
                             "error_pct": round((pred - actual) / max(actual, 1.0) * 100, 1)}

    # Final model: learn from every labelled date, then score today's customers.
    final = model.ChurnModel.fit(pd.concat([tr, te], ignore_index=True), seed, chosen)
    scores = scoring.score_now(ws, final, scale)
    now = scores["cutoff"].iloc[0]

    stop_rate = float(y_te.mean())
    limits = [f"Checked on {len(te):,} customers as of {test_cut.date().isoformat()}, of whom {stop_rate:.0%} "
              "stopped buying in the next 90 days."]
    lo, hi = champ["pr_auc_ci95"]
    if hi - lo > 0.15:
        limits.append("With this many customers the result could easily be quite a bit better or worse "
                      f"(PR-AUC between {lo:.2f} and {hi:.2f}).")
    if chosen == "simple":
        limits.append("The simpler model did better on your data, so it is used.")
    elif simple_ranks_better:
        limits.append(f"The simpler model put customers in a slightly better order (PR-AUC {m_simple['pr_auc']:.2f} "
                      f"against {m_boost['pr_auc']:.2f}), but its chances were less accurate (Brier "
                      f"{m_simple['brier']:.3f} against {m_boost['brier']:.3f}). The boosted model is used because "
                      "its chances are what get multiplied by money.")
    if len(inter) == 0:
        limits.append("No complaints, late deliveries or refunds were uploaded, so the model can't use them.")
    if len(customers) == 0:
        limits.append("No customer list was uploaded, so city, channel and loyalty aren't used.")
    if revenue_check is None:
        limits.append("Revenue predictions weren't checked: that needs about 15 months of sales.")
    elif abs(revenue_check["error_pct"]) > 25:
        limits.append(f"Revenue predictions were {revenue_check['error_pct']:+.0f}% off on the check date, so treat "
                      "money figures as rough.")
    if champ["pr_auc"] - stop_rate < 0.1:
        limits.append("The model is barely better than picking customers at random on your data. "
                      "More history or complaint data may help.")

    card: dict[str, Any] = {
        "trained_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
        "data": {"first_sale": first.date().isoformat(), "last_sale": last.date().isoformat(),
                 "customers_with_sales": int(tx["customer_id"].nunique()), "sales": int(len(tx)),
                 "interactions": int(len(inter))},
        "learned_from_dates": [c.date().isoformat() for c in train_cuts],
        "test_date": test_cut.date().isoformat(),
        "test_customers": int(len(te)),
        "test_stop_rate": round(stop_rate, 4),
        "chosen_model": chosen,
        "model": champ,
        "boosted": m_boost,
        "simple": m_simple,
        "random_pick_pr_auc": round(stop_rate, 4),
        "revenue_check": revenue_check,
        "scored_as_of": now.date().isoformat(),
        "customers_scored": int(len(scores)),
        "limits": limits,
        "seconds": round(time.perf_counter() - started, 1),
    }
    folder = store.folder(ws)
    with store.lock(ws):
        buf = BytesIO()
        joblib.dump({"model": final, "scale": scale, "trained_at": card["trained_at"]}, buf)
        model_bytes = buf.getvalue()
        store.write_bytes(folder / "model.joblib.sig", signing.sign(model_bytes).encode())
        store.write_bytes(folder / "model.joblib", model_bytes)
        store.write_bytes(folder / "scorecard.json", (json.dumps(card, indent=2) + "\n").encode())
        scoring.save_scores(ws, scores, card["trained_at"], version)
    return card


def scorecard(ws: str) -> dict[str, Any] | None:
    path = store.folder(ws) / "scorecard.json"
    return json.loads(path.read_text()) if path.exists() else None


def load_sample(ws: str, mode: str = "replace", seed: int = 7) -> dict[str, Any]:
    """Fill a workspace with the made-up business, to try the product before uploading."""
    from custintel import data

    b = data.generate(seed=seed)
    # Move the made-up shop's calendar so its last week of sales is this week, whole weeks at a
    # time so weekdays stay the same. Its scores then read as today's, like a real business's.
    weeks = (pd.Timestamp.now().normalize() - pd.Timedelta(days=1) - b.transactions["date"].max()).days // 7
    shift = pd.Timedelta(weeks=max(weeks, 0))
    cust = b.customers.assign(name="", signup_date=b.customers["signup_date"] + shift)
    b.transactions["date"] = b.transactions["date"] + shift
    b.interactions["date"] = b.interactions["date"] + shift
    out = {
        "customers": store.save(ws, "customers", cust, mode),
        "transactions": store.save(ws, "transactions", b.transactions, mode),
        "interactions": store.save(ws, "interactions", b.interactions, mode),
    }
    return out


