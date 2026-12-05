# 0037: Point of sale

Status: proposed (Phase 15), decisions confirmed 2026-12-05

## Context

Shops and restaurants need to sell over the counter, not only by invoice. Finance already
has customers, VAT rates, bank accounts, period locks and a stock link that takes stock
out at cost (ADR 0024, 0026, 0029). Inventory keeps stock per warehouse and never lets it
go negative (ADR 0028).

A sibling project, a restaurant customer-chat bot, will be connected after the POS. It
will read the menu, availability, branches, opening hours and delivery zones, and send
orders in.

The product owner settled the rules on 2026-12-05:

- **Businesses:** retail and restaurant, in one POS.
- **Restaurant features:** a menu with modifiers, tables and dine-in, kitchen tickets,
  and takeaway and delivery.
- **Devices:** a web till on a tablet or PC. Not in the Expo app.
- **Offline:** the till keeps selling for up to 24 hours (editable) without the server.
  This covers cash and recorded card or transfer sales; refunds aren't allowed offline.
- **Tenders:** cash, card on a POS terminal and bank transfer, with split payment.
  - Card and transfer are recorded with their reference, not integrated with a provider.
  - Delivery platforms (Chowdeck, Glovo and so on) pay through a platform tender.
  - The bot can report an order paid online.
- **Shifts:**
  - Each till shift belongs to one cashier and starts with a float.
  - At close the cashier counts blind, without seeing the expected cash.
  - A supervisor approves any over or short before it posts.
  - No cash drops, pay-ins or pay-outs during a shift.
- **Supervisor approval:** a supervisor's PIN, entered on the till, approves:
  - every discount and price override;
  - removing a line already sent to the kitchen;
  - voiding a sale;
  - refunds and returns.

  Loyalty redemption needs no PIN.
- **Customers:** walk-in by default. A cashier can pick a named customer or quickly add
  one. No selling on account at the till.
- **Receipts:** printed on thermal paper (80 mm, or 58 mm), as a PDF, by email and by SMS.
  The SMS provider is chosen later.
- **VAT:** till prices include VAT.
- **Charges:** a service charge and the state consumption tax, each a branch setting,
  added on top of the bill.
- **Books:** one summary journal per shift.
- **Stock:**
  - Each till sells from its own warehouse, and stock never goes below zero.
  - Menu items can have recipes. A recipe item that is short still sells, and the
    shortfall is listed for inventory to resolve. A short retail item is refused.
- **Extras:** barcodes, several branches, and loyalty points earned on spend and
  redeemed as a discount.
- **Branch access:** staff work the tills of the branch on their HR record. POS Managers
  can work at any branch.
- **Tips:** none.
- **Delivery:** done by third-party platforms. Branches keep delivery zones with fees so
  the bot can quote delivery.
- **Bot orders:**
  - They arrive in a queue at the branch, where staff accept or reject them.
  - They're paid on collection, by a transfer staff confirm, or online as the bot
    reports.
  - The bot reads and sends orders through `/api/v1` in this phase.

## Decisions

### Module and boundaries

The work goes in `app/modules/pos`. POS uses finance only through `finance.service`:

- VAT rates;
- customers, and a new narrow quick-add;
- accounts;
- periods;
- `post_document_journal`;
- the stock link.

POS never imports inventory. The stock link gains one read, `on_hand(item, warehouse)`,
which inventory implements. Stock moves are tagged with source `pos_order` (and
`pos_shortfall`) and kinds `sale` and `sale_return`. Journals use a new source, `pos`.
Like the other document sources, `pos` journals are never reversed from the Journals
screen.

### Branches, tills and tenders

- **Branches** come from Organisation. Each branch has POS settings:
  - whether it is a restaurant, which turns on tables, the kitchen and order types;
  - its cash-at-till account;
  - its service charge and consumption tax;
  - its weekly opening hours and closed dates;
  - its delivery zones.
- **Tills (registers)** belong to a branch and sell from one warehouse. Each has a code,
  a name, a receipt width (80 or 58 mm) and an optional cost centre.
- **Tenders** each have:
  - a kind: cash, card, transfer, platform or online;
  - the ledger account they post to;
  - whether they're allowed offline.

  Only cash gives change. Defaults:

  | Tender | Account |
  |---|---|
  | Cash | The branch's cash-at-till account |
  | Card | 1330 Card settlements receivable |
  | Transfer | A chosen bank account |
  | Platform (one per platform) | 1340 Due from delivery platforms |
  | Online (paid through the bot) | 1350 Online payments clearing |

