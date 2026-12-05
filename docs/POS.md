# Point of sale

Phase 15 (ADR 0037): one POS for shops and restaurants, sold from a web till on a tablet
or PC. It is built in stages, 15a to 15g. Permissions are in `docs/PERMISSIONS.md`, and
the screens in `docs/SCREENS.md`.

## Stages

| Stage | What it builds | State |
|---|---|---|
| 15a | Setup and catalogue | Built |
| 15b | Selling: shifts, the till, payments, receipts, the shift journal | Built |
| 15c | Supervisor approvals, discounts, voids, refunds, loyalty, SMS | Planned |
| 15d | Restaurant: tables, modifiers, recipes, the kitchen, charges, short stock | Planned |
| 15e | Offline selling | Planned |
| 15f | Delivery zones, platforms and the bot's API | Planned |
| 15g | Reports | Planned |

## Tables

| Table | What it holds |
|---|---|
| `pos_settings` | One row: the service charge, consumption tax, delivery fee and cash over-and-short accounts; the receipt footer; the PIN lock. |
| `pos_branch_settings` | Per branch: restaurant or not, the cash-at-till account, the service charge and consumption tax (on or off, %, which order types). |
| `pos_opening_hours`, `pos_closed_dates` | A branch's weekly hours (a day with no row is closed) and the dates it's closed. |
| `pos_registers` | Tills: code, name, branch, the warehouse it sells from, an optional cost centre, receipt width (80 or 58 mm). |
| `pos_tenders` | Ways to pay: kind (cash, card, transfer, platform, online), the account it posts to (none for cash), allowed offline. |
| `pos_sections` | Groups of products on the till and the menu. |
| `pos_products` | What the tills sell: code (`PRD-00001` unless given), kind (stock or service; recipes come in 15d), the inventory item, income account, VAT code and a VAT-inclusive price. |
| `pos_barcodes` | A product's barcodes, each unique. |
| `pos_branch_prices` | A branch's own price for a product, and whether it sells it now. A branch at the defaults has no row. |
| `pos_discounts` | Discount presets: a percentage or an amount, on a line or the whole sale. |
| `pos_pins` | Supervisors' PINs (argon2), failed tries and the lock. |
| `pos_shifts` | A cashier's shift on a till: the day it opened, the float, the blind count by note, expected and counted cash, one recount at most, who decided and the journal. One live shift per till and per cashier. |
| `pos_sales`, `pos_sale_lines` | Completed sales (`POS-000001`) with the till's own reference, the customer if named, totals with VAT inside, change and stock cost; their lines at the branch price with VAT worked out and the cost taken out. |
| `pos_payments` | What was tendered on each sale, with card and transfer references. |

## Setup (15a)

- **Tills** belong to a branch and sell from one warehouse.
- **Tenders**:
  - **Defaults:** Cash, Card and Bank transfer.
  - **Where they post:** cash goes to the branch's cash-at-till account. Every other
    tender names an asset account. Card and transfer payments are recorded with their
    reference; nothing talks to a terminal or the bank.
- **Branches** come from Organisation. Each has POS settings:
  - the restaurant switch;
  - where till cash posts;
  - opening hours and closed dates;
  - the service charge and consumption tax, added on top of the bill for the order types
    chosen.

  A branch with no settings yet shows the defaults until they're saved.
- **Products**:
  - **Kind:** a stock product sells one inventory item, and the item can't be
    serial-tracked yet. A service has no stock.
  - **Barcodes:** a scanner types into the barcode box and presses Enter, which adds the
    code without submitting the form.
  - **Branches:** each branch can have its own price, or be marked unavailable.
- **Availability at a branch**, as the products list and the bot will see it:
  - **Unavailable:** the branch marked it so.
  - **Out of stock:** a stock product with nothing on hand in the warehouses of the
    branch's active tills.
  - **Available:** anything else.
- **VAT:** prices include it. VAT is worked back out at finance's rate on the day:
  VAT = price × rate ÷ (100 + rate). At 7.5%, ₦500.00 is ₦34.88 VAT and ₦465.12 net.
