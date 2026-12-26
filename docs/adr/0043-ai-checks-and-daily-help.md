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

## 20b: the forecasts (approved 2026-12-25)

### Agreed with the owner (2026-12-25)

1. **Reorders:** ticking suggested items and pressing one button makes a draft purchase
   requisition. It's checked, submitted and approved in the usual way (ADR 0030).
2. **Till sales** are in the cash forecast on their own line, labelled as an estimate, with
   a switch to leave them out.
3. **Credit limits:** finance accepts the suggestion or types a limit. An invoice that
   takes the customer over it shows a warning and can still be issued.
4. **A project's progress** is the share of its tasks that are done. With no tasks, it's
   the share of its time that has passed.

As with 20a, the rules work everything out and AI only explains a warning when asked.
Every number below is an editable setting and is **to confirm**.

### Stock

For each item in each warehouse:

- **Daily use** is what was sold and issued, less returns, plus what was transferred out,
  averaged over the last 90 days. With less than 14 days of history there's no forecast.
- **Delivery time** is the item's usual days from order to receipt over its last five
  orders, or 14 days when it has none.
- **It's listed** when stock on hand and on order won't last the delivery time plus 7
  spare days, or when it's at or below its reorder level.
- **Suggested quantity** covers the delivery time, the 7 spare days and 30 more days, less
  what's on hand and on order. It's never below the item's own reorder quantity, and is
  rounded up to a whole unit.
- **Restocked by transfer:** when a warehouse's last restock was a transfer, the page
  suggests a transfer from that warehouse and the row can't go on a requisition. This stops
  the same need being bought twice.
- **High** when it runs out before an order placed today would arrive.
- The daily reorder-level email (ADR 0028) stays as it is.

### Cash

Thirteen weeks, starting with this one. It opens with the ledger balance of the cash and
bank accounts today.

| Line | What it holds | When |
|---|---|---|
| Customers | unpaid invoices | the due date plus the customer's usual days late |
| Till sales (estimate) | the weekly average of the last 8 full weeks | each week |
| Suppliers | unpaid posted bills | the due date, or this week if it has passed |
| Orders not billed yet | approved purchase orders | the expected delivery plus the supplier's terms |
| Restocking the tills (estimate) | the average weekly cost of what the tills sold, less stock orders already counted that week | each week |
| Payroll | the last run's net pay, and its deductions and contributions | the usual pay day; the 10th of the next month |
| Expense claims | approved and not yet paid | next week |
| Tax | VAT and WHT owed for months not yet paid | the return's due day |
| Recurring journals | templates with a cash or bank line | their next dates |

- **Restocking** is there because counting till sales without the cost of replacing what
  they sold would make cash look better than it is. The till switch covers both lines.
- **Invoices over 90 days late** are left out and shown as *Not counted*.
- **A warning** is raised when the forecast falls below the lowest balance finance wants to
  keep (none entered means below zero). It's **High** when it falls below zero.

### Customers

- **Usual days late** comes from the invoices a customer paid in the last 12 months, with
  at least three. Below that, the average of all customers is used and it's labelled so.
- **Paying later than usual** warns when an invoice is 7 or more days later than the
  customer's usual.
- **Suggested limit** is the average monthly invoicing of the last 6 months, times the
  payment terms in months (at least one), times 1.5, rounded down to ₦10,000. It's halved
  for customers usually more than 14 days late. With fewer than three paid invoices there's
  no suggestion.
- **Over the limit** compares the unpaid balance, including the invoice, with the limit. A
  draft shows it before it's issued; a warning is recorded once it is.
- No limit means no warning. Till sales aren't on account, so they don't count.

### Projects

Active projects only.

- **Heading over budget:** cost so far divided by progress is more than 10% over budget.
  Nothing is said until progress reaches 10%.
- **Heading late:** at the pace so far it ends 7 or more days after its end date, or a
  milestone is past its date and not done. The pace needs tasks.
- The emails at 80% and 100% of budget (ADR 0031) stay as they are.

### Who sees and does what

| Permission | What it allows | Template roles (to confirm) |
|---|---|---|
| `checks.stock.review` | see and clear stock warnings; get their morning message | Inventory Manager |
| `forecasts.stock.read` | see the reorder page | Inventory Manager, Procurement Officer |
| `forecasts.cash.read` | see the cash forecast, which includes payroll totals | Finance Manager |
| `finance.credit.manage` | set credit limits | Finance Manager |

- **Starting a requisition** also needs `procurement.requisition.create`.
- **Cash and customer warnings** go to those with `checks.money.review`.
- **Project warnings** go to the project's own manager, who may decide them.

### Where it is

- *Inventory → Reorder*, *Finance → Cash forecast*, *Finance → Customer credit*, a credit
  card on the customer's page and a forecast card on the project's page.
- Their settings join Checks → Settings, grouped by area. Each check has its own switch.
- A new module, `app/modules/forecasts`, reads the others through their `service.py`.

### Changes agreed with the designs (2026-12-25)

The owner approved the five 20b designs, the rules above and the starting figures, with
these fixes:

- **Reorder** shows what's already on order, because the quantity takes it off.
- **The cash notice** is red when cash falls below zero, and amber when it's only below the
  balance to keep.
- **Customer credit:** a row being changed shows only *Save* and *Cancel*.
- **How late a customer usually pays** is in black, because it isn't a warning.
- **Check settings:** each tab shows only its own area. The morning message stays at the top.

### Decided while building

- **When they're checked:** forecasts are checked in the nightly look, and once after the
  settings are saved. Credit limits are also in the quick look, so an invoice just issued
  over one is noticed at once.
- **A decided warning returns** when things change enough: stock after a restock or when it
  turns High; cash for another first week or when it turns High; a limit for a new limit or
  invoice; a budget at each further 25% over; a late finish for a new end date, another
  overdue milestone or four more weeks.
- **Already asked for:** quantities on open requisitions and draft orders are shown and the
  row starts unticked, but they aren't taken off the suggestion, because they may be refused.
- **Project warnings** are seen by the project's manager and by people who may manage every
  project. The Checks pages are open to them for those warnings only.
- **Customers' names** aren't sent to the assistant when a warning is explained, because a
  customer can be a person.
- **Auditors** can read the reorder page and the cash forecast, like every other record.

## Consequences

- A new module, `app/modules/checks`. It reads other modules only through their
  `service.py`, and pages ask `checks/service.py` for a record's warnings.
- Checks are off until someone allowed to turns them on.
- Rules miss what they weren't written for. That's the price of results that repeat and
  can be explained.
- Warn only means a changed bank account can still be paid. The alert at once and the
  notice on the payment are the protection; holding payments can be added later.
