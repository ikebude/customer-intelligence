# Customer Intelligence: SaaS plan

Each stage is one pull request. Nothing merges without the owner's yes.

## Stage 1: own repository and an honest core
- [x] Only product code; no exercise files or the PwC workbook
- [x] Made-up Nigerian retail business: customers, naira transactions, complaints
- [x] Features as of a date that never look ahead (tested)
- [x] Train on earlier dates, judge on a later one; calibrated model, baseline kept as a check
- [x] Plain reasons, expected revenue, value at risk, segments, call list
- [x] Pinned packages and Actions, pip-audit, Dependabot

## Stage 2: accounts and workspaces
- [x] Sign-up, sign-in, workspaces, roles (owner, manager, agent, viewer), API keys, admin console, audit log

**Review (stage 2):** control plane ported from the Expense Tracker (scrypt passwords, hashed sessions and
keys, login throttle, outbox), made business-only with four roles; each workspace gets its own 700 data
folder; keys act as managers; data download and account deletion from the start; 15 new tests.

## Stage 3: bring your own data
- [x] Upload customers and sales (CSV or Excel), match columns, check dates and amounts
- [x] Train and judge a model per business on its own history; show the scorecard and honest limits

Review: uploads are the request body (no multipart package needed), up to 20 MB, CSV or .xlsx read with
the standard library (XML entities and zip bombs refused). Rows that can't be used are listed by line.
Same file twice isn't double-counted. Dates for learning and testing come from each business's own range;
the simpler model is used only when it ranks better and is as well calibrated. Too little data is refused
with a plain message. 12 new tests (34 in all).

## Stage 4: scores
- [x] Churn risk with reasons, segments, expected revenue, value at risk, call list per workspace

Review: scores are worked out at training (or on refresh with the saved model) and saved, so reads are
quick. Every answer says if scores are out of date (data changed since, or newest sale over 14 days
old). Call list as JSON or CSV with spreadsheet-formula protection; Nigerian phone numbers normalised.
The made-up shop's dates are moved to this week when loaded. 7 new tests (41 in all).

## Stage 5: action loop
- [x] Campaigns, call assignments, outcomes (kept, lost, no answer), a group not called to measure what calls save
- [x] WhatsApp click-to-chat and email drafts that staff send themselves

Review: per-workspace actions.db (600). Group kept aside one per block of similar value, picked at random,
never handed out or recorded. Results compare everyone picked (reached or not) with the group kept aside,
with a 95% range and a plain verdict, after 21+ days of sales. Do-not-contact list respected by later
campaigns. Message templates fill only {name} and {business}. Customer list now takes phone and email.
6 new tests (47 in all).

## Stage 6: web app
- [x] Monochrome design, phone and laptop, browser test

Review: served by the API at / from three files, no build step and no outside scripts. Strict page policy
(script-src 'self', no inline scripts or style attributes); all data put on the page as text. Session token
in sessionStorage, sent as a header. Every API path the app calls is checked to exist. Browser journey
(Playwright 1.66.1) runs as its own GitHub job. General rate limit raised from 60 to 300 a minute, since one
office can share an address. 3 new tests here (50 in all) plus the browser test on GitHub.

## Stage 7: security and speed
- [x] Hostile tests (other workspaces, uploads), headers, limits, data download and account deletion, timing report

Review: a test walks every API route (strangers, another business, viewers). Saved models signed (HMAC,
key beside control.db or CUSTINTEL_MODEL_KEY); a changed file is refused. Training 10 an hour per business.
Request ids on every answer and in the one-line access log; 500s carry only the id. HSTS when the public URL
is https. Files cached in memory by size, time and inode, copies handed out. Speed check in CI with
budgets; every page under 50 ms here. 9 new tests (59 in all).

## Stage 8: billing and going live
- [x] Paystack plans (placeholder prices), user guide, privacy notice draft, Docker, Caddy, backups, GOING_LIVE.md

Review: Paystack ported from the owner's Expense Tracker (his choice, Dec 26); plans limit customers scored
and people, enforced only when switched on. Backups include the model-signing key, so restored models load.
Jobs loop replaces crontab lines. Docker image checked in CI (health, page, backup, drill, non-root).
16 new tests (75 in all).

## Owner decisions
- Whether selling this beside 3Consulting's Customer-Intelligence-System is fine under his job terms
- Host, domain, email provider, Paystack account, prices