- **Supervisor PINs**:
  - **Setting one:** anyone with `pos.till.supervise` sets their own 4 to 6 digits. One
    digit repeated, or a run like 1234 or 4321, is refused.
  - **At the till (from 15b):** the PIN approves only for someone else. Wrong tries
    count, and the fifth locks the PIN for 15 minutes. Every wrong try and lock is
    audited.
  - **Unlocking:** setting a new PIN unlocks it.
- **Discount presets** are kept now and used from 15c. Every discount needs a
  supervisor's PIN.

## Selling (15b)

- **Opening a shift:** a cashier (`pos.sale.create`) opens a shift on a till at their
  branch with a float. A till has one live shift, and a cashier has one. The branch needs
  its POS settings first. The shift's day is the day it opens.
- **The till** is a full-screen page with no sidebar:
  - **Finding products:** search or scan (a barcode and Enter adds the product), filter
    by section, or tap a tile. Out-of-stock and unavailable products are greyed out.
  - **The cart** shows the total and the VAT inside it.
  - **The customer:** walk-in by default. The cashier can search finance's customers or
    quick-add one with a name and a phone or email. Quick-added customers get the
    default terms and no reminders.
- **Paying:** cash, card or transfer, split across several.
  - **Rules:** card and transfer need a reference. Only cash gives change, so a card or
    transfer can't take more than is left to pay.
  - **Sending the sale:** the whole paid sale goes to the server in one request, with an
    id the till chose; a resend returns the same sale.
  - **Pricing:** the server prices every line again at the branch price. Each line's VAT
    is worked out of its amount at the rate on the day.
- **Stock** leaves the till's warehouse at cost when the sale completes, earliest-
  expiring lot first. If a stock product is short, the whole sale is refused and says
  how many are on hand.
- **Receipts** show the business, address and TIN, the branch and till, the cashier,
  the number and time, the lines, the total and VAT, the tenders and change, and the
  footer. They come:
  - printed from the browser, sized to the till's paper;
  - as a narrow PDF;
  - by email through the mail outbox.

  Text receipts come in 15c.
- **Closing:** the cashier counts the drawer by note (₦1,000 down to ₦5) and coins,
  without seeing the expected cash.
  - **Expected cash** is the float, plus cash taken, less change given.
  - **No difference:** the shift posts at once. If its month is closed, it waits as
    counted until the month opens and a supervisor approves it.
  - **A difference:** the shift waits for a supervisor (`pos.till.supervise`) at the
    branch, never the cashier. The supervisor approves with a note, or returns it for
    one recount. POS Managers decide at any branch.
- **The shift journal** (source `pos`) is dated the shift's day and posts:
  - **Debits:** each non-cash tender's takings to its account; till cash at the count
    less the float to the branch's cash account; cost of sales by item category.
  - **Credits:** income by product account (with the till's cost centre), net of VAT;
    VAT output; inventory.
  - **The cash difference:** cash over or short (6920).

  The sales' stock moves point to the journal. The float is expected to be in the
  cash-at-till account already, so put it there with a transfer when you first set up.
- **Who sees what:**
  - Cashiers see their own shifts and sales.
  - With `pos.report.read`, supervisors see their branch.
  - Finance Managers, Directors, Auditors and POS Managers see every branch.

## Branch access

Staff work the tills of the branch on their HR record. Anyone with `pos.settings.manage`
works at any branch. Opening a shift and deciding one check it.

## Defaults (confirm before go-live)

- **Accounts:**

  | Code | Account | Used for |
  |---|---|---|
  | 1030 | Cash at tills | Set up as a bank account, so till cash is banked with a transfer |
  | 1330 | Card settlements receivable | Card |
  | 1340 | Due from delivery platforms | Platforms, 15f |
  | 1350 | Online payments clearing | Paid through the bot, 15f |
  | 2230 | Consumption tax payable | |
  | 4300 | Service charge income | |
  | 4310 | Delivery fee income | |
  | 6920 | Cash over and short | |

- **Tenders:** Cash; Card to 1330; Bank transfer to 1010. All are allowed offline.
- **Charges:** service charge 10% on dine-in, off until switched on per branch;
  consumption tax 5% on dine-in, takeaway and delivery, off until switched on.
- **PIN lock:** 5 wrong tries, then 15 minutes.

## Screens

Point of sale → Products (with Sections), a product's form, Setup (Tills, Tenders,
Branches, Discounts, Accounts), a branch's settings, and My supervisor PIN.
