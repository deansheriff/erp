# AI agents

Phase 18 (ADR 0041). Built so far:
- **18a:** agents, the Tasks page, a task's timeline with questions and answers, the
  background run with its limits, and lookups for answering questions.
- **18b:** drafts to confirm, and the HR drafts (new employees, record changes, positions,
  onboarding, requisitions, job posts).
- **18c:** files attached to a task, and a CV filed on a new employee's record.
- **18d:** agents in Chat: a direct message with an agent is one ongoing conversation.
- **18e:** finance drafts: suppliers, supplier bills, customer invoices and expense
  claims, with line items.
- **18f:** writing replies: paste an email or message; the agent writes a reply to copy.
- **18g:** the phone app's Tasks screens and `/api/v1/agents`.

Permissions are in `docs/PERMISSIONS.md`.

Agents look things up and draft changes. Nothing changes until the person who gave the
task confirms a draft.

## Setting up

1. **Turn the assistant on** (Assistant → Settings, Super Administrators) and accept the
   data kinds agents need (below).
2. **Make a role for each agent** in Administration → Roles, with only what it should
   reach. A role with approval or administration permissions can't be given to an agent
   (anything that approves, decides, reimburses or authorises; posting journals; making
   payments; and the system, identity, roles and audit permissions).
3. **Make the agent** in Agents → Agents (Organisation and Super Administrators): a name,
   a one-line job people see when choosing, the role, its instructions, and on or off.
   Each agent gets its own account, which can't sign in.
4. **Grant "Give tasks to agents"** (`agents.task.give`) to the roles that should use
   them. No role has it by default, except the administrators, who hold everything.

## What may go to the AI provider

Agents send only the kinds accepted in Assistant settings:

| Kind | What's sent | Tools |
|---|---|---|
| Directory | names, job titles, departments, branches | finding people |
| Personal details | contact details such as work emails (later: addresses, dates of birth, next of kin) | added to the above when accepted |
| HR records | the person's own leave balances and requests, and expense claims | their leave, their claims |
| Business records | customers and suppliers with their balances, stock levels, positions, jobs with their applicant counts | customers, suppliers, stock, positions, jobs |
| Attached documents | the files people attach to a task, as text or images | reading attachments |

Pay, bank details, statutory IDs and sensitive fields are never sent. There's no setting
to send them.

## Giving a task

In **Agents → Tasks**:

