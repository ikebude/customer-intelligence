# Customer Intelligence

Find the customers who are about to stop buying, see what each is worth, and know who to call first.

> **Stage 1 of 8.** This repository holds the product's core: a made-up Nigerian retail business, the
> churn model, customer value and segments, and an honest benchmark. Accounts, uploads, the web app and
> billing come in later stages (see [tasks/todo.md](tasks/todo.md)).

## What it does

For each customer who bought in the last six months it gives:

- **Chance they stop buying** in the next 90 days, calibrated, with up to three plain reasons
  ("hasn't bought for a while", "complained recently").
- **Expected revenue** over the next 180 days and **value at risk** (chance of stopping × what they'd
  spend in a year if they stayed).
- **A segment**: Champions, Loyal, At risk high value, New or promising, Needs attention, Drifting away.
- **A call list** ranked by value at risk, so a small team spends its calls where the money is.

## Results (made-up business, judged on a date the model never saw)

Trained on three monthly cut-offs (July to September 2025), judged on 2026-01-05 with the following
90 days as the answer: 2,458 active customers, 19.9% of whom stopped buying.

| | Logistic baseline | Calibrated trees (used) |
|---|---:|---:|
| PR-AUC (random ranking scores 0.20) | 0.7061 | **0.7076** (95% CI 0.6701–0.7415) |
| ROC-AUC | 0.8553 | 0.8509 |
| Brier score (lower is better calibrated) | 0.1195 | **0.1027** |
| Share of leavers reached calling the top 20% | 0.6531 | 0.6327 |
| Hit rate calling the top 10% | 0.8577 | 0.8374 |

- Of the 50 customers at the top of the call list, **41** really stopped buying.
- Predicted 180-day revenue was **+24.1%** off the real total
  (₦365,952,572 against ₦294,957,700).

Reproduce: `pip install -r requirements-dev.txt`, then `python -m custintel.pipeline` (writes
`reports/metrics.json` and `reports/call_list.csv`) and `pytest`.

## Honest limits

- **The business is made up.** `custintel/data.py` generates 3,000 customers, their purchases in naira and
  their complaints from a seed. It is built so falling purchases and trouble come before leaving, which is
  common, but a real business will score differently. Real numbers come when businesses upload their own
  history (stage 3).
- **The two models flag about equally well.** The trees' advantage is calibration (Brier 0.1027 against
  0.1195), which is what lets a score be multiplied by money. The simpler model stays as the check.
- **Revenue is over-predicted by about a quarter.** The scale is set on a July cut-off whose six months
  include a busy December, while the test window (January to July) has none. With a year or more of a
  business's own history, the scale can follow its seasons.
- **Value at risk is an expectation, not a saving.** No retention campaign was run; measuring what calls
  actually save comes with the action loop in stage 5.

## Where it came from

This started as the customer-retention study in the
[ai-ml-data-engineering](https://github.com/ikebude/ai-ml-data-engineering) portfolio repo. That study used
a telecom workbook from a PwC job simulation, which isn't licensed for a paid product, so the product
uses generated data instead. It is a separate product from any employer's system and shares no code with one.

## Layout

```
custintel/data.py       made-up Nigerian business (customers, transactions, complaints)
custintel/features.py   one row per customer as of a date, never looking ahead
custintel/model.py      baseline and calibrated model, budget metrics, reasons
custintel/value.py      expected revenue, value at risk, segments
custintel/pipeline.py   the benchmark that writes reports/
tests/                  tests, including one that proves features don't use the future
```

`python -m custintel.data data/` writes the three tables as CSV files, the shape a business will upload.

## Licence

MIT, see [LICENSE](LICENSE).
