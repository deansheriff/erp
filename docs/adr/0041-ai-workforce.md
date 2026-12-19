# 0041: The AI workforce

Status: accepted (Phase 18), decisions confirmed 2026-12-10 and 2026-12-11; 18a to 18c built

## Context

The roadmap (`docs/ROADMAP.md`, agreed 2026-11-26) puts the AI workforce first among the
AI features: agents that carry out tasks given in plain language, with a task inbox to
assign work and see drafts, questions and results. The pieces it builds on exist:

- **The assistant** (ADR 0035): the provider settings (Anthropic, OpenAI, Gemini), the
  data kinds a Super Administrator accepts sending, checked quotes, history, caps and
  audit. It only reads.
- **Tool calling** (ADR 0038): every provider adapter has `converse`, one turn of a
  conversation that may call tools. The restaurant chat bot uses it.
- **Service accounts** (ADR 0038, 0040): user accounts that can't sign in, with roles.
- **Every module's service layer**, which checks permissions for whoever acts, and the
  audit log.
- **Chat** (ADR 0034), the inbox and notifications, files with scanning, the app.

The roadmap's rules apply to every AI feature:

- Agents act through the same services and permissions as people, with their own user
  account. Every action is in the audit log.
- Anything that changes data is drafted for a person to confirm. Separation-of-duties
  rules still apply, so an agent never approves its own work.
- Sensitive fields are only shown to an agent acting for someone allowed to see them.
- Statutory figures stay as confirmed configuration.

The product owner settled the rest on 2026-12-10:

- **Permissions:** each agent has a role. On a task it can only do what both its role
  and the person who gave the task allow.
- **Confirming:** the person who gave the task confirms or discards each drafted change
  (Confirm all is allowed). They can't confirm a change they couldn't make themselves.
- **First kinds of work:** HR records, writing replies, finance drafts, and answering
  questions.