- **Choose an agent** and say what you need. Each card shows what it can look up for you.
- **A task runs in the background.** Its page refreshes while the agent works.
- **The timeline** shows your request, what the agent looked up ("Searched the directory
  for …"; never the data itself), its questions, your answers, and its answer with links
  to the records.
- **Questions:** when something's missing or unclear, the agent asks and the task waits.
- **Adding more:** once it's done, you can add to the task and it carries on.
- **Cancelling:** at any time.
- **Only you** see your tasks.

## Talking to an agent in Chat

In **Chat → New → Direct message**, agents are listed under **AI agents** for people who
may give tasks. Agents can't be added to groups or channels.

- **One ongoing conversation.** What you say continues the current task: an answer to
  its question, more to do while its drafts wait, or the go-ahead after its step limit.
  Once that task is done (and its drafts are decided), your next message starts a new
  task, counted towards your monthly limit like any other.
- **Said while it's working**, a message waits; the agent reads it before it replies.
- **The agent posts in the chat for every task**, whether given in Chat or on the Tasks
  page: its question, its answer (with links), a summary of its drafts with **Open to
  confirm** (the draft form never comes into chat, so nothing sensitive does), a request
  to carry on, or why it couldn't finish. The inbox note and phone notification still
  come.
- **The header** says it's an AI agent, what it's for and what it's doing ("working on
  TSK-00012…", "2 drafts on TSK-00012 to check and confirm"), with a link to the task.
- **Files sent in chat aren't read yet**: the agent says to attach them on the Tasks page.
- Agents never get chat's unread emails.

## What an agent may do for you

- **Both must be allowed.** An agent only uses a lookup when both its role and you hold
  the permission, the agent at least as widely as you. Lookups of your own records (your
  leave, your claims) only need both to hold it.
- **It runs as you**, so every module's own rules apply. Each lookup is in the audit log
  as yours, with the agent's task.
- **Lookups so far:** people; positions; your leave; your expense claims; customers and
  suppliers with what they owe or are owed; one customer's or supplier's account (open
  invoices or bills, latest documents or orders); stock levels; open jobs with their
  applicants.

## Attaching files

- **What:** PDF, Word (.docx), Excel (.xlsx), CSV or text, and JPG or PNG photos; up to
  10 MB each and 5 files a task (to confirm). Attach them when you give the task.
- **Needs** the "Attached documents" kind accepted in Assistant settings; the form says
  so if it isn't.
- **The virus check comes first.** The task waits until every file has passed, and each
  file shows "Checking for viruses…", "Ready" or "Blocked". A blocked file stops the task.
- **How the agent reads them:** PDF, Word, CSV and spreadsheets (as tables; up to 5
  sheets of 300 rows) go as text. Photos, and PDFs with no text (scans), go as files the
  model reads itself.
- **Only you** can open the files on your task; the agent reads them as you.
- **Keeping:** they're deleted 30 days after the task ends (to confirm; Agents → Agents).
- **A CV:** a new-employee draft can name an attached CV ("CV to file on their record").
  Confirming files it on the new employee's record under the HR document category "CV",
  where it stays when the task's files are deleted.

## Drafts

When you ask for a change, the agent drafts it. Drafts show on the task, under the
timeline:

- **Agents suggest rather than ask.** Details you didn't give are filled with the agent's
  suggestions (it looks at similar records first) and marked **Suggested** for you to
  check. It asks only for what it can't sensibly suggest or what only you can decide
  (such as pay), and then everything at once.
- **Each draft opens as a form** with what the agent filled in. Correct anything, then
  **Confirm**. It runs as you, with your permissions and every module's own rules; a
  problem keeps the draft waiting with the reason.
- **Left for you to fill:** bank and statutory fields (NIN, TIN, pension, NHF, bank, BVN)
  are never offered to the agent. Fill what you have before confirming. What you type
  there goes to the record only; it isn't kept on the draft.
- **Confirm all** confirms the waiting drafts in order and stops at the first problem.
- **Discard** a draft you don't want. Cancelling the task discards its drafts.
- **Expiry:** drafts left unconfirmed for 14 days expire (to confirm; Agents → Agents).
- **One draft can use another:** a draft to give a new employee a position, or start
  their onboarding, names the new-employee draft. Confirm that one first.
- **The audit log** records each confirmation as yours, with the agent's task, which
  fields you changed and which blanks you filled (never their values).
- **While drafts wait** you can still add to the task; the drafts stay.

| Draft | What confirming does | Needs |
|---|---|---|
| New employee | Adds the person with their directory and personal details, and any bank or statutory details you filled in | `hr.employee.create` |
| Record changes | Changes directory and personal fields on someone's record | `hr.employee.update` |
| Position | Gives someone their primary position from a date | `org.assignment.manage` |
| Onboarding | Starts their onboarding checklist from their hire date | `hr.checklist.manage` |
| Requisition | Raises it as you (into a vacant position, for a new position, or standalone) and sends it for an HR Manager's approval; approving a new-position one creates the position | `recruitment.requisition.raise` |
| Job post | Saves a draft job for HR to finish and publish | `recruitment.job.manage` |
| New supplier | Adds the supplier, with the bank details you filled in | `finance.supplier.manage` |
| Supplier bill | Saves a draft bill (from its purchase order if it names one) for approval as usual | `finance.purchase.create` |
| Customer invoice | Saves a draft invoice; you issue it from the invoice page | `finance.sales.create` |
| Expense claim | Adds the lines and their receipts to your draft claim (or starts one); you submit it | `expenses.claim.create` |

The sign-in invite for a new employee stays a step HR takes on their record.

### Finance drafts (18e)

- **Line items** show as a table on the draft: correct any cell, add a line in the empty
  last row, or clear a line's cells to remove it. A suggested cell is marked.
- **From an invoice:** attach the supplier's invoice (PDF or photo) and ask for the bill.
  If the supplier isn't on file, the agent drafts the supplier first, with its bank
  details left for you, and the bill names that draft: confirm the supplier first.
- **From a purchase order:** if the invoice names an approved order, the bill's lines are
  what's been received on it and not yet billed, at the order's prices and accounts. The
  draft notes any quantity or price on the invoice that differs, and anything on the
  invoice that isn't on the order. Approval then matches it three ways as usual.
- **Invoice prices:** a line you didn't price gets the last price this customer was
  invoiced for that item (or line description), or else the last price anyone was,
  marked Suggested; its income account and VAT come from that sale too. With no earlier
  sale it's left for you. (Stock items have no selling price of their own; till prices
  include VAT, so they aren't used.)
- **Expense claims** are always yours: lines go on your latest draft claim, or a new
  one, with the attached receipt for each line. You submit the claim yourself. A
  receipt already on one of your claims, or the same amount on the same day, is flagged
  on the draft as a possible duplicate.
- **The invoice file** isn't filed on the bill (bills have no attachments yet); it stays
  on the task until the task's files are deleted.

## Writing replies

Paste an email or message into a task (or a chat with the agent) and ask for a reply.

- **It looks at the account first:** for a customer, their balance, what's overdue,
  open invoices and latest documents; for a supplier, what's owed to them, open bills and
  open orders (never their bank details). Only what you may see, and only when both you
  and the agent may read customers or suppliers.
- **The reply shows on the task** in a box you can edit, with **Copy reply**. Nothing is
  sent from Kxmeleon: paste it into your email or messaging app.
- **Signed as you:** it ends with your name, your job title and the organisation's name,
  taken from your records (the agent never writes the signature).
- **Figures to check:** every figure it quotes (a balance, an invoice and its due date)
  is listed under the reply with a link to where it came from. Links only ever go to
  pages in Kxmeleon.
- **Language:** it replies in the language the message was written in.
- **What to do:** anything you must do yourself, such as attaching an invoice, is noted
  under the reply.
- **In Chat** the reply is posted as its own message, easy to copy, with a card listing
  the figures to check.
- **Needs** only that you may give tasks; looking at an account needs the read permission
  on both you and the agent.

## In the phone app

**More → Tasks** (only for people who may give tasks) shows how many tasks wait for you.

- **Tasks:** your tasks by Waiting, Working, Done and All, and how many are left this
  month.
- **New task:** choose the agent, say what it should do and add up to five photos from
  the camera or the library (a receipt, an invoice, a CV). PDFs and other files are
  attached on the web.
- **A task:** the timeline as on the web, refreshing while the agent works; answer its
  question, carry on or stop at the step limit, add more once it's done, or cancel.
- **Drafts:** correct any field, fill the blanks the agent never sees (such as bank
  details) and Confirm, Discard, or Confirm all. Line items are listed; to change them,
  **Edit lines on the web** opens the task in the browser.
- **Replies:** edit the reply and **Copy or share** it through the phone's share sheet.
  Figures to check open on the web.
- **Notifications and Chat:** a notification about a task, and a task link on an agent's
  card in Chat, open the task in the app.
- **API:** `/api/v1/agents`: `summary`, `tasks` (list; POST multipart with `agent_id`,
  `request` and `files`), `tasks/{id}` (the timeline, drafts and replies),
  `tasks/{id}/reply`, `carry-on`, `cancel`, `confirm-all`, and `drafts/{id}/confirm`
  (`values` by field name; line items are ignored) and `discard`.

## Limits

- **Tasks:** 100 per person a month (to confirm). Following up doesn't count again.
- **Steps:** after 25 steps (each a model turn) the task asks whether to carry on (to
  confirm). Carry on gives it another 25.
- **Usage** by person, with steps and tokens, is on the Agents page.
- **If a worker misses a task**, a sweep every minute picks it up.

## Defaults (confirm before go-live)

- 100 tasks per person a month.
- 25 steps per task before it asks.
- Drafts expire after 14 days.
- Attached files: up to 10 MB each, 5 a task, deleted 30 days after the task ends.
- No role may give tasks except the administrators.
