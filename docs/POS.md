# Point of sale

Phase 15 (ADR 0037): one POS for shops and restaurants, sold from a web till on a tablet
or PC. It is built in stages, 15a to 15g. Permissions are in `docs/PERMISSIONS.md`, and
the screens in `docs/SCREENS.md`.

## Stages

| Stage | What it builds | State |
|---|---|---|
| 15a | Setup and catalogue | Built |
| 15b | Selling: shifts, the till, payments, receipts, the shift journal | Built |
| 15c | Supervisor approvals, discounts, voids, refunds, loyalty, SMS | Built |
| 15d | Restaurant: tables, modifiers, recipes, the kitchen, charges, short stock | Built |
| 15e | Offline selling | Built |
| 15f | Delivery zones, platforms and the bot's API | Built |
| 15g | Reports | Built |

## Tables

| Table | What it holds |
|---|---|
| `pos_settings` | One row: the service charge, consumption tax, delivery fee and cash over-and-short accounts; the receipt footer; the PIN lock. |
| `pos_branch_settings` | Per branch: restaurant or not, the cash-at-till account, the service charge and consumption tax (on or off, %, which order types). |
| `pos_opening_hours`, `pos_closed_dates` | A branch's weekly hours (a day with no row is closed) and the dates it's closed. |
| `pos_registers` | Tills: code, name, branch, the warehouse it sells from, an optional cost centre, receipt width (80 or 58 mm). |
| `pos_tenders` | Ways to pay: kind (cash, card, transfer, platform, online), the account it posts to (none for cash), allowed offline. |
| `pos_sections` | Groups of products on the till and the menu. |
| `pos_products` | What the tills sell: code (`PRD-00001` unless given), kind (stock, recipe or service), the inventory item, income account, VAT code, a VAT-inclusive price and the kitchen station. |
| `pos_barcodes` | A product's barcodes, each unique. |
| `pos_branch_prices` | A branch's own price for a product, and whether it sells it now. A branch at the defaults has no row. |
| `pos_discounts` | Discount presets: a percentage or an amount, on a line or the whole sale. |
| `pos_pins` | Supervisors' PINs (argon2), failed tries and the lock. |
| `pos_shifts` | A cashier's shift on a till: the day it opened, the float, the blind count by note, expected and counted cash, one recount at most, who decided and the journal. One live shift per till and per cashier. |
| `pos_sales`, `pos_sale_lines` | Completed sales (`POS-000001`) with the till's own reference, the customer if named, totals with VAT inside, change and stock cost; their lines at the branch price with VAT worked out and the cost taken out. |
| `pos_payments` | What was tendered on each sale, with card and transfer references. |
| `pos_approvals` | Supervisors' PIN approvals (line and sale discounts, price overrides, refunds), wrong PINs, and loyalty redemptions; each granted approval is used once. |
| `pos_refunds`, `pos_refund_lines`, `pos_refund_payments` | Refunds (`RF-00001`): the lines and quantities back, their share of the money and VAT, stock back at cost, and the money by tender. |
| `pos_loyalty_entries` | Each customer's points: earnings (with what's left of them and when they expire), redemptions, take-backs and expiry. |
| `sms_outbox` | Texts waiting for, or handled by, the SMS provider. |
| `pos_stations` | Kitchen stations (Kitchen, Bar), shared by every branch. |
| `pos_tables` | A restaurant branch's tables: name, area and seats. |
| `pos_recipe_lines` | The ingredients one portion of a recipe product uses. |
| `pos_modifier_groups`, `pos_modifiers`, `pos_product_modifier_groups` | Option groups with the fewest and most choices; each choice's price and any ingredient it adds; which products offer which groups. |
| `pos_orders`, `pos_order_lines` | Tabs and kitchen orders: the table, covers, type, the day's order number, status; lines with options, notes, round, and whether they're sent or voided. |
| `pos_kitchen_tickets` | One per station per round sent: new, preparing, ready or done. |
| `pos_shortfalls` | Ingredients sold without enough on hand: open, taken out (with its journal) or dismissed. |
| `pos_delivery_zones` | A branch's delivery zones: name, areas covered, fee (VAT inside) and minimum order. |
| `pos_bot_orders` | Orders the restaurant bot sent (`BOT-00001`), with the bot's own id, the customer and phone, takeaway or delivery (zone and address), lines, how they're paid, and the cashier's decision. |
| `pos_offline_sales` | Sales a till kept offline that arrived too late, or didn't add up, as the till sent them: waiting, accepted (with the sale) or rejected, with the POS Manager's reason. |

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
- **Discount presets** are used at the till from 15c. Every discount needs a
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

  Text receipts are queued through the SMS outbox (15c).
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

## Supervision, refunds and loyalty (15c)

