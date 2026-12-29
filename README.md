# Customer Intelligence

Find the customers who are about to stop buying, see what each is worth, and know who to call first.

> **All 8 stages built.** The product's core (a made-up Nigerian retail business, the churn model, customer
> value, segments and an honest benchmark), accounts (businesses sign up, invite their team and make API
> keys), and now each business's own data: upload customers, sales and complaints as CSV or Excel, then
> train and judge a model on that business's own history, read its scores, segments and call list, and
> run campaigns that measure what contacting customers actually saved, all from a web app that works on a
> phone, checked for security and speed, with Paystack plans, backups and a one-server setup with HTTPS.
> What's left before real customers is the owner's: a server, a domain, email, a Paystack account, prices
> and the privacy notice's details (see [docs/GOING_LIVE.md](docs/GOING_LIVE.md)).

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
- **Value at risk is an expectation, not a saving.** What contacting customers actually saves is measured
  per campaign against a group kept aside (stage 5), once there are sales after the campaign.

## The web app (stage 6)

Run `uvicorn custintel.api:app` and open http://localhost:8000. The same server gives the web app and the
API (settings in [.env.example](.env.example)).

- **Screens:** sign in, sign up, forgot password, joining from an invitation; Overview (getting started, or
  customers scored, expected leavers, value at risk by segment); Your data (check a file before saving it,
  rows left out by reason); Model (scorecard and limits, train); Customers (search, segment, sort, pages,
  one customer's page); Call list (download for a spreadsheet); Campaigns (start, share out calls, close,
  what it saved); My calls (message, WhatsApp, call and email buttons, record what happened); Team (people,
  invitations, API keys); Account (password, weekly email, download everything, delete account).
- **Roles decide what shows:** viewers read, agents also get My calls, managers upload, train and run
  campaigns, owners manage people and keys.
- **"Just looking?"** A manager can load the made-up shop and train on it in one click to see every screen.
- **Plain and quick.** Three files (`custintel/web/`), no build step, no outside scripts or fonts, a quiet
  look that works at phone width.
- **Safe by construction.** Everything from the server is put on the page as text, never as HTML, so a
  customer name like `<img onerror=...>` shows as those characters. The page policy allows only the app's
  own scripts and styles, no inline scripts. The session token stays in the browser tab (not on the
  computer), and is sent as a header, so there are no cookies to forge requests with. Email links carry
  their one-time token after `#` and the app removes it from the address bar at once.
- A browser test (`e2e/`, Playwright) runs on GitHub: sign up, the made-up shop, scores, a customer, the
  call list download, a campaign, a call recorded, customer data that tries to run as code, and phone width.

## Plans, backups and going live (stage 8)

- **Plans with Paystack:** Starter (free, up to 3,000 customers scored, 3 people), Growth and Business
  (placeholder prices ₦15,000 and ₦45,000 a month; set `CUSTINTEL_PRICE_*_NGN`). Owners pay on Paystack's
  own page; a signed webhook (or asking Paystack directly) adds a month; wrong amounts or currencies
  change nothing; a lapsed plan falls back to Starter after 3 days. Limits are shown always and enforced
  only when `CUSTINTEL_BILLING_ENFORCE=1`. Admins can give a plan by hand for pilots and transfers.
- **Backups:** `python -m custintel.backup` copies the accounts database, every business's folder and the
  model-signing key into one file (SQLite copied safely while running), keeps the newest 14, and `drill`
  checks one opens. `restore` puts one back.
- **Jobs:** `python -m custintel.jobs` sends waiting emails every 5 minutes, makes and checks a backup
  nightly, and sends the weekly email (top 10 to call, campaigns, out-of-date warnings) on Mondays.
- **One server:** `Dockerfile` (non-root, read-only, health check) and `deploy/` (Caddy for HTTPS with an
  upload cap, the app, the jobs). CI builds the image, starts it and runs a backup and drill inside it.
