# Changelog

All notable changes are recorded here. The project follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added — Phase 19e: customer chats in the phone app (ADR 0042)
- **Chat tab → Customers**, for staff who may read customer chats: open, pending and
  resolved chats, searched and filtered by branch, channel and who has them. The number on
  the tab adds the customers waiting for you, or for nobody yet, to your unread team chats.
- **Everything the web does except the settings:** reply under your own Chatwoot name,
  private notes, photos and files, WhatsApp templates after 24 hours, assign, resolve,
  reopen, and the customer with their orders, invoices and link.
- **Notifications open the chat they are about.** If the phone loses signal while sending,
  it says the message may have gone, so nobody sends it twice.
- **API:** `/api/v1/conversations`, with the same permissions as the web. No new
  permission and no migration.
- **A new app build is needed** on each phone, for choosing documents.

### Added — Phase 19d: the customer panel (ADR 0042)
- **Beside each chat:** the ERP customer it is with, their latest 5 orders from every
  branch, their latest 5 invoices and what they owe, and what the chat bot remembers about
  them.
- **Matching:** a WhatsApp number that belongs to one customer links by itself. On other
  channels, or when several customers match, staff choose from the suggestions, because
  website visitors type their own details.
- **Link, change, remove or add a customer** from the chat. A link holds for all of that
  contact's chats, and one you remove isn't made again by itself. All are audited.
- **Permissions:** no new ones. Everyone who can read the chat sees the orders and what
  the bot remembers; invoices need `finance.sales.read`; linking needs
  `conversations.chat.reply`. Migration 0054.

### Added — Phase 19c: WhatsApp templates (ADR 0042)
- **Write to a WhatsApp customer again after 24 hours:** where typing is locked, the reply
  box now lists WhatsApp's approved templates. Choose one, fill in its blanks, check the
  preview and send. It goes out under your own name and takes the chat over, like a reply.
- **A manager chooses the templates:** Conversations settings → Edit a WhatsApp inbox →
  WhatsApp templates. All of them start switched off, new ones too. The list comes from
  Chatwoot (Meta or Twilio) with every check.
- Templates with a photo, video or document are listed with a note to send them from
  Chatwoot.
- Migration 0053. No new permission: sending needs `conversations.chat.reply`.

### Added — Phase 19b: replying to customers from the ERP (ADR 0042)
- **Reply box** in Conversations: replies go out under your own Chatwoot name, with photos
  and files (15 MB, or 5 MB for a WhatsApp photo; to confirm), and private notes only staff
  see. The first time, it asks for your Chatwoot access token. If a message can't be sent,
  it is kept to try again.
- **A reply takes the chat over:** the chat opens, the bot stops, and it's yours if nobody
  had it. "Give back to the bot" undoes that.
- **Assign, Resolve and Reopen** from the chat. A chat can go to any colleague who may
  reply and can see it.
- **Alerts:** new messages in your chats, chats given to you, and, for everyone who may
  reply at the branch, a customer waiting with nobody assigned (once per wait).
- **Live:** an open chat and the list update by themselves without losing what you type.
- **WhatsApp after 24 hours:** replying is locked, as WhatsApp only allows approved
  templates then (19c). Undelivered messages are marked.
- **Permission:** `conversations.chat.reply` (sensitive), for the Organization
  Administrator, Conversations Manager and Chat Agent (migration 0052).

### Added — Phase 19a: customer conversations, read-only (ADR 0042)
- **Conversations** (new menu item): customer chats from Chatwoot's WhatsApp, Instagram,
  Facebook and website inboxes, with Open, Pending and Resolved tabs, search by name or
  number, and filters by branch, channel and who it's assigned to. A chat opens with its
  messages, private notes, photos and files, and a customer card. Replying stays in
  Chatwoot for now ("Open in Chatwoot").
- **By branch:** staff see their branch's chats. In an inbox shared by several branches,
  a chat belongs to the branch the customer chose with the bot; until then every branch
  of the inbox sees it, marked "Branch not chosen yet".
- **Conversations settings:** which inboxes show in the ERP and their branches (the chat
  bot's inboxes keep their branches), a Chatwoot administrator's reading token (saved
  encrypted), how many days the first copy reaches back (30, to confirm), a webhook
  address with its own secret key, and Check now.
- **The copy:** a webhook names the changed chat and the ERP reads it from Chatwoot; a
  check every 2 minutes catches anything missed. Files are fetched from Chatwoot only when
  opened, after the same branch check (migration 0051).
- **Permissions:** `conversations.chat.read`, `conversations.all_branches.read` and
  `conversations.settings.manage`, all sensitive. A new Conversations Manager role
  template; Chat Agent can read their branch's chats; Auditor reads all.

### Added — Phase 16f and 16g: one chat number for several branches (ADR 0039)
- **Branch inboxes** serve a list of branches, each with its own transfer account and
  Chatwoot team. Existing inboxes become lists of one and work as before (migration
  0050).
- **The bot asks which branch** in an inbox with several, answering general questions
  meanwhile, and remembers the choice for the customer's next chat ("Lekki again?"). The
  customer can switch until they order; a switch after an order goes to people.
- **Handoffs go to the branch's Chatwoot team,** and the note names the branch (or says
  none is chosen yet). If Chatwoot refuses the team, the note says so.
- **Playground, Analytics, the Chatwoot panel and Customers** show the branch, or that
  none is chosen yet.

### Added — phone app: logo, Android push, test builds
- **The organisation's logo on the app's sign-in screen**, from a public
  `/api/v1/organisation/logo` (PNG, JPEG or WebP; never SVG). Without one, the initials
  as before.
- **Android push through Firebase:** the app takes Firebase's `google-services.json` from
  the EAS file variable `GOOGLE_SERVICES_JSON` (kept out of the public repository).
  Notifications pop up over other apps with a sound and are sent at high priority.
- **Test builds:** `eas build --profile preview --platform android` makes an APK to
  install directly.

### Fixed
- **Phone app crashed on opening a chat with an AI agent:** the app read the agent card's
  links as `url`, where the server sends `href`.

### Added — Phase 18g: agents' tasks in the phone app
- **More → Tasks** for people who may give tasks, with how many wait for them: tasks by
  status, and how many are left this month.
- **Give a task from the phone:** choose the agent, say what it should do, and add up to
  five photos from the camera or library (PDFs are attached on the web).
- **A task on the phone:** the timeline, refreshing while the agent works; answer it,
  carry on or stop, add more, or cancel. Drafts: correct fields, fill the blanks the agent
  never sees, Confirm, Discard or Confirm all; line items are listed and edited on the
  web. Replies: edit, then copy or share.