- **Asking a supervisor:** from the till, the cashier picks a supervisor and they type
  their PIN on the cashier's screen. The supervisor list shows those with a PIN who work
  at the branch, and never the cashier.
  - A wrong PIN is refused and logged, and five lock it for 15 minutes.
  - A PIN can't approve its owner's own request, nor at another branch, unless they're
    a POS Manager.
  - A granted approval is tied to the shift and, for a line, to its product. One sale or
    refund uses it once.
- **Discounts and price overrides:**
  - A line can get a new price (an override) and a discount, as a percentage, an amount
    or a preset.
  - The whole sale can get a discount. It comes off the lines in proportion, with the
    largest line taking the rounding.
  - VAT is worked out on what's charged after every discount. The sale and its lines keep
    the list price and the discount.
- **Loyalty:**
  - **Earning:** a named customer earns 1 point per ₦100 they pay for goods after
    discounts (to confirm).
  - **Redeeming:** points redeem as a discount at ₦1 a point (to confirm) with no PIN,
    up to their balance and the goods. Redemptions are logged.
  - **Expiry:** points expire 12 months after they're earned (to confirm), oldest
    first, in a daily task at 00:15 UTC.
  - **Settings:** POS Managers change these under Setup → Loyalty, or switch loyalty off.
- **Refunds:** from a sale's page, by someone with an open shift at the sale's branch.
  - **What comes back:** choose the quantities; each line refunds its share of what was
    charged, and the last units take what's left.
  - **Stock:** stock products go back to the till's warehouse at the cost they went
    out at, unless switched off. Recipe items never go back.
  - **Money:** it goes back by the tenders paid with, each up to what's left on it
    (cash less change). Card and transfer need a reference.
  - **Approval:** a supervisor's PIN and a reason. The lines and money are checked
    before the PIN is asked for.
  - **Points:** loyalty points the sale earned come back in proportion, as far as the
    customer still has them.
  - **Status:** the sale shows as part refunded or refunded.
  - **Voids:** a sale completes only once it's paid, so voiding a paid sale is a full
    refund. Voiding lines already sent to the kitchen comes with the restaurant (15d).
- **Refunds in the shift journal:** the shift the refund was given on reverses the
  sale. It debits income and VAT, credits each non-cash tender, and puts restocked
  stock back (debit inventory, credit cost of sales). Cash refunded comes off the
  expected cash.
- **Approvals log** (Point of sale → Approvals, `pos.report.read`):
  - **What it lists:** every discount, override, refund, loyalty redemption and wrong
    PIN, with who asked and who approved.
  - **Filters and export:** filter by sale, branch, kind and dates; download as CSV.
  - **Totals:** discounts, refunds and wrong PIN tries.
- **Text receipts:** a short text (business, number, total, time, no link) goes into the
  SMS outbox for a Nigerian mobile number (stored as +234…).
  - **Sending:** a worker sweeps the outbox every minute. Until a provider is chosen,
    texts are logged rather than sent.
  - **Seeing them:** Setup → Text messages shows the recent ones.

## The restaurant (15d)

- **Menu setup** (Products → Kitchen and modifiers, `pos.catalogue.manage`):
  - **Stations** are shared by every branch, as products are; Kitchen and Bar are
    seeded. A product with a station goes to the kitchen; one without goes straight to
    the bill.
  - **Modifier groups** have the fewest and most choices (0 makes a group optional).
    A choice adds its price (VAT included) and can add an ingredient with a quantity.
    A choice taken out of a group is switched off, so past sales keep it. Removals
    such as "no onions" are notes.
  - **Recipes:** a recipe product lists what one portion uses.
  - **Tables** are on the branch's settings once it's a restaurant.