- **Guides:** [docs/GOING_LIVE.md](docs/GOING_LIVE.md), [docs/USER_GUIDE.md](docs/USER_GUIDE.md), a draft
  [privacy notice](docs/PRIVACY.md) to complete and have checked, and [SECURITY.md](SECURITY.md).

## Security and speed (stage 7)

- **Every endpoint is checked** by a test that walks the whole API: nothing answers without signing in,
  nothing answers another business, and viewers can read but never change anything.
- **Saved models are signed.** A model file is a Python pickle, and loading one can run code. Each is signed
  with a key kept beside the control database (or `CUSTINTEL_MODEL_KEY`), and a file that was changed or
  swapped is refused.
- **Training is limited** to 10 times an hour per business, one at a time.
- **Errors** say nothing about the inside of the server, only a request id to quote; every answer carries
  `X-Request-Id`, and the log has one line per request with no query strings, bodies or customer data.
- **HTTPS:** when `CUSTINTEL_PUBLIC_URL` starts with `https://`, browsers are told to use HTTPS only.
- **Already in place from earlier stages:** passwords hashed with scrypt, sessions and API keys stored only
  as hashes, sign-in throttled, sessions ended on a password change or reset, upload size limits, Excel
  files with XML tricks or huge unpacked sizes refused, spreadsheet formulas in downloads neutralised, a
  strict page policy and data shown only as text in the web app.
- **Speed:** files are read once and kept in memory until they change. `python -m custintel.speed --check`
  times the busiest requests on the made-up shop and fails if any is over budget; it runs in CI.

| Request (3,000 customers) | p95 here | Budget |
|---|---:|---:|
| Upload 44,000 sales | 0.7 s | 15 s |
| Train on 78 weeks of sales | 5.4 s | 60 s |
| Customers page, search, segments, one customer | under 20 ms | 300–400 ms |
| Call list (200), CSV (500) | 22 ms, 37 ms | 400 ms, 600 ms |
| My calls, record a call | 17 ms, 14 ms | 600 ms, 200 ms |

## Accounts (stage 2)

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
| Sales (`transactions`) | customer, date, amount | payment method, order or receipt number (rows sharing it become one order) |
| Customers | customer | name, phone, email, city, how they found you, loyalty member, date joined |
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
- **Try it first.** `POST /v1/data/sample` fills the workspace with the made-up shop, its calendar moved
  so its last week of sales is this week.

On the made-up shop (judged on 2026-04-07, 2,591 customers, 24% left) the boosted model scores PR-AUC 0.74
against 0.24 for picking at random, and predicted six-month revenue was 23% too high.

| Endpoint | Who | What |
|---|---|---|
| `POST /v1/data/{table}/preview`, `PUT /v1/data/{table}?mode=add\|replace`, `DELETE /v1/data/{table}` | manager+ | upload, replace, remove |
| `POST /v1/data/sample` | manager+ | the made-up shop |
| `GET /v1/data` | everyone | rows, date range, customers and revenue per table |
| `POST /v1/model/train`, `GET /v1/model/scorecard` | manager+ / everyone | train and read the scorecard |

## Scores and the call list (stage 4)

Training scores every customer who bought in the six months before the last sale, and saves the
scores beside the model, so reading them is quick.

- **Each customer:** chance of stopping in the next 90 days, value at risk, expected six-month revenue,
  segment, days since the last order, and up to three plain reasons. One customer's page adds their last
  ten orders and problems, and their place on the call list.
- **Segments:** customers, average chance of stopping and value at risk in each, so you can see where the
  money at risk sits.
- **Call list:** the top customers by value at risk, how many of them are expected to leave, and what share
  of all value at risk the list covers. As JSON or as a CSV for a spreadsheet; names that start with `=`,
  `+`, `-` or `@` are written so a spreadsheet shows them and doesn't run them.
- **Phone numbers** like `0803 123 4567` used as customer ids are written as `+2348031234567`, ready for
  calls and, in stage 5, WhatsApp.
