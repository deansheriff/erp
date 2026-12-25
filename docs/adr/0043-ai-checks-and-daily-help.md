# ADR 0043: Checks, forecasts and the rest of the AI roadmap

- **Status:** accepted (2026-12-25); 20a built
- **Builds on:** ADR 0035 (the assistant and what may leave the system), ADR 0041 (agents
  and their tools), `docs/ROADMAP.md`

## Context

The AI workforce (Phase 18) covered the first item of the roadmap. The owner asked for the
rest on 2026-12-25. It's too much for one piece of work, so it's built as Phase 20, in
stages that are each designed, approved, built and tested on their own.

## Decisions agreed with the owner (2026-12-25)

1. **Checks and forecasts come first.**
2. **The ERP's own rules find problems; AI only explains them.**
   - The same records always give the same result, and checks work with the assistant off.
   - AI writes a plain-language explanation when a person asks for one, and only if the
     *Business records* kind has been accepted (ADR 0035).
3. **Warn only.** A warning never blocks an approval or a payment. Someone marks it as
   fine, with a reason, or as a real problem.
4. **Managers are told once a day**, in one morning message for their area. A change to a
   supplier's bank details is sent at once.
   - Money: Finance Managers.
   - Stock: Inventory Managers.
   - Projects: each project's own manager.

## Stages

| Stage | What it builds |
|---|---|
| **20a** Checks | The Checks page, the money checks (below), warnings on the records themselves, clearing a warning, the morning message, the settings and *Explain*. |
| **20b** Forecasts | Stock run-out and suggested reorders, the cash forecast, projects heading over budget or late, late payers and suggested credit limits. Their warnings use 20a's page and message. |
| **20c** Tax checks | Statutory settings that look out of date against the confirmed figures; draft filing summaries for VAT, WHT and PAYE. |
| **20d** Questions | Plain-English questions across the modules a person can see, and why a figure changed, with links to the records. |
| **20e** Documents and drafting | Bank statements into the bank import; supplier quotes into the quote form. Chasing letters, offer and warning letters from HR templates, RFQ wording and award reasons, and payslip explanations for staff. |
| **20f** Support, projects and requests | Ticket routing, suggested replies and SLA risk; a brief into milestones and tasks; weekly status reports; leave and expense requests sorted for approvers. |
| **20g** Daily help | Each person's daily briefing, voice and meeting notes into tasks, repeating agent tasks, and an email inbox agents may read. |

The business questions of 20b to 20g are asked at the start of each stage. The outlines
above are the roadmap's, not decisions.

## 20a: the checks

Every number here is an editable setting and is **to confirm**.

| Check | Warns when | Default |
|---|---|---|
| Likely duplicate bill | a supplier has another bill for the same total dated close by, or whose invoice number is the same once spaces and punctuation are ignored | 30 days |
| Supplier bank details changed | existing bank details are changed (adding the first ones isn't a change). It's marked **High** when a payment to the supplier is prepared within the window after the change | 14 days |
| Round-sum expense | a claim line is at least the minimum and an exact multiple of the step | from ₦20,000, in steps of ₦5,000 |
| Same expense twice | a receipt file is on two claims, whoever made them, or one person claims the same amount for the same day twice | on |
| Journal at an odd hour | a person posts a manual journal between the two times, Lagos time | 22:00 to 06:00 |

- **What isn't checked:** cancelled and rejected claims, debit notes, reversed payments,
  reversing journals, and journals the system posts itself.
- **From when:** records made on or after the day checks are turned on, so old records
  don't arrive as a flood of warnings. The records they're compared with can be older.

### When checks run

- **Every five minutes** for what changed since the last run. A bank-detail change is
  found and sent then, which is what "at once" means here.
- **Overnight**, a full pass before the morning message. It also closes a warning whose
  cause has gone (a duplicate draft bill that was deleted), marked *No longer applies*.
- **A warning is made once** for the same records. One marked as fine doesn't return
  unless the records it's about change.

### A warning

- **What it holds:** the check, how serious it is (High or Normal), a one-line reason in
  plain words with the figures, links to the records, when it was found, and its state:
  *Open*, *Fine* (with the reason), *Real problem* (with a note) or *No longer applies*.
- **On the record:** the supplier, bill, payment, expense claim or journal shows its open
  warnings at the top, to anyone who can open the record. Approving and paying still work.
- **Bank account numbers** are shown by their last four digits only.
- **Clearing one:** it can't be cleared by the person whose entry it's about (to confirm).
  Clearing and reopening are audited.
- **Marking a real problem** changes nothing else. The person then deals with the record
  in the usual way (reverse, reject, or a debit note).

### Who sees and does what

| Permission | What it allows | Template roles (to confirm) |
|---|---|---|
| `checks.money.review` | see and clear money warnings; get the morning message and bank-change alerts | Finance Manager |
| `checks.settings.manage` | turn checks on or off and change the numbers | Finance Manager |

- **20b adds** a stock permission for Inventory Managers. Project managers see their own
  projects' warnings without one.
- **Opening a record** from a warning still needs that record's own permission.

### Messages

- **The morning message** goes to the inbox and the phone at 08:00 Lagos time (to
  confirm), as one entry: "5 new warnings to check". Nothing is sent when there's nothing
  new.
- **A bank-detail change** is its own message, naming the supplier but never the account.

### Explain

- **A button on a warning.** The provider gets the warning's own facts: the check, the
  dates, amounts, record numbers and the supplier's name. It never gets bank details,
  people's names or receipts.
- **It answers** why this is worth a look and what to check first. It never says that
  someone did something wrong, and never decides the warning.
- **It counts** towards the person's monthly assistant requests (ADR 0035), and is hidden
  when the assistant is off or the kind isn't accepted.

### Changes agreed with the designs (2026-12-25)

The owner approved the four 20a designs, the starting figures and the four choices marked
to confirm above, with these fixes:

- **Drafts have no number**, so a warning names them: "Draft payment to Bello Foods Ltd,
  ₦1,250,000.00".
- **Explain starts as a button.** Nothing goes to the provider until someone presses it.
- **On a warning about the viewer's own entry**, a note replaces the decision, saying
  someone else must decide it.
- **A decided warning** shows who decided it, when and why, with *Reopen*.
- **Record numbers** use the normal font, and a notice on a record has its heading on its
  own line.

## Consequences

- A new module, `app/modules/checks`. It reads other modules only through their
  `service.py`, and pages ask `checks/service.py` for a record's warnings.
- Checks are off until someone allowed to turns them on.
- Rules miss what they weren't written for. That's the price of results that repeat and
  can be explained.
- Warn only means a changed bank account can still be paid. The alert at once and the
  notice on the payment are the protection; holding payments can be added later.