- **Clearing what tenders post:**
  - Till cash is banked with Finance → Transfers. 1030 Cash at tills is set up as a
    bank account with no bank details, so transfers can use it.
  - Card, platform and online clearing accounts are cleared when the money reaches the
    bank, through statement entries and bank rules.
  - Platform commission is journalled by Finance for now.

### Catalogue

- **Products** are what the till sells, separate from inventory items. Each has a code,
  name, section, income account, VAT code (standard, zero-rated or exempt), a
  VAT-inclusive price and an optional photo. A product is one of three kinds:
  - **stock**: one inventory item, taken out at cost;
  - **recipe**: a menu item whose ingredients are inventory items with quantities;
  - **service**: no stock.
- **Barcodes:** a product can have several barcodes, each unique. Scanners type into the
  till's search box and end with Enter.
- **Branch prices:** a branch can override a product's price and mark it unavailable
  ("86'd").
- **What the bot sees as available:** a product marked unavailable isn't. A stock
  product with nothing on hand at the branch's till warehouses isn't either. A recipe
  item counts as available unless marked otherwise.
- **Modifier groups** have a name and a minimum and maximum number of choices. Each
  modifier has a VAT-inclusive price change. It can add ingredients to the recipe
  (for example, extra cheese). Removals such as "no onions" are notes, with no stock
  effect.
- **Kitchen stations** (for example Kitchen and Bar) are shared by every branch, as
  products are, and each branch's kitchen screen shows its own tickets for them. A
  product routes its lines to a station. (Amended in 15d: stations were first planned
  per branch, routed by section or product.)
- **Tables** belong to a branch, with an area and seats.
- **Discount presets** are a percentage or an amount, on a line or the whole sale. They
  still need a supervisor's PIN.

### Selling

- **Shifts.**
  - A cashier opens a shift on a till with a float. A till has one open shift, and a
    cashier has one.
  - Only the shift's cashier takes payments on that till.
  - Waiters (`pos.order.take`) open tables and tabs and send rounds to the kitchen from
    any device at their branch, without a shift.
  - Open tabs belong to the branch, not a shift, so they carry over shift changes.
- **Order types:**
  - counter (retail);
  - dine-in, with a table and covers;
  - takeaway;
  - delivery, with a zone fee;
  - platform.
