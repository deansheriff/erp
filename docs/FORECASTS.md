# Forecasts

Phase 20b (ADR 0043). Permissions are in `docs/PERMISSIONS.md`.

Forecasts look ahead with fixed sums from the ERP's own records, so the same records always
give the same answer. They change nothing. Every figure below is a starting point, set in
**Checks → Settings**, and is **to confirm** with an accountant before anyone relies on it.

The pages always work. The *warnings* about them come only when Checks are on
(`docs/CHECKS.md`).

## Reorder (Inventory → Reorder)

Each item, in each warehouse, that won't last until more can arrive.

- **Used a day** is what was sold and issued, less returns, plus what went to other
  warehouses, averaged over the last 90 days (or since its first movement). It needs 14
  days of history.
- **Delivery takes** the average of the item's last five orders, or 14 days.
- **It's listed** when what's in stock and on order won't last the delivery time and 7
  spare days, or is at or below the reorder level.
- **High** when it runs out before an order placed today would arrive.
- **Order** covers the delivery time, the 7 spare days and 30 more, less what's in stock
  and on order. It's never below the item's reorder quantity.
- **Estimated cost** uses the last order's price, or the average cost in stock.

*Start a requisition* makes a **draft** purchase requisition of the ticked items, for you to
check and submit in the usual way. You need a staff record and permission to raise
requisitions. An item already asked for says so and starts unticked.

An item whose last restock was a transfer shows *Transfer from* that warehouse instead, so
the same need isn't bought twice. The daily low-stock email is unchanged.

## Cash forecast (Finance → Cash forecast)

Thirteen weeks from this Monday, starting with today's cash and bank balances. Opening a
week shows what's behind its figures.

| Line | What it holds | When |
|---|---|---|
| Customers | unpaid invoices | the due date plus how late they usually pay |
| Till sales, estimate | the average of the last 8 full weeks | each week |
| Suppliers | unpaid posted bills | the due date |
| Orders not billed yet | approved purchase orders, VAT included | delivery, plus the supplier's terms |
| Restocking the tills, estimate | the cost of what the tills sell, less stock already on order that week | each week |
| Payroll | the last approved run's net pay; its deductions and contributions | the usual pay day; the 10th of the next month |
| Expense claims | approved and not yet paid | next week |
| Tax | VAT and WHT not yet marked paid | the return's due day |
| Recurring journals | those with a cash or bank line | their next dates |

- **Anything past its day** counts in this week.
- **Invoices more than 90 days late** are left out, and the page says how much that is.
- **Include till sales** turns both till lines off for a look without them. The warning
  always counts them.
- **The notice** is amber below the lowest balance you want to keep and red below zero. No
  lowest balance is set to start with.
- **Not known to the ERP:** loans, owners' money, and deductions paid late. Payroll doesn't
  record when deductions are paid, so once their day passes they're taken as paid.

## Customer credit (Finance → Customer credit)

- **Usually pays** is the average lateness of the invoices they paid in the last 12 months.
  Below three, the average of all customers is used and labelled.
- **Suggested limit** is the average monthly invoicing over 6 months, times the payment
  terms in months (at least one), times 1.5, rounded down to ₦10,000. It's halved for
  customers usually more than 14 days late, and needs three paid invoices.
- **A limit never blocks anything.** A draft invoice that would go over it says so before
  it's issued. Limits are changed by hand only, and each change is audited.
- **Till sales** aren't on account, so they don't count.

## Projects

An active project's page shows where it's heading, to people who see its figures.

- **Cost** is what it has cost so far divided by its progress: the share of its tasks that
  are done, or of its time that has passed when it has no tasks.
- **Finish** is the pace so far carried on. It needs tasks.
- Nothing is forecast until a tenth is done.

## Who sees what

| Page | Roles to start with |
|---|---|
| Reorder | Inventory Manager, Procurement Officer |
| Cash forecast (includes payroll totals) | Finance Manager |
| Customer credit, and setting limits | Finance Manager |
| A customer's credit card, and the notice on an invoice | anyone who can open that page |

Organisation Administrators have all of it, and Auditors can read Reorder and the cash
forecast.
