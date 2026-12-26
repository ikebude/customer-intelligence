"""Churn model: train on earlier cut-offs, judge on a later one the model never saw.

Two models are compared:
- a class-balanced logistic regression (the plain baseline), and
- gradient-boosted trees with isotonic calibration (the champion), so a predicted 30% means about
  30 in 100 such customers really stop, and can be multiplied by what each is worth.

Each score comes with up to three reasons, found by asking the model itself: how much lower would this
customer's risk be if this one fact were typical? The facts that lower it most are the reasons.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from custintel.features import CATEGORICAL, NUMERIC, REASONS


def _prep() -> ColumnTransformer:
    return ColumnTransformer([
        ("num", Pipeline([("impute", SimpleImputer(strategy="median")), ("scale", StandardScaler())]), NUMERIC),
        ("cat", OneHotEncoder(handle_unknown="ignore", min_frequency=20), CATEGORICAL),
    ])


def baseline() -> Pipeline:
    return Pipeline([("prep", _prep()),
                     ("clf", LogisticRegression(class_weight="balanced", max_iter=2000))])


def champion(seed: int = 42, rows: int = 10_000) -> Pipeline:
    gbdt = HistGradientBoostingClassifier(max_depth=4, learning_rate=0.05, max_iter=250,
                                          l2_regularization=1.0, random_state=seed)
    # Isotonic calibration needs plenty of rows; a small business gets the smoother sigmoid.
    method = "isotonic" if rows >= 1000 else "sigmoid"
    return Pipeline([("prep", _prep()),
                     ("clf", CalibratedClassifierCV(gbdt, method=method, cv=5))])


def at_budget(y: np.ndarray, score: np.ndarray, budget: float) -> tuple[float, float]:
    """(recall, precision) when calling the top ``budget`` share of customers by score."""
    k = max(1, int(round(len(score) * budget)))
    top = np.argsort(-score, kind="stable")[:k]
    hits = y[top].sum()
    return float(hits / max(1, y.sum())), float(hits / k)


def bootstrap_ci(y: np.ndarray, score: np.ndarray, metric, n: int = 500, seed: int = 0) -> tuple[float, float]:
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(n):
        idx = rng.integers(0, len(y), len(y))
        if y[idx].min() == y[idx].max():
            continue
        vals.append(metric(y[idx], score[idx]))
    return float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))


def evaluate(y: np.ndarray, score: np.ndarray) -> dict[str, Any]:
    r20, p20 = at_budget(y, score, 0.20)
    r10, p10 = at_budget(y, score, 0.10)
    return {
        "pr_auc": round(float(average_precision_score(y, score)), 4),
        "pr_auc_ci95": [round(v, 4) for v in bootstrap_ci(y, score, average_precision_score)],
        "roc_auc": round(float(roc_auc_score(y, score)), 4),
        "brier": round(float(brier_score_loss(y, score)), 4),
        "recall_at_20pct": round(r20, 4),
        "precision_at_20pct": round(p20, 4),
        "recall_at_10pct": round(r10, 4),
        "precision_at_10pct": round(p10, 4),
        "best_possible_recall_at_20pct": round(min(1.0, 0.20 / max(float(y.mean()), 1e-9)), 4),
    }


@dataclass
class ChurnModel:
    pipeline: Pipeline
    typical: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def fit(cls, train: pd.DataFrame, seed: int = 42, kind: str = "boosted") -> "ChurnModel":
        """``boosted`` is the gradient-boosted champion; ``simple`` is the logistic baseline."""
        maker = baseline() if kind == "simple" else champion(seed, rows=len(train))
        pipe = maker.fit(train[NUMERIC + CATEGORICAL], train["stopped"].to_numpy())
        typical: dict[str, Any] = {c: float(train[c].median()) for c in NUMERIC}
        typical.update({c: train[c].mode().iat[0] for c in CATEGORICAL})
        return cls(pipe, typical)

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        return self.pipeline.predict_proba(frame[NUMERIC + CATEGORICAL])[:, 1]

    def reasons(self, frame: pd.DataFrame, top: int = 3, min_drop: float = 0.02) -> list[list[str]]:
        """Up to ``top`` plain reasons per customer, biggest first."""
        x = frame[NUMERIC + CATEGORICAL].reset_index(drop=True)
        base = self.predict(x)
        drops = np.zeros((len(x), len(NUMERIC + CATEGORICAL)))
        for j, col in enumerate(NUMERIC + CATEGORICAL):
            swapped = x.copy()
            swapped[col] = self.typical[col]
            drops[:, j] = base - self.predict(swapped)
        cols = NUMERIC + CATEGORICAL
        out = []
        for i in range(len(x)):
            order = np.argsort(-drops[i], kind="stable")
            out.append([REASONS[cols[j]] for j in order[:top] if drops[i, j] >= min_drop])
        return out