- **Display number:** each order gets one per branch per day (#1, #2…) for the kitchen
  and collection.
- **Sale number:** a completed sale gets a gap-free `POS-000001` number.
- **Pricing.** Each line's VAT is worked back out of its price after discounts, at
  finance's rate on the sale date: VAT = gross × rate ÷ (100 + rate). Zero-rated and
  exempt lines carry no VAT. Then, from the branch settings, in this order:
  - the service charge, default 10%, dine-in only, VAT standard-rated and included in
    the charge (all to confirm);
  - consumption tax, default 5%, off until switched on per branch, on dine-in,
    takeaway and delivery (to confirm).

  Both are worked out on the goods total after discounts, including VAT and excluding
  the other charge. A delivery order adds its zone's fee.
- **Customers.** Walk-in unless the cashier picks a finance customer. A cashier can
  quick-add one with a name and a phone or email. This is a new finance function, audited,
  that needs only `pos.sale.create`.
- **Payment.**
  - Any mix of tenders that covers the total.
  - Card and transfer take a reference.
  - Change comes only from cash.
  - On full payment the sale completes. Stock is taken out then, from the till's
    warehouse, and the receipt is offered.
- **Stock at payment.**
  - **Stock products:** taken out through the stock link, earliest-expiring lot first.
    If there isn't enough, the payment is refused, saying what is short.
  - **Recipe products (with their modifiers' ingredients):** each ingredient is taken
    out. What isn't on hand is taken as far as it goes, and the rest is recorded as a
    **shortfall**.
  - **Voids:** a voided order moves no stock. Wasted food is recorded by an inventory
    adjustment.
- **Receipts** show:
  - the organisation, its address and TIN;
  - the branch and till, the cashier, and the sale number and time;
  - the lines with modifiers, discounts and the approver;
  - VAT, the charges, the tenders and change;
  - loyalty points;
  - a footer text, which is a setting.

  The till prints them through the browser at 80 or 58 mm. They also come as a PDF,
  by email through the mail outbox, and by SMS (see below).

### Supervisor approval

- **The PIN.** Anyone with `pos.till.supervise` sets a 4- to 6-digit POS PIN on their own POS
  page while signed in. It is hashed with argon2, like passwords.
- **Approving at the till.** The supervisor picks their name on the till and enters the
  PIN. They must:
  - not be the cashier or waiter asking;
  - work at the branch, or be a POS Manager.
- **Wrong PINs.** Five wrong tries lock that PIN for 15 minutes (to confirm). Every
  attempt is audited.
- **What needs a PIN:**
  - every discount and price override;
  - removing a line already sent to the kitchen;
  - voiding an order with sent lines;
  - refunds.

  A cashier removes unsent lines freely.
- **Recording approvals:** each one records who asked, who approved, what it was and
  the amount. A reason is required for voids and refunds.
- **Refunds and returns:**
  - They are against a completed sale, a whole sale or chosen lines.
  - Money goes back by the original tenders. A refund can't come to more than was paid
    and not yet refunded.
  - Stock products go back to stock at the cost they went out at, unless the supervisor
    marks them as not returned (for example, damaged).
  - Recipe items never go back to stock.
  - Loyalty points earned are taken back.
  - A refund needs an open shift. It posts with that shift's journal.

### Shifts close and post

1. **Count.** The cashier counts cash by denomination (₦1,000 down to coins) without
   seeing the expected figure.
2. **Expected cash** is float + cash taken − change given − cash refunded.
3. **No variance:** the shift posts on submission.
4. **A variance:** a supervisor (not the cashier) approves it with a note, or returns
   it for a recount, which can happen once.
5. **Posting.** Approval posts one journal (source `pos`) dated the day the shift opened,
   which must be in an open month. It contains:
   - **Debits:** each tender's account with its takings less refunds (cash at the
     counted amount); cost of sales by item category.
   - **Credits:** income by product account (and the till's cost centre), net of VAT
     and after discounts; VAT output (2200); service charge income; consumption tax
     payable; delivery fee income; inventory at cost.
   - **The cash difference:** cash over or short (6920).
   - **Refunds in the shift:** reverse the same accounts.

   The stock moves of the shift's sales are tied to the journal. Between a sale and its
   shift's posting, the stock ledger is ahead of the general ledger.

### Short stock

- **Where shortfalls come from:** recipe sales, and offline sales that arrive short.
  Both are listed on the short-stock page.
- **Resolving one:** someone with `pos.shortfall.resolve` either:
  - takes it out once stock is there (it posts its own journal, source `pos`: debit
    cost of sales, credit inventory, in an open month); or
  - dismisses it with a reason.

### Loyalty

- **Earning:** named customers earn points on what they pay for goods after discounts,
  excluding the service charge, consumption tax and delivery fee. They earn 1 point per
  ₦100 (to confirm).
- **Redeeming:** points redeem as a discount on the goods, at ₦1 a point (to confirm),
  in whole points, up to the goods total. No PIN is needed.
- **Expiry:** points expire 12 months after they're earned (to confirm), oldest first.
  Loyalty can be switched off.
- **The books:** redemptions are discounts, so nothing is booked until then. A points
  ledger keeps each earning, redemption, reversal and expiry.

### Restaurant

- **Tables.** The floor shows each table as free, open (with its tab, covers and time) or
  bill printed.
- **Sending to the kitchen.** Sending a tab's new lines makes one ticket per station.
- **The kitchen screen** (`pos.kitchen.use`) shows a station's tickets as new, then
  preparing, then ready, then done. It refreshes every few seconds. Waiters and the
  cashier see when an order is ready.
- **Printing.** A station can also print each new ticket automatically. This needs the
  station's browser set to kiosk printing.

### Offline selling

- **What's kept on the till:**
  - The till page and a snapshot of its catalogue are cached by a service worker:
    prices, barcodes, VAT rate, the tenders allowed offline and the receipt details.
  - Without the server, sales are queued in the browser (IndexedDB). Each has an id
    the till chooses, the till's time, its shift, lines and payments. The receipt shows
    a till reference instead of the `POS-` number.
- **What works offline:**
  - counter and takeaway sales only;
  - walk-in customers only;
  - tenders marked allowed offline (cash, card and transfer by default).

  Not offline: discounts, price overrides, voids of sent lines, refunds, opening or
  closing a shift, the kitchen screen and bot orders.
- **Syncing.** Back online, the queue is sent. A resend returns the same sale. A sale
  takes the prices the till charged, its VAT is worked out on the server at the rate on
  its date, and any difference from the current price is flagged.
- **Short stock.** A sale that arrives short completes, and the shortfall is listed.
- **Late sales.** A sale older than the limit (24 hours, 1 to 72, to confirm) is held as
  a late offline sale. A POS Manager accepts it with a reason or rejects it.
- **Shifts.** A till won't close its shift while its queue holds sales. A sale whose
  shift has already posted joins the till's next shift, marked late.
- **Signing in again.** If the session expired, the queue waits for sign-in.
- **Built in 15e:** a sale that doesn't add up when it arrives (payments short of the
  total, a tender not allowed offline) is held with the late ones for the POS Manager,
  rather than staying in the till's queue.

### Delivery, platforms and the bot

- **Delivery zones** belong to a branch. Each has a name, the areas it covers (text), a
  fee and a minimum order.
- **The bot's API.** The bot calls `/api/v1/pos/…` with an API key (the existing
  `api_keys`, limited to a subset of permissions). The key belongs to a service user
  with the Restaurant bot role. It can:
  - list branches with opening hours, closed dates and whether each is open now;
  - read a branch's menu with sections, products, prices, modifiers and availability;
  - read a branch's delivery zones;
  - send an order;
  - read an order's status.
