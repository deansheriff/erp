# Checks

Phase 20a (ADR 0043). Permissions are in `docs/PERMISSIONS.md`.

Checks look for things in the money records that are worth a second look. The ERP's own
fixed rules find them, so the same records always give the same result. A warning never
blocks an approval or a payment.

## Turning them on

Checks start **off**. In **Checks → Settings** (Finance Managers and Organisation
Administrators), switch *Checks* on and save. Only records made from that day are checked,
so old records don't arrive as a flood of warnings. They're still compared with older ones.
Turning checks off and on again starts from the new day.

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

## When they run

- **Every five minutes** for the last two days' records. Saving a supplier or a payment
  asks for a look a few seconds later.
- **At 02:02** a full pass over everything since checks were turned on. It also closes a
  warning whose cause has gone, as *No longer applies*.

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
  numbers and the supplier's name. Never bank details, people's names or receipts.
- **When it shows:** the assistant is on and *Business records* has been accepted
  (`docs/ASSISTANT.md`). It counts towards the person's monthly requests.