- **Links open in the app:** a notification about a task, and a task link on an agent's
  card in Chat (cards now show in the app's chat).
- **API:** `/api/v1/agents`. Tests and docs. Works in the current app through an update;
  no new build from the store.

### Fixed
- **POS bot orders:** from midnight to 1 a.m. Lagos time, the till's list of orders
  accepted today was empty, because the day started at midnight UTC.

### Added — Phase 18f: Writing replies
- **Paste an email or message** into a task or a chat with an agent and ask for a reply.
  The agent looks at the customer's or supplier's account (balance, overdue, open
  invoices or bills, latest documents or orders; never bank details) and writes a reply.
- **On the task:** an editable reply with **Copy reply**; nothing is sent. Signed with
  your name, job title and the organisation. Every figure quoted is listed with a link to
  check it. Written in the message's language.
- **In Chat** the reply is posted as its own message with a card of figures to check.
- Migration 0049, tests and docs.

### Added — Phase 18e: Finance drafts
- **Agents draft finance records** for you to confirm: a new supplier (bank details left
  for you), a supplier bill (from details or an attached invoice PDF or photo), a
  customer invoice, and expense-claim lines.
- **Line items** on drafts: a table you can correct cell by cell, add to or trim.
- **Bills from a purchase order** take the order's received, unbilled lines; the draft
  notes any quantity or price on the invoice that differs.
- **Invoice prices** left blank are suggested from the last price to the customer (or
  else to anyone) and marked Suggested.
- **Expense lines** go on your own draft claim with their receipts; possible duplicates
  (the same receipt, or the same amount on the same day) are flagged. You submit it.
- Tests and docs.

### Fixed — feedback from the live server (2026-12-18)
- **New department** opened its drawer and, at the same time, followed the button's
  link, whose reload closed the drawer again. It's now a button like the other pages,
  and `?edit=new` opens the drawer from the server too.
- **Bins can be renamed and removed** (Inventory → Setup, each bin's "…" menu). A bin
  nothing has used is deleted; one with stock history is retired: kept for history,
  hidden from new entries, and can be reactivated ("Show retired bins"). A bin with
  stock in it can't be removed. Movements, counts and lines refuse a retired bin.
- **Sounds and pop-ups** on every page: a quick two-note "pop" for chat (direct
  messages and mentions) and a three-note chime for other notifications, also when the
  tab is in the background; a pop-up when the tab isn't in front (the browser asks once);
  the tab title counts what arrived; the bell's dot lights up at once. Several tabs play
  it once. Switches and previews are on the Inbox page, kept per browser.
  The chat socket now opens for everyone signed in; chat notices still go only to people
  who may use chat.
- **Phone navigation**: the bottom bar is Home, Approvals, New, Chat (Payslips without
  chat) and Menu. Menu (previously a missing page) opens a sheet with search, every
  module and its sections, profile, settings, the inbox and sign out. Under the top bar,
  the current module's sections scroll as tabs.
- **Attendance tests** failed once the real date passed their fixed test week (16 Nov
  2026): staff positions began "today", after the test clock. The fixture now backdates
  them, as it already did for roles.

### Added — Phase 18d: Agents in Chat
- **Message an agent in Chat**: agents are listed under "AI agents" for a direct message
  (never groups), for people who may give tasks.
- **One ongoing conversation**: a message continues the current task (an answer, more to
  do while drafts wait, the go-ahead) or, once it's done, starts a new one (counted).
  Messages sent while the agent works wait and are read before it replies.
- **Agents post in the chat for every task**, from Chat or the Tasks page: questions,
  answers with links, a summary of drafts with "Open to confirm", the go-ahead request,
  and failures. Chat messages can carry a card (title, line, links within the app).
- **The chat header** shows "AI agent", its job, what it's doing and a link to the task.
- Files sent in chat aren't read yet (the agent points to the Tasks page); agents never
  get chat's unread emails. The phone app's people list and messages include agents and
  cards.
- Migration 0048, tests and docs.

### Changed — agents suggest instead of asking
- Agents fill details you didn't give with suggestions, marked **Suggested** on the draft,
  and ask only for what they can't sensibly suggest (then all at once).
- A requisition draft can propose a new position (title, department, grade, branch,
  reports to); approving it creates the position.
- Migration 0047.

### Added — Phase 18c: Files on agents' tasks
- **Attach files** when giving a task: PDF, Word, Excel, CSV, text and JPG/PNG photos, up
  to 10 MB each and 5 a task. Needs the new "Attached documents" kind accepted.
- **The virus check comes first**; the task waits, and a blocked file stops it. Each file
  shows its state on the timeline.
- **Agents read them:** text for PDF, Word, CSV and spreadsheets (as tables); photos and
  scanned PDFs go to the model as files. All three providers (Anthropic, OpenAI, Gemini).
- **A CV** named on a new-employee draft is filed on the employee's record when confirmed.
- Files are deleted 30 days after the task ends (to confirm, editable).
- Upload forms can send several files under one field.
- Migration 0046, tests and docs.

### Added — Phase 18b: Drafts and HR records
- **Drafts:** agents draft changes; nothing is written until the person who gave the
  task confirms. Each draft opens as a form to correct; bank and statutory fields are
  blanks the agent never sees, used to confirm and never kept on the draft. Confirm,
  Discard, or Confirm all (in order, stopping at the first problem).
- **HR drafts:** a new employee, changes to someone's record, a position, onboarding, a
  requisition (sent for approval when confirmed) and a job post (saved as a draft job).
  A later draft can name an earlier one's new employee.
- Drafts expire after 14 days (to confirm, editable). Positions lookup. The timeline
  shows drafts and anything the agent wasn't allowed to do.
- Migration 0045, tests and docs.

### Added — Phase 18a: AI agents and tasks
- **Agents** (Agents → Agents): each has its own account that can't sign in, a role, a
  one-line job, instructions, and on or off. Roles with approval or administration
  permissions are refused.
- **Tasks** (Agents → Tasks): give an agent a task in plain words; it runs in the
  background and its timeline shows what it looked up (never the data), its questions,
  your answers and its answer with links. Answer, add more, carry on past the step
  limit, or cancel.
- **Only what both may do:** an agent uses a lookup only when its role and the person
  both hold the permission, and runs as the person. Every lookup is audited.
- **Lookups:** people, your leave, your expense claims, customers and suppliers with
  balances, stock levels, open jobs.
- **Data kinds** "Personal details", "HR records" and "Business records" in Assistant
  settings; pay, bank and statutory fields are never sent.
- **Limits:** 100 tasks per person a month and 25 steps per task (to confirm), with
  usage by person.
- Migration 0044, tests and docs.

### Added — Phase 17f: Employees applying, keeping data and the report
- **Employees apply** under HR → Jobs and in the app (Jobs, under More): every open
  job, internal-only ones included, with their details from their HR record, the
  screening questions, an optional CV and a note. Their line manager isn't told. They
  see a simple status and can withdraw while it's in progress.
- **Internal hires:** accepting an offer moves the employee to the new position from
  the start date; no new record or invite. HR is reminded to apply the new pay.
- **Keeping data:** a nightly task deletes applications of closed jobs after 6 months
  (12 for the talent pool). HR can erase a candidate on request; their files, notes,
  interviews, offers, inbox notes and emails go, and only an anonymous count stays.
- **The recruitment report:** applications, hires, time to hire and offers accepted
  for a period, by job and source, with CSV.
- The app API `/api/v1/recruitment`. Migration 0043, tests and docs.

### Added — Phase 17e: Offers and hiring
- **Offers** drafted from the candidate's page: the position (the job's, or a vacant
  one), start date, monthly gross salary, probation, the work email for their account,
  how long it's open, and extra terms. One at a time per candidate.
- **Approval** by an HR Manager who didn't draft it, on the offer's page or in the
  inbox (web and app), or sent back with a note.
- **The offer letter** from an editable template (to confirm), fixed when approved and
  emailed as a PDF with a private link. HR can preview it as a PDF before approval.
- **The candidate's link:** they read the letter and accept or decline. Declining marks
  them Withdrawn. Unanswered offers expire; HR can extend them.
- **Accepting makes the hire:** the employee, their position from the start date,
  onboarding, and their CV filed on their record. Problems (a taken position, no
  onboarding template) are shown on the offer, not blocking. The sign-in invite goes
  to the work email on the start date, retried daily if mail isn't set up. HR is asked
  to close the job when every opening is filled.
- Probation and the letter in Recruitment settings. Hiring, invites, position
  assignment and filing a file work as system actions when no person acts.
- Migration 0042 (with the "CV" HR document category), tests and docs.

### Added — Phase 17d: Interviews and scorecards
- **Booking interviews** from the candidate's page: date and time, length, in person,
  video or phone, a panel of employees and a message. HR or the job's hiring manager
  books.
- **Emails with a calendar file** to the candidate and the panel; changes send updates
  (taken-off panel members get a cancellation) and cancelling sends a cancelled event.
  A reminder goes the day before at 08:00 (to confirm).
- **The candidate's private link** shows the interview, offers the calendar file, and
  lets them say they can't make it; HR and the hiring manager are told.
- **The panel** sees only their interviews, with the CV and cover letter and the
  non-HR-only answers, on the interview page and a "Your interviews" card on their
  profile. Each fills in a scorecard (1 to 5 per criterion, a recommendation, notes).
  The others' scores, averages and recommendations show once they've submitted. A
  scorecard can be changed until the candidate moves on.
- A file can be linked to a second record (the CV to the interview, which only its
  panel opens). HR gives other modules people's work emails.
- Migration 0041, tests and docs.

### Added — Phase 17c: The hiring pipeline
- **A job's applicants** as a list (stage tabs, search, talent-pool filter, bulk moves,
  "new" until first opened) or a board by stage.
