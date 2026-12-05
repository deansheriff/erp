# Point of sale

Phase 15 (ADR 0037): one POS for shops and restaurants, sold from a web till on a tablet
or PC. It is built in stages, 15a to 15g. Permissions are in `docs/PERMISSIONS.md`, and
the screens in `docs/SCREENS.md`.

## Stages

| Stage | What it builds | State |
|---|---|---|
| 15a | Setup and catalogue | Built |
| 15b | Selling: shifts, the till, payments, receipts, the shift journal | Planned |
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

## Branch access

Staff work the tills of the branch on their HR record. Anyone with `pos.settings.manage`
works at any branch. This is checked when selling starts (15b).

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
