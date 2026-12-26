# Checks

Phases 20a and 20b (ADR 0043). Permissions are in `docs/PERMISSIONS.md`.

Checks look for things in the money records, and in the forecasts (`docs/FORECASTS.md`),
that are worth a second look. The ERP's own
fixed rules find them, so the same records always give the same result. A warning never
blocks an approval or a payment.

## Turning them on

Checks start **off**. In **Checks → Settings** (Finance Managers and Organisation
Administrators), switch *Checks* on and save. Only records made from that day are checked,
so old records don't arrive as a flood of warnings. They're still compared with older ones.
Turning checks off and on again starts from the new day. The forecasts look at how things
stand now, whatever that day is.

Each area has its own tab, saved on its own. The main switch and the morning message are
above them all.

## What's checked

| Check | Warns when | Starting figure (to confirm) |
|---|---|---|
| Likely duplicate bill | a supplier has an earlier bill for the same total dated close by, or with the same invoice number once spaces and punctuation are ignored | within 30 days |
| Supplier bank details changed | details a supplier already had are changed. **High** when a payment is prepared soon after, or was already waiting for approval | 14 days |
| Round-sum expense | a claim line is at least the minimum and an exact multiple of the step | from ₦20,000 in steps of ₦5,000 |
| Same expense twice | a receipt file is on two claims, or one person claims the same amount for the same day twice | on |
| Journal at an odd hour | a person posts a journal by hand between two times, Lagos time | 22:00 to 06:00 |

Not checked: draft, returned, rejected and cancelled claims, debit notes, bills fully
cancelled by debit notes, reversed payments, reversing journals, and journals the system
posts itself.

### On the forecasts

| Check | Warns when | Told each morning |
|---|---|---|
| Stock about to run out | an item is on the reorder page. **High** when it runs out before an order placed today would arrive | Inventory Managers |
| Cash running low | the next 13 weeks fall below the lowest balance to keep. **High** below zero | people who review money |
| Paying later than usual | an invoice is 7 or more days later than the customer usually pays | people who review money |
| Over the credit limit | a customer owes more than their limit | people who review money |
| Heading over budget | a project is heading for more than 10% over its budget | the project's own manager |
| Heading late | a project is heading to end 7 or more days late, or a milestone is past its date | the project's own manager |

A project's warnings are seen and decided by its own manager, and by people who can manage
every project.

## When they run

- **Every five minutes** for the last two days' records. Saving a supplier or a payment
  asks for a look a few seconds later.
- **At 02:02** a full pass over everything since checks were turned on. It also closes a
  warning whose cause has gone, as *No longer applies*.
- **The forecasts** are checked at 02:02 and after the settings are saved. Credit limits are
  also checked every five minutes and when an invoice is issued.

Both run in the background worker, so the worker and its scheduler must be running.

## A warning

- **Checks → Warnings** lists them by state: *Open*, *Fine*, *Real problem*, *No longer
  applies*.
- **On the record:** open warnings and real problems show at the top of the supplier,
  bill, payment, claim or journal, to anyone who can open it.
- **Deciding:** *Mark as fine* or *It's a real problem*, always with a reason or note. It
  changes nothing else: deal with the record in the usual way.
- **Your own entry:** nobody decides a warning about something they entered. For a bank
  change, that includes whoever prepared a payment near it.
- **Coming back:** one marked fine returns only if the records it's about change.
  Decided warnings can be reopened. Deciding and reopening are audited.
- **Bank accounts** show their last four digits only.

## Messages

- **A supplier's bank change** is sent at once to everyone who reviews checks, and again if
  it becomes High. It names the supplier, never the account.
- **The morning message**, at 08:00 Lagos time: "5 new warnings to check". Nothing is sent
  when there's nothing new.

Both go to the inbox and the phone app's notifications.

## Explain

A button on a warning asks the AI assistant why it's worth a look and what to check first.
Nothing is sent until someone presses it.

- **What's sent:** the check, dates, amounts, record numbers, expense categories, invoice
  numbers, and the supplier's, item's or project's name. Never bank details, people's or
  customers' names, or receipts.
- **When it shows:** the assistant is on and *Business records* has been accepted
  (`docs/ASSISTANT.md`). It counts towards the person's monthly requests.