- **Sending an order.**
  - **What it carries:** an id for idempotency, the customer's name and phone,
    takeaway or delivery (with the zone and address), lines with modifiers, and how
    it's paid.
  - **Payment:** pay on collection, a transfer pending, or paid online with the
    provider's reference.
  - **When it's refused:** outside opening hours, or for unavailable products.
  - **The customer:** the order links to a finance customer only if one already has
    that phone. The bot never creates customers.
- **The incoming queue.** Bot orders wait in the branch's incoming queue. A cashier on
  an open shift accepts or rejects them, rejecting with a reason the bot can read.
  - **Paying:** accepting a transfer-pending order needs the transfer confirmed with a
    reference. A paid-online order records the online tender in the accepting
    cashier's shift.
  - **Kitchen:** accepted orders go to the kitchen.
- **The order's status for the bot:** incoming, accepted or rejected, preparing,
  ready, completed or cancelled.
- **Decided before 15f (2026-12-05):**
  - The delivery fee is standard-rated with VAT inside it, like the service charge
    (confirm).
  - Pay on collection is for takeaway only. A delivery order is paid by a confirmed
    transfer or online before it's accepted.
  - An order below its zone's minimum is refused, by the bot's API and at the till.
  - A POS Manager sets up the bot under POS Setup: a "Restaurant bot" service account
    with no password, which can't sign in, holding the Restaurant bot role, and its API
    key, shown once and revocable.

### SMS

A new SMS outbox, `app/sms`, works like the mail outbox (ADR 0012).

- **Sending:** queued in the transaction and sent by the worker through a pluggable
  sender.
- **Until a provider is chosen:** the sender only logs. Termii and Africa's Talking are
  the likely providers.
- **Receipt texts:** a short summary (business, number, total, date) with no link.

### Permissions

| Permission | Who has it |
|---|---|
| `pos.sale.create` Sell at the till: shifts, sales, payments, receipts, quick-add customers, bot orders | Cashiers, POS Supervisors, POS Managers |
| `pos.order.take` Take orders: tables, tabs, sending to the kitchen | Waiters, Cashiers, POS Supervisors, POS Managers |
| `pos.till.supervise` Approve with a PIN at the till; approve shift counts | POS Supervisors, POS Managers |
| `pos.kitchen.use` Use the kitchen screen | Kitchen staff, POS Managers |
| `pos.catalogue.manage` Products, prices, barcodes, modifiers, recipes, discounts, tables, stations, zones, hours | POS Managers |
| `pos.settings.manage` Tills, tenders and accounts, charges, loyalty, offline limits, receipt text; any branch; late offline sales | POS Managers |
| `pos.report.read` Sales, shifts, approvals and reports | POS Supervisors (their branch), POS Managers, Finance Managers, Directors, Auditors |
| `pos.shortfall.resolve` Resolve short stock | Inventory Managers, POS Managers |
| `pos.api.read`, `pos.api.order` The bot's menu reads and orders | Restaurant bot |