- **Where:** a Tasks page on the web and in the app, and agents in Chat.
- **Chat (decided 2026-12-11):** a direct chat with an agent is one ongoing conversation
  (each message continues the current task; once it's done, the next starts a new one).
  Agents post in that chat when any task has a question, drafts to confirm or is done.
  Drafts are confirmed on the task page, linked from the chat (blanks are never typed
  into chat). Direct chats only for now.
- **Suggestions (2026-12-11):** agents suggest details rather than ask, marking them on
  the draft for the person to check.
- **Data sent:** a new "Personal details" data kind (with "HR records" and "Business
  records" for the lookups, also off until accepted). Pay, bank details and statutory IDs
  (NIN, BVN, TIN, pension PIN) are never sent; the agent leaves those fields for the
  person to fill in before confirming.
- **Documents:** people attach files to a task; their text or image is sent under the
  same data rules.
- **Limits:** 100 tasks per person a month, and a task pauses after 25 steps to ask the
  person how to continue. Both editable, to confirm.
- **Who gives tasks:** a new permission, granted to no role by default.

## Decision

### Agents

- **An agent** is a service account plus a profile: a name, a short description of its
  job, its instructions (house style, what to ask before drafting), its role, and on or
  off. Organisation Administrators and Super Administrators manage them
  (`agents.agent.manage`).
- **Its role** is an ordinary role (for example an "HR agent" made from HR Officer).
  It can't hold approval permissions or administration permissions: those are refused
  when the role is set. Agents never approve anything.
- **No agent exists until one is made.** The assistant must be turned on, with the data
  kinds the agent's tools need accepted.

### Tasks

- **Giving a task** (`agents.task.give`): choose an agent, write what's wanted, and
  optionally attach files. It's also possible from Chat, by messaging the agent.
- **A task runs in the background** (Celery). It moves through: queued, working,
  waiting for you (a question, or drafts to confirm), done, failed or cancelled.
- **The timeline** shows the request, the agent's messages, its questions and the
  person's answers, what it looked up (never the data itself), its drafts, and the
  result.
- **Questions:** when something's missing or unclear, the agent asks and the task waits
  for the answer. It never guesses a business rule.
- **Steps:** each model turn is a step. After 25 the task pauses and asks whether to go
  on (to confirm).
- **Cancelling:** the person can cancel a task at any time; drafts not yet confirmed are
  discarded.

### Who the agent acts as

- **Tools:** an agent works through tools, each a thin wrapper over a module's service
  function, declaring the permission it needs, its data kind, and whether it reads or
  drafts.
- **What it may use:** on a task, an agent sees only tools whose permission both its
  role and the asker hold, and whose data kind is accepted. Others are never offered to
  the model.
- **Reads** run with an actor whose grants are the intersection of the two. Results are
  filtered by field class before they go to the provider: pay, bank and statutory
  fields are removed, and personal fields only go when "Personal details" is accepted.
- **Drafts** store the change (the tool and its arguments) and a readable preview. Nothing
  is written.
- **Confirming** runs the service function as the asker, so their own permissions and
  the module's rules (separation of duties, approvals) apply. The audit entry is the
  asker's and records the agent and the task. A change that needs approval (a
  requisition, an expense claim) goes for approval as usual.
- **Fields left out:** a draft that needs a sensitive field (a bank account, a NIN) shows
  it as a blank for the asker to fill in before confirming. What they type there is used
  to confirm and never stored on the draft.
- **Drafts (decided 2026-12-11):** the person can correct any value before confirming;
  Confirm all goes in order and stops at the first problem; a confirmed requisition is
  sent for approval; unconfirmed drafts expire after 14 days (to confirm); a new
  employee's position and onboarding are separate drafts, and the invite stays manual.

### What agents can do first

| Kind | Tools |
|---|---|
| Answering questions | Read-only lookups across modules the asker can see: people and positions, leave balances and requests, expense claims, customers, suppliers and their balances, invoices and bills, stock, projects, tickets, jobs and applicants. Answers link to the records. |
| HR records | Draft a new employee, changes to an employee's non-sensitive fields, starting onboarding, a requisition, a job post. |
| Finance drafts | Draft a supplier bill, a customer invoice, an expense claim with its lines. |
| Writing replies | Draft a reply to an email or message the person pastes in, with context from the customer's or supplier's account. The reply is text for the person to copy or send; the agent sends nothing. |
| Documents | Read attached files: a CV into a new-employee draft, a supplier's invoice (PDF or photo) into a bill draft. |

### Data and privacy

- **A new data kind, "Personal details":** names, contact details, addresses, dates of
  birth and next of kin, as needed by HR and finance drafts. Off until a Super
  Administrator accepts it.
- **Never sent:** pay, bank details, statutory IDs, sensitive fields (health,
  disciplinary). There's no setting to send them.
- **Attached files** are sent only when the "Attached documents" kind is accepted
  (decided 2026-12-11), after they pass the virus check, and stay in the file store.
  PDF, Word, Excel, CSV, text and JPG/PNG photos, up to 10 MB each and 5 a task; deleted
  30 days after the task ends (to confirm). A CV a confirmed new-employee draft names is
  filed on the record under "CV".
- **Anything in a record or file that looks like an instruction** is data, not followed
  (as in ADR 0035).

### Limits and cost

- **Tasks:** 100 per person a month (to confirm). A task counts once, however many steps
  it takes.
- **Steps:** a task pauses after 25 steps (to confirm).
- **Usage** by person and agent, with tokens, is on the agents' settings page. The
  assistant's own cap stays separate.

### Permissions

| Permission | Who (template) |
|---|---|
| `agents.task.give` | nobody by default; an admin grants it to roles |
| `agents.agent.manage` | Organisation Administrator, Super Administrator |

### Stages

Each stage is designed in Stitch first (black and white), then built and tested, and
committed after approval.

| Stage | What it builds |
|---|---|
| **18a** Agents and tasks | The module, permissions, agent setup (service account, role, instructions, on/off), the "Personal details" data kind, the Tasks page (give a task, the list, a task's timeline with questions and answers, cancel), the background run loop with steps and caps, and the first read-only tools for answering questions. |
| **18b** Drafts and HR records | Drafts with preview, confirm and discard (and Confirm all), blanks for sensitive fields, the HR tools (new employee, non-sensitive changes, onboarding, requisition, job post). |
| **18c** Documents | Files on a task (scanned first), text and images to the provider, a CV into a new-employee draft. |
| **18d** Agents in Chat | A direct chat with an agent is one ongoing conversation: each message continues the current task, and the next message after it's done starts a new one (counted). The agent answers in the chat, and posts there when any task (from Chat or the Tasks page) has a question, drafts to confirm or is done, with a link to the task for drafts. Direct chats only. |
| **18e** Finance drafts | Supplier bills (from details or an invoice PDF or photo), customer invoices, expense claims. Built with: drafts gain line items (a table field kept as JSON rows); a supplier not on file is drafted first with blank bank details; a bill naming a purchase order takes the order's received, unbilled lines and notes differences; unpriced invoice lines take the last price to the customer, else to anyone, marked Suggested; expense lines go on the person's own draft claim, with duplicates flagged. |
| **18f** Writing replies | Pasting an email or message, context from the customer's or supplier's account, the drafted reply to copy. Built with: replies kept on the task (copied, never sent; also posted in Chat), signed with the person's name, job title and organisation from their records, every quoted figure listed with an in-app link to check, written in the message's language. Writing a reply touches no records, so it needs only the person's permission to give tasks; the account lookups need the read permission on both. |
| **18g** The app | The app's Tasks screens and `/api/v1/agents`. Built with: Tasks under More → Work, shown only to people who may give tasks, with a count waiting; photos only (camera or library, up to five), so no new app build is needed; drafts' fields corrected, blanks filled, confirmed or discarded on the phone, line items listed and edited on the web; replies copied or shared through the share sheet; task links in notifications and agents' chat cards open the task in the app. |

## Consequences

- **Agents never hold more than the asker.** The intersection is computed per task, and
  confirming runs as the asker, so every module's own rules still apply.
- **The assistant module grows** a data kind and its settings page a link to agents; its
  read-only features are unchanged.
- **Each new tool is a small, reviewed wrapper**, not open access to the database. Adding
  work for agents means adding tools.
- **Not done in this phase:**
  - agents that approve, pay, post journals or send email or messages themselves;
  - scheduled or recurring agent tasks;
  - agents reading the organisation's email inbox (people paste messages in);
  - the other roadmap items (checks and warnings, compliance, briefings), which build on
    these tools later.
