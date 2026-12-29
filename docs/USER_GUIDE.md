# Customer Intelligence: user guide

Customer Intelligence shows which of your customers are about to stop buying, what each is worth,
and who to call first. Then it helps your team contact them and shows what the calls saved.

## Getting started

1. **Create your account** with your email, a password and your business's name. You're its owner.
2. **Upload your sales** on *Your data*: a CSV or Excel file from your till or shop system with, for
   each sale, the customer (a code or phone number), the date and the amount. *Check the file* first:
   it shows what will be saved and lists any row it can't use, with the reason. Then *Save*.
3. **Add your customer list and complaints** if you have them. Names, phone numbers and emails make the
   call list easier to use; complaints, late deliveries and refunds make the scores better.
4. **Train a model** on *Model*. It needs about 9 months of sales and at least 100 customers who bought
   recently. The scorecard says how well the model did on your own history, and what it can't do.

Just looking? On *Overview*, *Try it with a made-up shop* loads a made-up Nigerian shop with 3,000
customers so you can see every screen. Upload your own data later with *Replace what's there*.

## Every week

- **Upload new sales**, then *Refresh scores* on *Customers* (no retraining needed). If the scores are
  out of date the app says so at the top of the page.
- **Read the call list** on *Call list*: customers ranked by the money at risk if they leave, with why.
  *Download for a spreadsheet* if you'd rather work from Excel.
- **The weekly email** (on by default, *Account* to turn off) sends the top 10 to call each Monday.

## Running a campaign

1. On *Campaigns*, *New campaign*: a name, how many customers, and the message your staff will send.
   `{name}` becomes the customer's first name and `{business}` your business's name.
2. **About a fifth of the customers are kept aside** and not contacted. That's on purpose: comparing
   them with the customers you contacted is the only way to know what the calls really saved.
3. **Share out the calls**: tick the people who'll make them (agents, managers or owners).
4. **Agents open *My calls***: each call has the reasons, the message and buttons for WhatsApp, a phone
   call and email. The message opens in the agent's own WhatsApp or email; the app never sends anything.
   After each call, choose what happened and save.
5. **Results**: once you've uploaded about three weeks of sales after the start, the campaign shows how
   many contacted customers bought again against those kept aside, and what that's worth. If the
   difference could be chance, it says it can't tell yet.

A customer who asks not to be contacted is kept off later campaigns until a manager removes them from
the list.

## Your team

On *Team* the owner invites people with one of four roles:

| Role | Can |
|---|---|
| Viewer | Read everything: scores, call list, campaigns |
| Agent | Also make the calls given to them and record what happened |
| Manager | Also upload data, train, refresh scores and run campaigns |
| Owner | Also invite people, make API keys, pay, download everything and close the business |

An **API key** lets your till or shop system upload sales by itself. It acts as a manager, never on
people or keys, and is shown once.

## Your plan

*Plan* shows your plan, how many customers are scored and how many people are in your team. Owners pay
on Paystack's own page; each payment adds a month.

## Your data

- Each business's data is kept in its own folder that no other business can reach.
- The owner can *Download everything* on *Account*: customers, sales, complaints, the scorecard,
  campaigns and the team, as one file.
- Closing the business deletes its data. Deleting your account deletes businesses where you're the
  only member.
