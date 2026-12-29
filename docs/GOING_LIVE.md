# Going live

This guide puts Customer Intelligence on one server with HTTPS, email, payments and backups. The
host, the domain, the email provider, the Paystack account and the prices are the owner's choices;
nothing here signs up for anything.

## 1. What you need

- A Linux server (Ubuntu 24.04 is fine) with 2 GB of memory and Docker installed. Training uses one
  CPU core for a few seconds per business; 2 cores leave room for everyone else.
- One address with an A record pointing at the server, for example `ci.yourdomain.ng`. The same
  address serves the web app and the API.
- Ports 80 and 443 open. Close everything else except SSH.
- An encrypted disk. Most cloud providers encrypt volumes by default; check yours.
- Businesses upload their customers' names, phone numbers and what they bought. That is personal data
  under the Nigeria Data Protection Act 2023. A host with a Nigerian data centre keeps it simple, and
  the businesses you sell to will ask where their data is kept.
- Before real users: an SMTP account (for resets, invitations and the weekly email) and a Paystack account.

## 2. Start it

```bash
git clone https://github.com/ikebude/customer-intelligence.git
cd customer-intelligence
cp deploy/.env.example deploy/.env
chmod 600 deploy/.env
nano deploy/.env            # address, admin email, SMTP, Paystack, prices
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env up -d --build
```

Caddy gets the HTTPS certificate by itself within a minute. Open `https://<your address>/`, create an
account with the admin email, and load the made-up shop to check every screen.

What the setup already does:
- The app runs as a non-root user on a read-only file system, with no extra Linux privileges and a
  health check. Everything it keeps (accounts, every business's folder, the model-signing key,
  backups) is in the `custintel-data` volume.
- Only Caddy is reachable from outside, and it refuses uploads over 21 MB. The app trusts Caddy's
  forwarded address, so rate limits apply per person; nothing else can reach the app to fake one.
- HTTPS only, with HSTS, and a strict page policy in the web app.
- A `jobs` container sends waiting emails every 5 minutes, makes and checks a backup every night at
  02:00 Lagos time, and sends the weekly email on Mondays at 07:00. No crontab needed.

## 3. Settings to check before real users

| Setting | Why |
|---|---|
| `CUSTINTEL_ADMIN_EMAILS` | Only these people reach `/v1/admin`. |
| `ALLOW_SIGNUP` | `0` while you only want businesses you invite. |
| `CUSTINTEL_SMTP_*` | Without them, password resets, invitations and weekly emails never arrive. |
| `CUSTINTEL_PAYSTACK_SECRET_KEY` | Test key first; live key only after a full test payment. In Paystack's dashboard, set the webhook URL to `https://<your address>/v1/billing/paystack/webhook`. |
| `CUSTINTEL_BILLING_ENFORCE` | `1` when you start charging. Until then limits are shown but not applied. |
| `CUSTINTEL_PAYSTACK_WEBHOOK_SECRET` | The webhook signing secret (`whsec_...`) from Paystack's webhook settings. The server then checks the newer `Paystack-Signature` header and refuses calls over five minutes old; the older header still works as a fallback. |
| `CUSTINTEL_PRICE_GROWTH_NGN`, `CUSTINTEL_PRICE_BUSINESS_NGN` | The real monthly prices (placeholders now: ₦15,000 and ₦45,000). A year paid at once costs ten months; owners are reminded 7, 3 and 1 days before a plan ends. |
| `CUSTINTEL_ENV` | `production` hides the developer API pages (`/docs`). |
| `CUSTINTEL_LEGAL_*`, `CUSTINTEL_SUPPORT_EMAIL`, `CUSTINTEL_DATA_LOCATION` | Fill in the Terms, Privacy and Refunds pages (`/legal/terms` and so on) and `/.well-known/security.txt`. Paystack's go-live review looks for these pages. They say "Draft" until `CUSTINTEL_LEGAL_REVIEWED=1`, which you set after a lawyer has read them. The refund window (`CUSTINTEL_REFUND_DAYS`, 7 by default) is your decision. |
| `CUSTINTEL_MODEL_KEY` | Optional. Leave empty and a key is made in the volume; set it if you'd rather keep it in a secrets manager. Losing it means businesses retrain once. |

Plans (placeholders until you decide): Starter is free for up to 3,000 customers scored and 3 people;
Growth up to 20,000 customers and 10 people; Business up to 100,000 customers and 50 people. "Customers
scored" means those who bought in the six months before the business's last sale. Change the limits in
`custintel/billing.py` if you want different ones.

To give a business a plan by hand (a pilot, a bank transfer, a refund):
`POST /v1/admin/workspaces/{id}/plan` with `{"plan": "growth", "days": 30}`. It's recorded in the audit log.

The app logs a plain-language warning at start-up for risky settings (an http address, billing on
without Paystack, a Paystack test key on a public address, sign-up open with no admin). Check `docker compose -f deploy/docker-compose.prod.yml logs app` after each change.

## 4. Backups and restoring

The `jobs` container keeps the newest 14 nightly backups in the volume's `backups` folder and checks
each one opens (the drill). They are not encrypted, so copy them off the server encrypted, to another
city if you can, for example:

```bash
docker compose -f deploy/docker-compose.prod.yml cp app:/data/backups ./backups
gpg --symmetric --cipher-algo AES256 backups/customer-intelligence-*.tar.gz
```

To make one by hand, or check one:

```bash
docker compose -f deploy/docker-compose.prod.yml exec app python -m custintel.backup
docker compose -f deploy/docker-compose.prod.yml exec app python -m custintel.backup drill
```

To restore, stop the app and the jobs, restore, start them again:

```bash
docker compose -f deploy/docker-compose.prod.yml stop app jobs
docker compose -f deploy/docker-compose.prod.yml run --rm app python -m custintel.backup restore /data/backups/<file>
docker compose -f deploy/docker-compose.prod.yml start app jobs
```

Try a restore on a spare server once before you have real customers, so you know it works.

## 5. Updating

```bash
git pull
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env up -d --build
```

Accounts, data and models live in the volume, so an update keeps them. Make a backup first.

## 6. Before you take money

- [ ] A test payment with the Paystack test key goes through and the plan changes; the webhook is set.
- [ ] Emails arrive (sign up with a new address and confirm it).
- [ ] A backup is copied off the server and a restore was tried on a spare server.
- [ ] The privacy notice (`docs/PRIVACY.md`) has your details in it and is published at a link you give
      businesses, and a data processing agreement is ready for businesses that ask.
- [ ] Prices and plan limits are the ones you want; `CUSTINTEL_BILLING_ENFORCE=1`.
- [ ] Sign-up is open or closed on purpose (`ALLOW_SIGNUP`).