- **The candidate page:** contact details, the CV and cover letter, screening answers
  (HR-only ones for HR), notes, the waiting rejection email, the stage history and their
  other applications.
- **Moving between stages** up to Offer; Rejected with a reason and Withdrawn are
  statuses, so moving back makes the application active again. Every move is kept.
- **The rejection email** goes after the delay unless HR holds it, and HR can change it
  per candidate. The wording is in the settings, with {first_name}, {job} and
  {organisation}. Moving back cancels it. A task sends due emails every 15 minutes.
- **Withdrawing:** HR marks it, or the candidate uses the private link now shown on the
  confirmation page.
- **The hiring manager** sees and moves their own jobs' applicants (Self scope, through
  the Employee role), opens their CVs, and gets an inbox note for each application that
  passes screening. HR-only answers are for HR (`recruitment.applicant.salary`).
- Migration 0040, tests and docs.

### Added — Phase 17b: The careers page
- **`/careers`:** the organisation's open public jobs with filters, and "New" on jobs
  from the last week. Each job's page has its description (Markdown, made safe), the
  salary if shown, and the application form. `/careers/privacy` shows the privacy
  notice.
- **Applying without signing in:** name, email, phone, where they live, a CV (PDF or
  Word), a cover letter (typed or uploaded), the screening questions, consent to the
  privacy notice (its version recorded) and an optional talent-pool tick. The
  confirmation shows on the page with an `APP-` reference; no email is sent.
- **Knock-out answers** save the application as Rejected with the reason "Screening
  answer". The same email applying again replaces the first while it's in Applied.
- **Spam protection:** an hourly limit per address (kept as a salted hash for a day), a
  hidden trap field, and the Origin check.