- **The floor** (Point of sale → Floor, `pos.order.take`, the waiter's own branch):
  - each table as free, open (order number, covers, time, total, waiter) or bill
    printed;
  - the open tabs, and orders ready to serve with a Served button.
- **A tab:**
  - **Opening:** a free table, with its covers. One tab a table; each order gets a
    number for the day (#1, #2…) per branch.
  - **Adding:** tap the menu; products with options open the options dialog with a
    note for the kitchen. The same product, options and note add to the unsent line.
  - **Sending:** the new lines go to the kitchen as one ticket per station. Unsent
    lines can be changed or removed freely.
  - **The bill** prints with the goods, the charges and the total. Adding to the tab
    after that puts it back to open.
  - **Voids:** a line or order that went to the kitchen needs a reason and a
    supervisor's PIN (on the waiter's screen, never their own, at the branch). Nothing
    comes back to stock; wasted food is an inventory adjustment. Unsent orders are
    voided with a reason alone.
- **Paying a tab:** the cashier picks it from the till's Tabs button, or a cashier on
  the tab presses Pay. Its lines are locked at the till; discounts still work. Anything
  unsent goes to the kitchen with the payment, and the sale closes the tab.
- **Quick sales** at a restaurant are counter or takeaway. A quick sale with kitchen
  items gets a paid order with its number, and goes to the kitchen.
- **The kitchen screen** (Point of sale → Kitchen, `pos.kitchen.use`):
  - tickets by station as new, preparing and ready, refreshed every 5 seconds;
  - a tap moves a ticket on; a waiter marks a ready one served;
  - "Print new tickets" prints each new ticket on that device. The browser needs kiosk
    printing so the print dialog doesn't stop the kitchen.
- **Charges:** each worked out on the goods after discounts, VAT included, for the order
  types the branch chose:
  - the service charge (default 10%, dine-in), with VAT inside it at the standard rate;
  - consumption tax (default 5%, dine-in, takeaway and delivery).

  They show on the till, the bill and the receipt. Loyalty points are earned on the
  goods only. A refund returns each charge in proportion to the goods, and the last
  refund takes what's left.
- **Recipe stock:** each ingredient (the recipe's and the options') comes out of the
  till's warehouse as far as there is stock. The rest is a shortfall, and the sale
  completes. A stock product that's short still stops the sale.
- **Short stock** (Point of sale → Short stock, `pos.shortfall.resolve`, Inventory and
  POS Managers):
  - **Take out:** once the stock is there, it comes out at cost and posts its own
    journal (source `pos`): debit cost of sales, credit inventory, today, in an open
    month.
  - **Dismiss:** with a reason, moving no stock.
- **In the shift journal:** the service charge less its VAT is credited to 4300 (with
  the till's cost centre), its VAT to VAT output, and consumption tax to 2230. Each
  ingredient's cost goes to its own item's accounts. Refunds reverse them.
- **Roles:** Waiters take orders; Kitchen Staff work the kitchen screen; Cashiers and
  POS Supervisors take orders too.

## Offline selling (15e)

- **Keeping the till going:** the till registers a service worker (`/pos/sw.js`) that
  keeps its page, its catalogue and the app's files. Without the server it still opens
  and sells.
- **What works offline:** counter and takeaway sales, with options, to walk-in
  customers, paid with tenders allowed offline (cash, card and transfer by default; set
  on the Tenders tab). Not offline: named customers and points, discounts and price
  overrides, tabs, refunds, opening or closing a shift, and the kitchen screen.
- **The queue:** each offline sale is kept in the browser (IndexedDB) with the id the
  till chose, a till reference (`LAG-01-0007`, counted per till on that device), the
  till's time and shift, its lines at the prices charged, any charges, and the payments.
  The receipt prints with the till reference and "OFFLINE SALE". The status shows how
  many sales wait. Clearing the browser's data loses them.
- **Sending:** back online (and every 30 seconds), the till sends the queue in order. A
  sale sent twice returns the first answer. If the session has expired, the queue waits
  for sign-in.
- **On the server:**
  - The sale takes the prices the till charged and its time. VAT is worked out at the
    rate on the day it was sold. A line whose price differs from today's is flagged on
    the sale ("Today's price").
  - It gets its `POS-` number when it arrives.
  - Stock it took that wasn't on hand is listed on Short stock, and the sale completes.
  - Its own shift if that is still open; otherwise the till's open shift, marked late.
    With no open shift on the till, the queue waits.
- **Held for a POS Manager** (Point of sale → Late offline sales, `pos.settings.manage`):
  a sale older than the limit when it arrives (24 hours, 1 to 72, to confirm; Setup →
  Accounts), or one that doesn't add up (such as payments short of the total, or a
  tender not allowed offline). The POS Manager sees the till's and today's prices and:
  - **accepts** it with a reason: it's recorded on the till's open shift, marked late;
  - **rejects** it with a reason: nothing is recorded, and the money and stock are
    settled by hand.
- **Closing a shift:** the count waits while the till's browser still holds sales. The
  close page sends them and opens the count once they're all in.

## Delivery, platforms and the bot (15f)

- **Delivery zones** (a restaurant branch's settings, `pos.catalogue.manage`): name, the
  areas covered, a fee and a minimum order. The fee is income (4310) with VAT inside it
  at the standard rate (confirm). An order below a zone's minimum is refused, at the
  till and from the bot.
- **At the till**, a restaurant's order types are counter, takeaway, delivery and
  platform:
  - **Delivery:** a zone, the address and, optionally, the customer's name and phone.
    A phone that a finance customer already has links the sale to them; nobody is
    created. The fee shows with the charges.
  - **Platform** (Chowdeck, Glovo…): the platform's order number; the platform's tender
    (kind platform, 1340 by default; add one per platform on the Tenders tab) pays the
    whole total. Platform tenders are only for platform orders.
- **The restaurant bot** (Setup → Restaurant bot, `pos.settings.manage`):
  - **Set up** makes a "Restaurant bot" service account: no password, it can't sign
    in, and it holds only the Restaurant bot role (`pos.api.read`, `pos.api.order`).
  - **Create a new key** shows the API key once; only its hash is kept. Revoke a key
    to stop the bot using it.
- **The bot's API** (`/api/v1/pos`, `Authorization: Bearer kx_…`):
  - `GET /branches`: branches with weekly hours, closed dates ahead and whether open
    now.
  - `GET /branches/{id}/menu`: sections, products at the branch price (VAT included)
    with availability, and option groups.
  - `GET /branches/{id}/zones`: delivery zones with fee and minimum.
  - `POST /orders`: `id` (the bot's own, so a resend returns the first), `branch_id`,
    `type` (takeaway, or delivery with `zone_id` and `address`), `customer_name`,
    `phone`, `lines` (`product_id`, `quantity`, `modifiers`, `note`) and `payment`:
    `collection` (takeaway only), `transfer`, or `online` with `payment_ref`. It's
    refused when the branch is closed, a product is unavailable, or a delivery is under
    the minimum. The answer carries the quote.
  - `GET /orders/{id}`: incoming, accepted, rejected (with the reason), preparing,
    ready, completed or cancelled.
- **The incoming queue** (the till's Incoming button; the cashier on the till's open
  shift):
  - **Accept** sends the order to the kitchen, priced at today's prices.
    - A transfer is confirmed with its reference and recorded as a Bank transfer on
      the shift.
    - Paid online records the Online payment tender (1350) with the bot's reference.
    - Pay on collection becomes an open order under the customer's name in the till's
      Tabs, paid when they collect.
  - **Reject** needs a reason, which the bot reads and tells the customer.
  - **Transfer receipts (ADR 0038, 16c):** an order the chat bot took by transfer comes
    with the customer's receipt (file purpose *Transfer receipt*), shown beside the
    reference field once it's been scanned.
- **In the shift journal and refunds:** the delivery fee less its VAT is credited to
  4310 (with the till's cost centre) and its VAT to VAT output; a refund returns the
  fee in proportion, and the last refund takes what's left.

## Reports (15g)

Point of sale → Today and Reports, with `pos.report.read`. Supervisors see their own
branch; Finance Managers, Directors, Auditors and POS Managers see every branch.

- **Today:** net sales against the same day last week, the number of sales and the
  average, refunds, discounts and the day's cash difference; sales by hour; each
  branch's sales, open shifts and counts waiting; the top five products; takings by
  tender; and what needs attention (counts to approve, late offline sales, open
  shortfalls, incoming bot orders).
- **Reports → Sales:** a period (or Today, This week, This month, Last month), a branch
  and a till, grouped by day, branch, till, cashier, product, section, tender or order
  type. Each row has sales, quantity, gross (VAT included, before discounts),
  discounts, refunds, net sales, VAT, cost and margin. Sales count on the day they
  were sold, and their refunds come off them. By tender shows what each took (cash
  less change) less what went back by it.
- **Reports → Tax:** by branch, goods and their VAT, the service charge and its VAT,
  consumption tax, delivery fees and their VAT, and VAT refunded, with VAT output and
  consumption tax payable for the period. It counts every shift, posted or not; the
  ledger has only posted ones.
- **Reports → Shifts:** each shift's till, cashier, day, times, sales, takings, expected
  and counted cash and difference, status and who decided, with totals over and short.
- **Reports → Approvals** is the approvals log.
- **CSV:** each report downloads as a CSV of what's on screen.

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

- **Tenders:** Cash; Card to 1330; Bank transfer to 1010, all allowed offline; Online
  payment to 1350 (for the bot), not offline.
- **Loyalty:** on; 1 point per ₦100 spent on goods; ₦1 a point; points expire after 12
  months.
- **Charges:** service charge 10% on dine-in, off until switched on per branch;
  consumption tax 5% on dine-in, takeaway and delivery, off until switched on.
- **PIN lock:** 5 wrong tries, then 15 minutes.
- **Offline sales:** held for a POS Manager after 24 hours.
- **Delivery fee:** VAT inside it at the standard rate.

## Screens

Point of sale → Products (with Sections), Kitchen and modifiers, a product's form,
Setup (Tills, Tenders, Branches, Discounts, Accounts, Loyalty, Text messages), a
branch's settings, My supervisor PIN, Tills and shifts, the till, Sales, Approvals, the
Floor, a tab and its bill, the Kitchen, Short stock, Late offline sales, the till's
Incoming orders, Setup → Restaurant bot, Today, and Reports.
