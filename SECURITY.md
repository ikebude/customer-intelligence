# Security

## Reporting a problem

Email [precious.ikebude@outlook.com](mailto:precious.ikebude@outlook.com) with what you found and how to
reproduce it. Please don't test against a live server with real businesses' data, and give a reasonable
time to fix it before telling others.

## How the app protects data

- **Accounts:** scrypt password hashes; sessions and API keys stored only as SHA-256 hashes; sign-in
  throttled per email; every session ended on a password reset, every other session on a password change;
  one-time links expire and work once.
- **Businesses kept apart:** every request is checked against the business it acts on; another business
  gets the same "not found" as one that doesn't exist. A test walks every API route to prove it.
- **Roles:** viewer, agent, manager, owner, checked on every request. API keys act as managers.
- **Uploads:** size limits before parsing (20 MB for uploads, 64 KB for everything else), Excel files with
  XML entities or huge unpacked sizes refused, rows that can't be read listed and left out.
- **Models:** saved models are signed (HMAC-SHA256) and a changed file is refused, since loading a pickle
  can run code.
- **Web app:** strict Content-Security-Policy (no inline scripts), server data shown only as text,
  session token kept in the tab and sent as a header (no cookies), spreadsheet formulas in downloads
  neutralised.
- **Errors and logs:** errors return a request id and nothing else; logs hold no query strings, bodies or
  customer data.
- **Payments:** Paystack's own checkout only; webhooks checked with Paystack's signature; amount and
  currency checked before a plan changes.
- **Dependencies:** pinned, checked with pip-audit in CI; GitHub Actions pinned to commits.

## Known limits

- Sign-in throttling and rate limits are kept in memory, so the server runs as one process. Move them to
  a shared store (Redis) before running several.
- Backups are not encrypted by the app; encrypt them when copying them off the server.
- No outside penetration test has been done yet.