- **Out of date is said out loud.** Every answer carries the scores' status. Uploading or removing data
  marks them out of date until a manager refreshes them (`POST /v1/scores/refresh`, which scores again
  with the saved model and doesn't retrain). Scores whose newest sale is more than two weeks old are
  flagged too.

| Endpoint | Who | What |
|---|---|---|
| `GET /v1/scores?segment=&min_risk=&q=&sort=&limit=&offset=` | everyone | customers, sorted and filtered |
| `GET /v1/scores/{customer}` | everyone | one customer |
| `GET /v1/segments` | everyone | value at risk by segment |
| `GET /v1/call-list?size=50&format=json\|csv` | everyone | who to call first |
| `POST /v1/scores/refresh` | manager+ | score again after new sales |

## Campaigns and what they saved (stage 5)

- **Start a campaign from the call list** (manager or owner): how many customers, optionally a segment or a
  minimum chance of stopping, and the message staff will send. Customers already in an open campaign, or who
  asked not to be contacted, are left out. Scores that are out of date have to be refreshed first.
- **A group is kept aside at random** (20% unless set otherwise): in each block of customers with similar
  value at risk, one is picked at random and not contacted. Nobody can hand them out or record a call to
  them, because that would spoil the measurement.
- **Calls are shared out** to people with the agent role or above, in turn or one by one. Each agent sees
  only their own calls, with the customer's reasons, last order and usual basket.
- **Drafts, not sending.** For each call the app fills the business's message with the customer's first name
  and the business's name (only `{name}` and `{business}` are filled), and gives a WhatsApp link, a phone link
  and an email draft when it has a number or address. Staff open them and send the message themselves.
- **Outcomes:** spoke to them, said they'll buy again, unhappy, no answer, wrong number, moved to another shop,
  or asked not to be contacted, with a note. "Asked not to be contacted" puts the customer on a list that
  later campaigns respect until a manager takes them off.
- **What it saved:** after 21 days or more of sales past the start (up to 90), the results compare everyone
  picked for contact, reached or not, with the group kept aside: who bought again, revenue per customer, the
  difference with a 95% range, and a plain verdict. When the range includes zero it says it can't tell yet.
- Campaigns live in the workspace's own `actions.db`, are part of the owner's data download, and go when the
  workspace is closed.

| Endpoint | Who | What |
|---|---|---|
| `POST /v1/campaigns`, `POST /v1/campaigns/{id}/assign`, `/close` | manager+ | start, share out, stop |
| `GET /v1/campaigns`, `/v1/campaigns/{id}`, `/v1/campaigns/{id}/results` | everyone | progress and results |
| `GET /v1/my-calls` | agent+ (signed in) | my calls with drafts |
| `POST /v1/campaigns/{id}/outcomes` | agent+ (own calls; managers any) | what happened |
| `GET /v1/do-not-contact`, `DELETE /v1/do-not-contact/{customer}` | manager+ | the do-not-contact list |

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
custintel/training.py   a model per business and its scorecard
custintel/scoring.py    today's scores, segments, call list, out-of-date checks
custintel/actions.py    campaigns, group kept aside, calls, outcomes, drafts, results
custintel/*_api.py, api.py   the API
custintel/web/          the web app: index.html, app.js, app.css
custintel/signing.py    signatures on saved models
custintel/speed.py      the speed check
custintel/billing.py    plans and Paystack payments
custintel/backup.py     backups, restore and the drill
custintel/weekly.py     the weekly email
custintel/jobs.py       emails, nightly backups, the weekly email
custintel/serve.py      starts the server
deploy/, Dockerfile     one server with Caddy and HTTPS
docs/                   going live, user guide, draft privacy notice
e2e/                    the browser test
custintel/mail.py       outbox and SMTP
tests/                  tests, including one that proves features don't use the future
```

`python -m custintel.data data/` writes the three tables as CSV files, the shape a business will upload.

## Licence

MIT, see [LICENSE](LICENSE).