- **Scope:** all are organisation-scoped grants. The branch limit comes from the
  person's HR branch, checked in the services. Anyone with `pos.settings.manage` works at
  any branch.
- **Separation of duties:** a supervisor never approves their own sale, refund or shift
  count. Shift approval is declared in `policies.py`.
- **New role templates:** Cashier, Waiter, POS Supervisor, POS Manager, Kitchen Staff,
  Restaurant Bot.
- **Who reads which branch (15b):** supervisors read their own branch; readers who
  don't supervise tills (Finance Managers, Directors, Auditors) read every branch.

### Defaults (confirm before go-live)

- **New accounts:**

  | Code | Account |
  |---|---|
  | 1030 | Cash at tills (cash) |
  | 1330 | Card settlements receivable |
  | 1340 | Due from delivery platforms |
  | 1350 | Online payments clearing |
  | 2230 | Consumption tax payable |
  | 4300 | Service charge income |
  | 4310 | Delivery fee income |
  | 6920 | Cash over and short |

- **Charges:** service charge 10% on dine-in; consumption tax 5%, off per branch.
- **Loyalty:** on; 1 point per ₦100; ₦1 a point; 12 months.
- **Offline:** limit 24 hours, 1 to 72.
- **PIN:** 5 tries, then a 15-minute lock.
- **Denominations:** ₦1,000, ₦500, ₦200, ₦100, ₦50, ₦20, ₦10 and ₦5 notes, and coins.
- **Receipts:** 80 mm by default.

## Stages

Each stage is designed in Stitch first, then built and tested, and committed after
approval.

| Stage | What it builds |
|---|---|
| **15a** Setup and catalogue | Permissions and role templates; POS settings and the new accounts; branch POS settings (cash account, opening hours, closed dates); tills; tenders; sections; products (stock and service), branch prices and availability, barcodes; discount presets; supervisor PINs; the quick-add customer function; the stock link's `on_hand`. |
| **15b** Selling | Opening a shift; the till (sections grid, search and scan, cart, customer); VAT-inclusive pricing; split payment and change; stock out at payment; receipts (print, PDF, email); sales list and sale page; blind count, supervisor approval and the shift journal. |
| **15c** Supervisor controls, loyalty, SMS | The PIN dialog; discounts and price overrides; voids; refunds and returns; the approvals log; loyalty earning, redemption and expiry (daily task); the SMS outbox and SMS receipts. |
| **15d** Restaurant | Order types, tables, the floor and tabs; modifier groups; recipes; kitchen stations, the kitchen screen and ticket printing; service charge and consumption tax; shortfalls and the short-stock page. |
| **15e** Offline selling | Service worker and cached catalogue, the IndexedDB queue, sync, the limits, and late offline sales. |
| **15f** Delivery, platforms and the bot | Delivery zones; platform and online tenders; the incoming queue; `/api/v1/pos` for the bot; the Restaurant bot role. |
| **15g** Reports | POS home with today's figures; sales by day, branch, till, cashier, product, section, tender and order type; discounts, voids and refunds with approvers; VAT and consumption tax; shift history and variances; CSV. |

## Consequences

- **Finance:**
  - new accounts;
  - the `pos` journal source;
  - a quick-add customer function;
  - 1030 as a bank account for transfers.

  Statements and the tax returns pick up POS VAT and consumption tax from the ledger as
  they do now (consumption tax is a payable to remit, not a return type yet).
- **Inventory:**
  - the stock link gains `on_hand`;
  - stock moves accept the `pos_order` and `pos_shortfall` sources.

  Stock is still never negative.
- **Stock and the ledger:** between a sale and its shift's approval, inventory's
  valuation is ahead of the general ledger by that shift's cost of sales.
- **The till's browser:** the till relies on its storage. Clearing the browser data
  while sales are queued loses them, and the till warns about this.
- **Not built now:**
  - payment terminals and gateways;
  - tips;
  - cash drops and pay-outs;
  - selling on account at the till;
  - the POS in the Expo app;
  - our own delivery riders;
  - splitting one bill into separate checks;
  - customer-facing displays.
