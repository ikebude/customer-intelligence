# Privacy notice (draft)

> **Draft for the owner to complete and have checked by a lawyer before real businesses use the
> service.** Fill in everything in [square brackets]. This is not legal advice.

Last updated: [date]

## Who we are

Customer Intelligence is run by [your registered business name, or "Precious Chidiebere Ikebude"],
[address], Nigeria ("we"). Contact for anything about your data: [email]. [If you appoint one: our Data
Protection Officer is [name], [email].]

## Two kinds of personal data

1. **About you, our customer's staff:** your name if you give it, your email, a scrambled (hashed)
   password, which businesses you belong to and your role, when you signed in, and what you did in the
   app (the audit log).
2. **About your business's customers,** which your business uploads: customer codes or phone numbers,
   names and emails if included, what and when they bought, complaints, late deliveries and refunds,
   and what your staff recorded after contacting them.

For the second kind, **your business decides** what to upload and why, so under the Nigeria Data
Protection Act 2023 your business is the data controller and we process the data on its behalf. Your
business is responsible for having a lawful basis to use its customers' data this way and for telling
its customers. We give businesses a data processing agreement on request.

## What we do with it

- Run the service: train a model on each business's own data, score its customers, show the call list
  and campaigns, and send the emails you asked for (password resets, invitations, the weekly email).
- Keep it secure and find problems: sign-in records, the audit log and a one-line log of each request
  without its contents.
- Take payment: Paystack handles card payments on its own pages; we never see card details.

We don't sell personal data, use one business's data for another business, or use it to train models
for anyone else. Each business's data is kept in its own folder that other businesses can't reach.

## Who else handles it

| Who | What for | Where |
|---|---|---|
| [Hosting provider] | Runs the server and stores the data | [country, city] |
| [Email provider] | Delivers the emails | [country] |
| Paystack | Takes payments | Nigeria |
| [Backup storage, if off the server] | Keeps encrypted backups | [country, city] |

The weekly email holds customer names or codes and their chance of stopping, but no phone numbers
or emails. Staff send WhatsApp messages and emails to customers from their own phones and accounts;
the app only prepares the text.

## How long we keep it

- A business's data stays until the business deletes a table, closes the business, or the owner deletes
  their account; then it's deleted from the live server at once.
- Backups are kept for 14 days, so deleted data is gone from them within 14 days.
- Audit-log entries are kept [for X months] for security.

## Your rights

You can ask to see, correct, download or delete your personal data, and object to how it's used. Owners
can download everything a business holds and close it from the app. Customers of a business should ask
that business first; we help it answer. Write to [email]; we answer within [30] days. You can also
complain to the Nigeria Data Protection Commission (ndpc.gov.ng).

## Security

Passwords are stored only as scrypt hashes; sessions and API keys only as hashes. Traffic is HTTPS
only. Data is on an encrypted disk [confirm with your host], each business's folder is readable only
by the app, and saved models are signed so a changed file is refused. If we learn of a breach that
affects your data, we tell the affected businesses within [72] hours.

## Changes

We'll email owners before changes that affect how their data is used.