- A Careers Page service account (made on first use; it can't sign in) attaches CVs. The
  upload reader takes forms with more than one file.
- "View careers page" on the jobs list; a published job's careers link opens it.
- Migration 0039, tests and docs.

### Added — Phase 17a: Recruitment setup, requisitions and jobs
- ADR 0040: recruitment and the careers page, with the rules settled on 2026-12-09 and a
  six-stage plan (17a–17f).
- **Requisitions:** a line manager raises one for a vacant or new position in their
  team; HR for any position or a standalone talent pool. An HR Manager approves or
  rejects it, in the inbox or on its page, never one they raised. Approving a new
  position creates it in the org chart, vacant. The budget is HR only.
- **Jobs:** written from an approved requisition or standalone, with location, type,
  work pattern, openings, closing date, a Markdown description ("Draft with the
  assistant" opens the job description for the position), an optional salary range,
  internal only, and scorecard criteria. Published, closed by hand or the night after
  the closing date.
- **Screening questions** (yes/no, choice, number, short text) with knock-out answers;
  HR-only questions such as expected salary.
- **Settings** (defaults to confirm): stages between Applied and Offer, rejection
  reasons and email delay, scorecard criteria, employment types, offer expiry, how long
  applications are kept, and the careers page with a versioned privacy notice.
- Permissions `recruitment.*` for HR Managers, HR Officers and line managers (Team
  scope); requisitions in the inbox's approvals and the app's approvals list ("Hiring").
- Migration 0038, tests and `docs/RECRUITMENT.md`.

### Added — Phase 15g: POS reports
- **Today:** the day's net sales against the same day last week, sales and average,
  refunds, discounts and cash difference; sales by hour; branches; top products;
  takings by tender; and what needs attention.
- **Reports:** sales grouped by day, branch, till, cashier, product, section, tender or
  order type (with refunds off, cost and margin); VAT and the charges by branch; and
  shift history with cash differences. Each downloads as CSV.
- Supervisors see their own branch; other readers see every branch.

### Added — Phase 15f: Delivery, platforms and the restaurant bot
- **Delivery zones** per restaurant branch: areas, a fee (VAT inside, to confirm) and a
  minimum order, which is enforced.
- **At the till:** delivery orders (zone, address, the customer's phone matched to an
  existing customer) and platform orders (the platform's order number, paid by its
  tender).
- **The restaurant bot:** a service account set up from POS Setup, with an API key shown
  once and revocable; a new Restaurant Bot role.
- **`/api/v1/pos`:** branches with hours, menus with availability and options, delivery
  zones, sending orders (idempotent by the bot's id) and reading their status.
- **The incoming queue** at the till: accept (a transfer with its reference, online with
  the Online payment tender, pay on collection as an open takeaway order) or reject
  with a reason the bot reads.
- The delivery fee posts to 4310 with its VAT, and refunds return it in proportion.
- An Online payment tender (1350) is seeded.

### Added — Phase 15e: Offline selling
- **The till keeps selling without the server:** a service worker keeps the till page,
  its catalogue and the app's files.
- **Offline sales:** counter and takeaway, walk-in customers, tenders allowed offline.
  Each is queued in the browser with a till reference (`LAG-01-0007`), and its receipt
  prints with that reference.
- **Sending:** back online, the queue goes in order; a resend returns the same sale. On
  the server the sale keeps the till's prices and time, VAT at the rate on its day,
  flags prices that differ from today's, and lists stock that wasn't there as short.
- **Late offline sales** (POS Managers): sales older than the limit (24 hours, a
  setting to confirm) or that don't add up wait to be accepted onto the till's open
  shift, marked late, or rejected with a reason.
- **Closing a shift** waits until the till has sent every sale it kept.
- A sale whose shift has closed joins the till's open shift, marked late.

### Added — Phase 15d: The restaurant
- **Menu setup** (Point of sale → Products → Kitchen and modifiers):
  - Kitchen stations, shared by every branch; Kitchen and Bar are seeded.
  - Modifier groups with the fewest and most choices; each choice has a price
    (VAT included) and can add an ingredient.
  - Products can be recipes: the ingredients one portion uses. Any product can have a
    station and modifier groups.
  - Tables per restaurant branch, with an area and seats, on the branch's settings.
- **The floor** (`pos.order.take`): tables by area as free, open or bill printed, open
  tabs, and orders ready to serve.
- **Tabs:** open one on a table with its covers, add rounds with options and notes, and
  send them to the kitchen as one ticket per station. Unsent lines change freely; the
  bill prints with the charges.
- **Voids:** a line or order that went to the kitchen needs a supervisor's PIN and a
  reason. Voids show in the approvals log.
- **The kitchen screen** (`pos.kitchen.use`): tickets as new, preparing and ready,
  refreshed every 5 seconds, with optional printing of new tickets.
- **At the till:** options for a product, takeaway orders, and paying a branch's open
  tabs. Quick sales with kitchen items get an order number and go to the kitchen.
- **Charges:** the service charge (VAT inside) and consumption tax are added on top for
  the order types the branch chose. Refunds return them in proportion, and the shift
  journal posts them to 4300 and 2230.
- **Recipe stock:** ingredients are taken out as far as there is stock; the rest is
  listed on the new Short stock page (`pos.shortfall.resolve`), where it's taken out
  later (posting cost of sales) or dismissed with a reason.
- **Roles:** Waiter and Kitchen Staff; Inventory Managers resolve short stock.

### Changed — Phase 15d
- Receipts show the order number, options, notes and charges.
- The till's header links to the floor at a restaurant.

### Added — Phase 15c: Supervision, refunds, loyalty and text receipts
- **Supervisor approvals:** a supervisor approves on the cashier's till with their PIN.
  - Never their own request, and only at their branch; POS Managers approve anywhere.
  - Wrong PINs are refused, logged and lock the PIN.
  - Each approval is used once.
- **Discounts and price overrides:**
  - On a line: a percentage, an amount, a preset, or a new price.
  - On the whole sale: taken off the lines in proportion.
  - VAT is worked out again on what's charged.
- **Refunds** (`RF-00001`) from a sale's page, by someone with an open shift.
  - Quantities per line, with stock back to the warehouse at cost unless switched off.
  - Money back by the original tenders (card and transfer with a reference).
  - A reason and a supervisor's PIN, asked only once the figures add up.
  - Loyalty points taken back in proportion.
  - Refunds post with the shift they were given on, and cash refunded comes off the
    expected cash.
- **Loyalty points:**
  - Named customers earn 1 point per ₦100 spent on goods.
  - They redeem points as a discount at ₦1 a point, with no PIN.
  - Points expire 12 months after they're earned (a daily task).
  - All of these are settings to confirm.
- **Approvals log:**
  - Discounts, overrides, refunds, redemptions and wrong PINs.
  - Filters, totals and a CSV download.
- **SMS outbox:**
  - A new `sms_outbox` with a provider-neutral sender, swept every minute.
  - Text receipts go to Nigerian mobile numbers.
  - Until a provider is chosen, texts are logged rather than sent.
- **Setup:** Loyalty and Text messages tabs.

### Added — Phase 15b: Selling at the till
- **Shifts:** a cashier opens a shift on a till at their HR branch with a float. There is
  one live shift per till and per cashier.
- **The till:** a full-screen page for a tablet or PC.
  - Search and barcode scanning, section chips, product tiles that show out of stock.
  - A cart with the VAT inside its total.
  - Customers picked from finance or quick-added with a name and a phone or email.
  - A payment dialog with a keypad, quick cash and split tenders.
- **Paying:**
  - Card and transfer need a reference, and only cash gives change.
  - The sale goes to the server whole, with the till's own reference, so a resend can't
    record it twice.
  - The server prices it again at the branch price, with VAT worked out of each line.
- **Stock:** stock products leave the till's warehouse at cost when the sale completes.
  A short product stops the sale and says how many are on hand.
- **Receipts:** printed at 80 or 58 mm from the browser, as a narrow PDF, or emailed.
- **Closing:** a blind count by note and coin.
  - With no difference, the shift posts at once.
  - A difference waits for another supervisor at the branch, who approves it with a
    note or returns it for one recount.
- **The shift journal** (new source `pos`) posts tender takings, till cash less the
  float, income net of VAT by account and the till's cost centre, VAT output, cost of
  sales against inventory, and cash over or short.
- **Pages:** tills and shifts, a shift, sales and a sale.
- **Permissions:** `pos.sale.create` and `pos.report.read`, and the Cashier role
  template. Finance Managers and Directors read POS reports.

### Changed — Phase 15b
- **Finance (`finance.service`):** finds customers for the till, quick-adds one, and
  gives the VAT output account's code.

### Added — Phase 15a: Point of sale setup and catalogue
- The point-of-sale design (ADR 0037): retail and restaurant in one web till, decided
  with the product owner on 2026-12-05, built in stages 15a to 15g (`docs/POS.md`).
- **Setup:** tills (branch, the warehouse they sell from, cost centre, receipt width),
  tenders (Cash, Card, Bank transfer seeded; the account each posts to; allowed
  offline), discount presets, and the accounts charges and the cash difference post to.
- **Branches:** per-branch POS settings: restaurant or not, the cash-at-till account,
  weekly opening hours, closed dates, and a service charge and consumption tax added on
  top of the bill for chosen order types.
- **Products:** stock items and services with sections, VAT-inclusive prices (VAT is
  worked back out at finance's rate), income accounts, barcodes (a scanner adds them on
  Enter), and a price and availability per branch. Availability shows unavailable, out
  of stock at the branch's tills' warehouses, or available.
- **Supervisor PINs:** set by each supervisor (4 to 6 digits, argon2), checked only for
  someone else's request, locked for 15 minutes after 5 wrong tries, every wrong try
  audited.
- **Defaults to confirm:** accounts 1030 Cash at tills (also a bank account, so till cash
  is banked with a transfer), 1330, 1340, 1350, 2230, 4300, 4310 and 6920; service charge
  10% and consumption tax 5%, both off until switched on.
- Permissions `pos.catalogue.manage`, `pos.settings.manage` and `pos.till.supervise`;
  role templates POS Manager and POS Supervisor.

### Changed — Phase 15a
- **Stock link:** finance's stock link gains `on_hand`, which inventory implements, so
  POS reads what a warehouse holds without importing inventory.
- **Switch:** a `kx-switch` toggle joins the shared components.

### Added — Phase 13: AI assistant
- A read-only assistant (ADR 0035), off until a Super Administrator opts in.
- **Opt-in:** choose Anthropic, OpenAI or Gemini, save an encrypted API key, and accept
  which kinds of data may leave (policies, directory, work records, support tickets).
  Changing either withdraws the acceptance.
- **Features:**
  - policy questions answered from a new policy library;
  - job descriptions and interview questions drafted from a position;
  - neutral appraisal evidence that never rates, within the reader's scope;
  - ticket category and reply suggestions for agents.
- **Checked quotes:** every answer cites exact quotes, each one checked against its
  source; quotes that don't match are removed.
- **Limits and audit:** 200 requests per person a month, history kept 90 days for its
  owner only, and every request audited without its text (both limits to confirm).
- **Providers:** Claude through the official `anthropic` SDK (structured output and the
  refusal fallback); OpenAI and Gemini over their REST APIs. Tests use a fake provider.
- Permissions `assistant.policy.ask`, `.policy.manage`, `.hiring.draft`,
  `.evidence.summarise`, `.ticket.suggest` and `system.ai.manage`.

### Changed — Phase 13
- **Evidence facts:** projects, support, attendance and leave each provide facts for
  appraisal evidence through their `service.py`. Support gains a `service.py`.

### Added — Phase 12: Chat
- Direct messages, group chats and department channels (ADR 0034). Channel membership
  comes from the org chart, including sub-departments, and is synced every 10 minutes.
- **Membership checks:** every action checks the actor is a current member, and anyone
  else gets "not found". Members see the whole history, and leaving loses it.
- **Groups:** started by any employee. Admins add, remove and promote members and
  rename the group. When the last admin leaves, the longest-standing member takes over.
- **Messages:**
  - mentions by full or first name;
  - edits within 15 minutes (to confirm);
  - deletes by the sender, or by group admins and channel moderators (the department's
    head, and administrators);
  - reactions and pins by any member.
- **Reading:** unread counts and a "New" line; "Seen by" names in direct messages and
  groups, and a count in channels.
- **Attachments:** up to 25 MB, members only (file purpose `chat_attachment`).
- **Real time:** `/ws/chat` sends small notices through Redis (or an in-process broker
  for tests and single-process development). It checks the origin and the session
  cookie, re-checks the session every minute, and closes at once when sessions are
  revoked.
- **Email:** a mention or direct message still unread after 30 minutes gets one email per
  conversation per day (to confirm). It never includes the message.
- **Settings:** the edit window, the email delay and retention. Messages are kept
  indefinitely unless retention is set (to confirm).
- Permissions `chat.conversation.use` (Employee, for themselves), `chat.channel.moderate`
  and `chat.settings.manage`.

### Changed — Phase 12
- **Files:** a purpose may add an access check (`FilePurpose.allow`), and modules can
  delete files as the system (`delete_by_system`).
- **Sessions:** revoking sessions tells that user's open sockets to re-check. A session
  can also be checked without counting as activity.

### Added — Phase 11f: Fleet
- A vehicle register (`VEH-`) with papers (insurance, vehicle licence, roadworthiness),
  an assigned driver, pool vehicles and a status (ADR 0033).
- Drivers: employees with a licence number, class and expiry. An expired licence blocks
  assignments and bookings.
- Service plans by distance, time or both, and a service history.
- Fuel logs by the driver, with a receipt photo, an odometer that can't go back, km/L,
  and a flag below 70% of the vehicle's average (to confirm).
- Pool vehicle bookings, approved by a Fleet Manager with an optional driver, refused when
  they overlap or the vehicle's papers have expired.
- Incidents (`INC-`): reported with photos, reviewed with the repair cost and insurance
  claim, then closed.
- Daily alerts 30 and 7 days before papers and licences expire and on the day, and when a
  service falls due. Each goes once.
- Cost per vehicle from the ledger: journal, bill and expense lines can name a vehicle.
- Permissions `fleet.vehicle.read`, `.manage`, `.use` and `fleet.cost.read`; the Fleet
  Manager role.

### Added — Phase 11e: Support
- Support teams, with a lead and agents, and categories routed to a team (ADR 0032).
- Tickets (`TKT-`):
  - raised by employees for themselves, or recorded by agents for a finance customer;
  - landing in the team's queue, where agents take them or the lead assigns them;
  - public replies (emailed to the requester or the customer's contact) and internal
    notes, plus file attachments;
  - waiting on the requester, resolution, a 1–5 rating, reopening, and closing
    automatically after 3 business days.
- SLA targets by priority in business hours (Mon–Fri 08:00–17:00 Lagos, skipping public
  holidays), all to confirm. Waiting time pauses the resolution clock.
- Every 15 minutes, breaches are marked, the assignee is warned at 75% and the team lead
  is emailed on a breach.
- An SLA report by team, priority and agent.
- Permissions `support.ticket.create`, `.read`, `.work`, `support.report.read` and
  `support.settings.manage`; grants for the Support Agent and employees.

### Added — Phase 11d: Projects
- Projects (`PRJ-`) with a client, manager, dates, budget by category (labour,
  materials, expenses, other), members, milestones and tasks; planned → active → on
  hold → completed or cancelled (ADR 0031). A new Project Manager role sets them up.
- A project on journal lines, like a cost centre. It can be named on:
  - invoice, credit note, purchase order, direct bill and expense claim lines;
  - stock issues;
  - manual journals.
- Weekly timesheets, approved by the project's manager, or by their line manager for
  the manager's own time.
- Hourly cost rates for labour cost; it isn't posted.
- Profitability from the ledger plus labour, budget against actual by category, and
  daily budget alerts at 80% and 100% (to confirm).
- Permissions `projects.project.create`, `.read`, `projects.time.log`, `.approve`,
  `.approve_any`, `projects.rate.manage` and `projects.settings.manage`.

### Added — Phase 11c: Procurement
- Purchase requisitions (`PR-`) from any employee, for stock items or described goods and
  services, with estimated prices (ADR 0030).
- Approval by amount in a chain: the line manager, then a Finance Manager over ₦500,000,
  then a Director over ₦5,000,000 (all to confirm, editable in Procurement settings).
  - Each step is decided by a different person, never the requester.
  - The new Director role steps in when there's no line manager.
- Requests for quotation (`RFQ-`):
  - emailed to suppliers with the RFQ as a PDF attachment;
  - quotes recorded per line, with the supplier's document attached;
  - a comparison of the quotes line by line.
- Awards and orders:
  - Three quotes are needed over ₦1,000,000 (to confirm).
  - Awarding a quote that isn't the lowest needs a reason.
  - An award over the approved tier goes back for the missing approvals.
  - The award becomes a draft purchase order that someone else approves.
- Supplier performance: on-time delivery, lines received in full, returns, bills within
  the price tolerance, quotes won, and a 1–5 rating per order.
- Outgoing mail can carry one attachment.
- New permissions:
  - `procurement.requisition.*` (create, read, approve, approve_any, approve_finance and
    approve_director);
  - `procurement.rfq.read` and `.manage`;
  - `procurement.supplier.rate`;
  - `procurement.settings.manage`.
- Grants for the Procurement Officer, Finance Managers, line managers and employees.

### Added — Phase 11b: Stock in purchasing and sales
- Purchase order and sales lines can name a stock item and warehouse (ADR 0029). A stock
  PO line is charged to the item's inventory account.
- Goods received notes bring stock in at the order price, with bins, lots and expiry or
  serial numbers, and post debit inventory, credit 2030 Goods received not invoiced (new,
  to confirm, a finance setting).
- Bills clear goods received not invoiced at the order price, with any price difference
  to the item's variance account; debit notes send stock back to the supplier at cost.
- Invoices take stock out at cost and post cost of sales in the same journal, refused
  without enough on hand; credit notes put it back at the invoice's cost.
- Stock move kinds `receipt`, `purchase_return`, `sale` and `sale_return`.

### Added — Phase 11a: Inventory
- Items with a unit of measure, category, FIFO or weighted-average valuation, lot or
  serial tracking and reorder levels; warehouses and bins; item categories naming the
  inventory, cost of sales, adjustment and issue accounts (ADR 0028).
- Issues to a cost centre and transfers, posted by inventory staff; adjustments (also for
  opening stock) posted by a second person. Stock never goes negative; lot items without
  a lot take the earliest-expiring lots first.
- Stock counts with the variance posted by a second person.
- Material requests from any employee, approved by their line manager and issued in
  parts.
- A daily low-stock email to people who manage items, at most once a day per item and
  warehouse.
- Stock journals (source `stock`) for issues, adjustments and count variances; a new
  5200 Stock adjustments and variances account (to confirm).
- Permissions `inventory.item.*`, `inventory.stock.*` and `inventory.request.*`; a new
  Inventory Manager role, and grants for the Inventory Clerk, line managers and
  employees.

### Fixed
- The worker now loads finance's scheduled tasks (recurring journals, payment reminders
  and depreciation drafts), which it hadn't been registering.

### Added — Phase 10e: Fixed assets
- Asset categories with a depreciation method (straight line, reducing balance or none),
  useful life or rate and their accounts; new accounts 1511 to 1551, 3300, 4910 and 6910
  and a ₦100,000 capitalisation threshold, all to confirm (ADR 0027).
- The register (`FA-`): assets from posted bill lines on a cost account, or by hand with
  depreciation from before go-live, and a comparison with the ledger.
- Monthly depreciation runs, prepared nightly or by hand and posted by someone else, with
  a full month in the month acquired and catch-up for late registrations.
- Revaluations to a reserve and disposals with a gain or loss, each approved by a second
  person.
- Permissions `finance.asset.read`, `.manage` and `.approve`; grants for the Finance
  Officer and Finance Manager.

### Added — Phase 10d: Banking
- Bank accounts, each with its own ledger account (1010 first, new ones from 1011), bank
  details and a statement layout (ADR 0026).
- Statement import from CSV, Excel or OFX; files kept 6 years (to confirm); lines already
  imported are skipped.
- Auto-matching on the exact amount within 3 days (editable), rules that give the rest an
  entry account, and matching by hand.
- Reconciliations to a statement date, down to a nil difference, submitted by one person
  and approved by another; approval posts the rule and hand entries and locks the lines.
- Transfers between bank accounts (`TRF-`) approved by a second person.
- Marking a tax return paid now posts the payment from a chosen bank account.
- Permissions `finance.bank.read`, `.manage`, `.reconcile` and `.approve`; grants for the
  Finance Officer and Finance Manager.

### Added — Phase 10c: Payables
- Suppliers (company or individual, for the WHT rate) with terms, a usual WHT type and
  bank details for the payment file (ADR 0025).
- Purchase orders approved by someone other than the drafter, and goods received against
  their lines (nothing posts). Gap-free numbers `PO-`, `GRN-`.
- Bills (`BILL-`) from a purchase order or direct, approved by a second person, with a
  three-way match on approval: billed quantities against received, prices within a 2%
  tolerance (to confirm). Bills that fail are held until a Finance Manager posts them
  with a reason. Supplier invoice numbers can't be entered twice.
- Debit notes (`DN-`) against a posted bill, issued by a second person.
- Supplier payments (`PAY-`) with WHT withheld at payment at the supplier's company or
  individual rate, approved by a second person, downloadable as the generic bank CSV,
  and reversible with a reason. VAT input and WHT payable now reach the tax returns.
- Payables aging with CSV; supplier pages with what is owed and open purchase orders.
- Permissions `finance.supplier.*`, `finance.purchase.*`, `finance.bill.override` and
  `finance.payment.*`; grants for the Finance Officer, Finance Manager and Auditor.

### Added — Phase 10b: Receivables and tax
- Customers with payment terms (30 days by default, to confirm), TIN and reminders on or
  off (ADR 0024).
- Quotes, sales orders, invoices and credit notes, every step optional; converting copies
  the lines into a new draft. Gap-free numbers `QT-`, `SO-`, `INV-`, `CN-`.
- VAT per line, standard (7.5% from 1 February 2020, to confirm), zero-rated or exempt,
  with prices excluding VAT; optional stamp duty types. Issuing an invoice or credit note
  posts its journal in the same transaction; credit notes are issued by someone other
  than their drafter.
- Receipts (`RCT-`) with cash and WHT deducted, allocated to invoices, credit left on
  account to allocate later, WHT credit notes recorded, and reversal with a reason.
- Aging (current to 90+ days) with CSV, customer statements with PDF, PDFs of each
  document, emailing a document to the customer, and payment reminders emailed before,
  on and after the due date (once a day at most).
- Tax settings: effective-dated VAT rates, withholding-tax types (seeded without rates),
  stamp duty types, and the receivables accounts, terms and reminder days.
- Monthly VAT, WHT and stamp duty returns read from the ledger, due the 21st (to
  confirm), filed and paid with references, flagged if the ledger moves after filing.
- Permissions `finance.customer.*`, `finance.sales.*`, `finance.credit_note.issue`,
  `finance.receipt.*` and `finance.tax.*`; grants for the Finance Officer, Finance Manager
  and Auditor.

### Added — Phase 10a: General ledger
- Chart of accounts: hierarchical, typed asset, liability, equity, income or expense, with
  header accounts and a cash-flow class on balance-sheet accounts. A Nigerian SME chart is
  seeded using the codes payroll and expenses already use (to confirm) (ADR 0023).
- Financial years January to December with twelve months; a Finance Manager closes
  months (not while drafts are dated in them), reopens one with a reason, and closes the
  year to retained earnings for good.
- Journals: drafted by one person and posted by another; at least two lines that balance,
  active accounts, an open month; gap-free numbers `JV-00001`; posted journals reversed,
  never edited. Live debit and credit totals while editing.
- Payroll and expenses now post their journals into the ledger in the same transaction.
  Journals dated in a closed or unopened month, or using an unknown account, are held for
  Finance to post or re-date with a reason. Payroll remittances and expense payments show
  each journal's ledger number or that it is held.
- Recurring journals drafted on their day each month by a daily task; someone other than
  the template's author posts them.
- Reports: trial balance, profit and loss (by cost centre), balance sheet, cash flow
  (indirect) and the general ledger, with CSV for the trial balance and ledger.
- Permissions `finance.account.*`, `finance.journal.*`, `finance.period.manage` and
  `finance.report.read`; grants for the Finance Officer, Finance Manager and Auditor.

### Added — Phase 9b: Payroll remittances, loans and tax certificates
- Remittances from an approved run as CSV: the bank payment file (CBN bank codes, with
  anyone who can't be paid listed), PAYE per state of residence, pension per PFA and
  NHF (ADR 0022). Downloads need `payroll.remittance.export` and are audited.
- Bank codes for the common Nigerian banks, matched to the bank named on HR records,
  and ledger account codes, both editable under Payroll settings (to confirm).
- Journals queued for the ledger: the payroll accrual when a run is posted (costs by
  cost centre), net pay when it is paid, and disbursement when a loan is approved.
- Interest-free staff loans and salary advances: recorded by Payroll, approved by
  Finance (not the recorder or the borrower), repaid by monthly payroll deductions
  until cleared, with a repayment schedule. Employees see theirs on My payslips.
- Year-end tax certificates (PDF) by month from approved runs; employees download their
  own once December is paid.
- Permissions `payroll.remittance.export`, `payroll.loan.read`, `payroll.loan.manage`,
  `payroll.loan.approve` and `payroll.certificate.read`; loan numbers `LN-00001`.

### Added — Phase 9a: Payroll runs and payslips
- Pay components (earnings and deductions; a fixed amount per person or a percentage
  of another earning; taxable and pensionable flags), salary structures that group
  them, and monthly pay groups (ADR 0021). Basic, housing, transport, meal,
  cooperative and union dues are seeded with a Standard structure and a Staff group.
- Pay per person, effective-dated with a reason; changes end the previous record.
  Nobody changes their own pay. Recurring deductions by month, with an end month.
- Statutory rates as effective-dated sets, editable by the Finance Manager: PAYE bands
  (NTA 2025 defaults), rent relief 20% capped at ₦500,000, pension 8% and 10%, NHF
  2.5%, NHIS, NSITF 1%, ITF 1%, a minimum wage warning at ₦70,000 and overtime at 1.5x
  hourly basic over 173 hours. All to confirm before go-live.
- PAYE worked out cumulatively over the year to date. Pay prorated by calendar day for
  joiners and leavers; approved attendance overtime paid. Warnings for pay under the
  minimum wage, negative net pay, missing basic and earlier unapproved runs.
- Runs go draft, calculated, reviewed, approved, posted, paid, each step by a different
  person; whoever created the run can't post it or mark it paid. Runs can be sent back
  to draft with a note. Payslip PDFs are made at approval and employees see their
  payslips once the run is paid.
- Rent relief: employees declare the year's rent with proof; HR or Payroll verifies it
  (not their own) before it reduces PAYE.
- Permissions `payroll.pay.*`, `payroll.structure.manage`, `payroll.settings.manage`,
  `payroll.run.*`, `payroll.payslip.read` and `payroll.relief.*`; grants for the
  Employee, HR Officer, Payroll Officer, Finance Officer, Finance Manager and Auditor
  templates.

### Added — Phase 8: Expenses
- Expense categories with a ledger account code, an optional limit per claim and a
  "receipt needed above" amount; claims with dated lines, receipts through the files
  service (`expense_receipt`) and cost-centre tags (ADR 0020). Naira only for now.
- Approval chain from the org chart, tiered by amount: line manager, then the next
  manager up above ₦100,000, then Finance above ₦500,000 (to confirm). Named approvers,
  their delegates, or organisation-wide approvers decide; nobody approves their own.
  Approvers can correct line amounts (the original is kept and logged), return a claim
  for changes, or reject it.
- Over a category limit or a weekly or monthly spending limit (defaults ₦50,000 and
  ₦150,000, per-person overrides), claims still go but approvers see a warning.
- Payments by the Reimburser, several at once, with date, method and reference; the
  approver can't pay a claim they approved without the override permission.
- Cash advances: approved and paid like claims, used up first by later claims, and the
  rest repaid and recorded by Finance.
- Every payment and repayment queues a balanced journal for the ledger (Phase 10).
- Permissions `expenses.claim.*` and `expenses.settings.manage`; grants for the
  Employee, Line Manager, Expense Approver, Reimburser, Finance Officer, Finance
  Manager and Auditor templates. Numbers `EXP-00001` and `ADV-00001`.

### Added — Phase 7b: Attendance and shifts
- Shift patterns (start, end — past midnight allowed — break, working days, late and
  early grace, 15 minutes each by default, to confirm), usual shifts per person with
  dates, and single-day roster changes (another shift or a day off) (ADR 0019). A Day
  shift (Monday to Friday, 08:00 to 17:00, an hour's break) is seeded.
- Clock in and out from the browser, mobile first. Per branch: a geofence (clock-in is
  refused outside the radius or without a location) and an optional photo at clock-in,
  kept 90 days (to confirm) and seen only by the person and HR.
- A day's status worked out from the shift, the clock times, approved leave and public
  holidays: absent, late, left early, missing clock-out (four hours after the shift,
  to confirm; no hours count until corrected), on leave, holiday. Only people with a
  shift are judged.
- Overtime is time past the shift's end, recorded at clock-out and counted only once a
  manager (or HR) approves it. Corrections to a day's times go to the same approvers;
  nobody approves their own.
- Clock in, timesheet with corrections, Team today with approvals, monthly summary with
  a CSV for payroll, Shifts & roster, and settings (patterns and branch locations).
- Files can expire a set time after upload (`FilePurpose.expires_after`).
- Permissions `attendance.clock.use`, `attendance.record.read|approve`,
  `attendance.correction.request`, `attendance.photo.view`,
  `attendance.schedule.manage`, `attendance.settings.manage`; grants for the Employee,
  Line Manager, HR Officer, HR Manager and Auditor templates.

### Added — Phase 7a: Leave
- Leave types with entitlement rules by grade and length of service, yearly or monthly
  accrual, carry-over with a cap and expiry, optional HR final approval and a medical
  certificate threshold (ADR 0018). Defaults to confirm: annual 6 working days after
  12 months, sick 12 working days (certificate over 2 days), maternity 84 calendar days;
  paternity, compassionate and study start at zero; unpaid has no balance.
- Working days skip weekends and an admin-managed list of public holidays (fixed-date
  and Easter holidays seeded for 2026 and 2027); half days at the start or end.
- Requests refused beyond the available balance; manager approval from the org chart,
  then HR when the type requires it (HR can always step in); nobody approves their own
  leave; certificates stored as `sensitive` files.
- My leave (balances and requests), request form with a day check, approvals inbox with
  who else is away, team calendar, balances with audited adjustments, and settings.
- Carry-over job (daily, writes each new year's carry-over once).
- Permissions `leave.request.*`, `leave.balance.*`, `leave.settings.manage`; grants for
  the Employee, Line Manager, HR Officer, HR Manager and Auditor templates.

### Added — Phase 6: HR core and self-service
- The HR record (ADR 0017): personal, employment, next-of-kin, statutory and bank
  fields, each in a field class. Every screen, list and audit entry gets only the
  classes the viewer may read; NIN, TIN, RSA PIN, NHF number, account number and BVN
  are encrypted at rest. Nobody changes their own HR-managed fields.
- Gap-free employee numbers (`EMP-00001`, prefix and digits editable), allocated in the
  same transaction as the person.
- Self-service (`/me`): own details, documents, requests and checklist tasks; contact
  and next-of-kin changes save at once; statutory and bank changes go to HR as change
  requests (HR → Change requests), which nobody may approve for themselves.
- Colleague directory (`/directory`): directory fields only.
- Employee documents through the files service, one purpose per field class, with
  editable categories.
- Onboarding and offboarding checklists from templates per position, department or
  default; tasks for HR, IT, the manager or the employee (HR → Joiners & leavers).
- Inviting an employee from their profile links the new account and gives the Employee
  role. Exits (resignation or termination) start offboarding; access is revoked
  automatically at midnight Lagos time after the last working day (account, sessions,
  API keys, delegations, roles and positions).
- HR settings: employee numbers, document categories, checklist templates.
- Permissions per field class (`hr.employee.<class>.read/update`),
  `hr.profile.request_change`, `hr.checklist.manage`, `hr.checklist.it`,
  `hr.exit.manage`, `hr.settings.manage`; grants for the Employee, Line Manager,
  HR Officer and HR Manager templates and a new IT Support template.

### Changed
- HR → People opens a full profile page; adding and editing people use a full-page
  form instead of the drawer.

### Fixed
- The Celery worker now imports each package's tasks, so the file scan and retention
  schedules (Phase 5) and the access-revocation schedule actually run.

### Added — Phase 5: Files
- One file service (ADR 0016): random storage keys in private quarantine and clean
  buckets, a purpose registry (types, size, attach and view permissions, retention,
  inline display, classification), and `GET /files/{id}` authorised against the entity
  the file belongs to. Downloads carry the detected type, `nosniff`, and
  `attachment` unless the purpose allows inline display; sensitive classes are audited.
- Uploads are read as they stream in, with the size limit enforced on the way and
  nothing written to disk; types come from the content (magic bytes); SVGs are refused
  if they carry scripts, event handlers, embedded HTML or external links, and are served
  under a sandboxing content policy.
- Virus scanning through ClamAV (INSTREAM). Clean files move to the clean bucket;
  infected ones stay quarantined, are audited and reported to the uploader and file
  managers by email. An unreachable scanner leaves files pending (fail closed).
- Versions, soft delete, a nightly retention job, legal hold, and a 50 GB organisation
  quota tracked on upload and purge.
- The organisation logo (PNG, JPEG, WebP or sanitised SVG, up to 2 MB) on the
  Organisation page and in the sidebar; Administration → Files with usage, scan states,
  details, legal hold, deletion and the quota.
- Permissions `files.file.manage` (sensitive) and `system.storage.manage`.

### Changed
- Multipart requests must send the CSRF token as the `X-CSRF-Token` header (HTMX does),
  so uploads are never parsed before the file service can enforce its limits.

### Added — Phase 4: Organisation structure
- Branches, cost centres, grades, nestable departments, positions (a reporting tree) and
  position assignments (primary, acting or interim, with dates), plus a minimal employee
  record in the new HR module (ADR 0015).
- The org resolver: who holds a position, a person's manager, their direct and indirect
  reports, the approval chain and their departments, as of any date. Vacant positions are
  skipped, a primary holder always wins, and cycles in bad data stop the walk and are
  logged. Moving a department or position under its own descendant is refused.
- Team and department scopes now come from the position tree, including for records
  without a department of their own (employees).
- Screens: Org chart, Position detail, Departments, Structure setup and People under HR;
  Organisation (legal details and document colours) under Administration.
- Permissions `org.structure.read`, `org.structure.manage`, `org.assignment.manage`
  (sensitive), `hr.employee.read`, `hr.employee.create` and `hr.employee.update`.

### Changed
- The worker starts with `celery -A app.worker`; `app/wiring.py` connects the core to
  business modules, and an import contract stops core packages importing `app.modules`.

### Added — Phase 3: Authorisation
- One policy engine (ADR 0013): permission catalogue declared in each package's
  `policies.py`, scopes (self, team, department, organisation), `check()` with a reason and
  `scope_filter()` for SQL lists. Grants are read live per request, cached under an
  authorisation version and the next time-based change.
- Role templates (16) copied into editable roles; protected Super Administrator (ADR 0014),
  Organisation Administrator (everything except technical settings) and Auditor (reads
  everything). Two-step verification can be required per role.
- Role assignments with optional end dates (acting roles), department restriction and a
  required reason; delegations of up to 90 days, evaluated from the delegator's position.
- Nobody can grant what they don't hold, change their own roles, remove the last super
  admin, or delegate access-control and technical permissions.
- Field classes with redaction that hides unclassified fields; separation-of-duties rules
  as data.
- Screens: Roles, role editor with a permission matrix, a person's access page, my
  delegations, everyone's delegations and the audit log viewer. The navigation shows only
  what the viewer may use, and every refused route is audited.
- `docs/PERMISSIONS.md` and a reviewed template snapshot, both generated from code and
  checked in CI. The app refuses to start if code and database permissions differ.

### Changed
- `users.is_super_admin` replaced by the Super Administrator role (migration 0003).

### Added — Phase 2: Identity, installation and mail
- First-run setup wizard (organisation → super admin with mandatory two-step verification →
  SMTP), protected by a one-time setup code printed to the log or issued by `kx setup-token`.
- Sign-in with Argon2id passwords, lockout after 5 failures for 15 minutes, per-IP rate
  limit, TOTP two-step verification with replay protection and ten one-time recovery codes.
- Server-side sessions (30-minute idle, 12-hour absolute) with synchronizer-token CSRF and
  Origin checks; users can see and sign out their devices.
- Invitations (72-hour single-use links) and password resets (30-minute single-use links)
  sent through a transactional mail outbox and a Celery worker; admins never see passwords.
- API keys: shown once, stored hashed, expiring and revocable; accepted on `/api/*` only.
- Administration: users list with invite, resend, suspend (ends sessions and keys),
  reactivate and unlock; SMTP settings with an encrypted password and a test email.
- Central access guard enforcing every route's declaration; interim super-admin rule until
  the Phase 3 policy engine (ADR 0010, since superseded by ADR 0014).
- ADRs 0009–0012; docs/IDENTITY.md.

### Fixed
- The CI route-declaration and screen-registry checks found no routes under FastAPI 0.163
  (routers are nested), so they passed without checking anything. They now walk every
  router explicitly and fail if fewer than 20 routes are found.

### Added — Phase 1: Foundation
- Repository skeleton, uv-managed Python 3.12 project, ruff, strict mypy, import-linter,
  pre-commit, GitHub Actions CI with a real PostgreSQL 16 service.
- docker-compose with Postgres, Redis, MinIO (quarantine and clean buckets), ClamAV,
  Mailpit, a one-shot migration job, the app and a Celery worker.
- Settings from `KX_*` environment variables; JSON logging with request IDs.
- Separate database roles (`kx_owner`, `kx_migrator`, `kx_app`) with a start-up check that
  refuses to run as a privileged role or table owner.
- Append-only `audit_log`, with masked diffs for sensitive fields and independent writes
  for denied actions.
- Domain errors with user-safe messages; generic 500 page with a reference ID; HTMX error
  toasts; strict Content-Security-Policy and security headers.
- "Chroma" design system in Google Stitch; app shell (desktop and mobile), shared
  components and system pages generated in Stitch and implemented as Jinja templates
  with Tailwind, HTMX and Alpine (CSP build). Light and dark modes, module hues and
  subtle, reduced-motion-aware animation.
- CI rules: every route declares a permission or `@public`; no async routes; every HTML
  route is in `screens.yaml` with its Stitch export; no `session.query()`; no exception
  text in responses; storage and disk writes only in `app/files`; modules import each
  other only through `service.py`.

### Changed
- One installation per organisation instead of multi-tenancy (ADR 0002).
