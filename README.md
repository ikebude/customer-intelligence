# Customer Intelligence

Find the customers who are about to stop buying, see what each is worth, and know who to call first.

> **Stage 3 of 8.** The product's core (a made-up Nigerian retail business, the churn model, customer
> value, segments and an honest benchmark), accounts (businesses sign up, invite their team and make API
> keys), and now each business's own data: upload customers, sales and complaints as CSV or Excel, then
> train and judge a model on that business's own history. Scores in the app, the action loop, the web
> app and billing come next (see [tasks/todo.md](tasks/todo.md)).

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
  common, but a real business will score differently. Each business can now upload its own history and
  get its own scorecard (stage 3), which is the number that counts for that business.
- **The two models flag about equally well.** The trees' advantage is calibration (Brier 0.1027 against
  0.1195), which is what lets a score be multiplied by money. The simpler model stays as the check.
- **Revenue is over-predicted by about a quarter.** The scale is set on a July cut-off whose six months
  include a busy December, while the test window (January to July) has none. With a year or more of a
  business's own history, the scale can follow its seasons.
- **Value at risk is an expectation, not a saving.** No retention campaign was run; measuring what calls
  actually save comes with the action loop in stage 5.

## Accounts (stage 2)

Run the API with `uvicorn custintel.api:app` (settings in [.env.example](.env.example)).

- **Sign up** with an email, a password and the business's name: you become the owner of that
  business's workspace, which gets its own data folder (readable only by the server's user).
- **Roles:** owner (people, API keys, closing the workspace), manager (upload data, train, run
  campaigns), agent (work through assigned calls) and viewer (read reports).
- **API keys** (`X-API-Key: cik_...`) act on their own workspace with manager rights, never people or keys.
  They are shown once and stored only as a hash.
- **One business can't see another's.** A workspace you're not in answers "not found", the same as one
  that doesn't exist.
- Password reset, email check and invitations go through an outbox and are sent when SMTP is set.
- Owners can download everything in the workspace; anyone can delete their account (password and `DELETE`).
- Platform admins (`CUSTINTEL_ADMIN_EMAILS`) list workspaces and users, suspend a workspace, and see
  which emails are waiting, never their contents.

| Endpoint | Who | What |
|---|---|---|
| `POST /v1/auth/signup`, `/login`, `/logout`, `/password-reset`, `/verify-email` | anyone | the usual |
| `GET /v1/me`, `POST /v1/me/password`, `/v1/me/delete`, `/v1/me/weekly-emails` | signed in | your account |
| `POST /v1/workspaces`, `PATCH /v1/workspaces/{id}`, `POST /v1/workspaces/{id}/close` | owner | businesses |
| `GET/POST /v1/workspaces/{id}/members`, `/invites`, `/api-keys`, `GET /audit`, `GET /data` | owner (members list: everyone) | people, keys, log, download |
| `GET /v1/workspace` | any role or key | which workspace a request acts on |
| `GET /v1/admin/workspaces`, `/users`, `/emails`, `/audit`, `POST .../suspend` | platform admins | the admin side |

## Your own data (stage 3)

A manager or owner uploads three tables. Only sales are required; the other two make the model better.

| Table | Needs | Can also have |
|---|---|---|
| Sales (`transactions`) | customer, date, amount | payment method |
| Customers | customer | name, city, how they found you, loyalty member, date joined |
| Complaints (`interactions`) | customer, date, what happened | |

- **Files as they come out of the till or the shop system.** CSV (commas, semicolons or tabs) or Excel
  `.xlsx`, up to 20 MB. A title row above the header is fine. Common column names are matched (for example
  "Customer Phone", "Total (NGN)", "Order date"); anything else can be matched by hand with
  `?columns={"amount_ngn":"Paid"}`.
- **Checked, not guessed.** Dates are read as ISO or day first (05/03/2026 is 5 March), amounts lose their
  ₦, NGN and commas, phone numbers keep their leading zero. Rows that can't be used are left out and
  listed by line with the reason. Refunds go in as complaints, not as negative sales.
- **Complaints in your own words.** "Order arrived 3 days late" counts as a late delivery, "asked for
  money back" as a refund, "rude rider" as a complaint.
- **Preview first.** `POST /v1/data/{table}/preview` shows what would be saved and what would be skipped,
  and saves nothing. Uploading the same file twice doesn't count the sales twice.
- **Excel is read without extra packages**, and files that are huge once unpacked or carry XML tricks
  are refused.
- **A model per business, judged on its own history.** The test date is 90 days before the last sale;
  the model learns from up to three earlier monthly dates whose answers end before it. The boosted model
  and the simpler one are both judged; the simpler one is used only when it ranks customers better and
  its chances are as accurate, because the chances get multiplied by money.
- **The scorecard says what it can't do.** It needs about 9 months of sales, at least 100 recent
  customers and 20 who left and 20 who stayed; below that it says so plainly instead of training. It
  checks predicted revenue only with about 15 months of sales, and lists every limit in plain words.
- **Try it first.** `POST /v1/data/sample` fills the workspace with the made-up shop.

On the made-up shop (judged on 2026-04-07, 2,591 customers, 24% left) the boosted model scores PR-AUC 0.74
against 0.24 for picking at random, and predicted six-month revenue was 23% too high.

| Endpoint | Who | What |
|---|---|---|
| `POST /v1/data/{table}/preview`, `PUT /v1/data/{table}?mode=add\|replace`, `DELETE /v1/data/{table}` | manager+ | upload, replace, remove |
| `POST /v1/data/sample` | manager+ | the made-up shop |
| `GET /v1/data` | everyone | rows, date range, customers and revenue per table |
| `POST /v1/model/train`, `GET /v1/model/scorecard` | manager+ / everyone | train and read the scorecard |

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
custintel/accounts.py   accounts, workspaces, roles, sessions, API keys, audit log (control.db)
custintel/auth.py       who is asking and which workspace a request acts on
custintel/ingest.py     reading uploads: column matching, dates, naira amounts, skipped rows
custintel/xlsx.py       Excel reader using only the standard library
custintel/store.py      each workspace's own files
custintel/training.py   a model per business, its scorecard and today's scores
custintel/account_api.py, data_api.py, api.py   the API
custintel/mail.py       outbox and SMTP
tests/                  tests, including one that proves features don't use the future
```

`python -m custintel.data data/` writes the three tables as CSV files, the shape a business will upload.

## Licence

MIT, see [LICENSE](LICENSE).
