# 0038: The restaurant chat bot, absorbed into the ERP

Status: proposed (Phase 16), decisions confirmed 2026-12-05

## Context

A sibling project, bott (github.com/deansheriff/bott), answers restaurant customers in
Chatwoot. It is a separate FastAPI service with:

- its own admin site, users, roles and audit log;
- its own menu, delivery zones, hours and orders tables;
- BM25 search over Markdown knowledge files;
- four tools (`menu_lookup`, `order_status`, `delivery_check`, `opening_status`);
- handoff rules and a check that every ₦ amount came from a tool;
- a daily AI spend cap;
- OpenAI or Gemini;
- a panel inside Chatwoot for agents, with a copilot that drafts and translates replies.

Phase 15 (ADR 0037) built the point of sale with a Restaurant bot service account and
`/api/v1/pos`, so a bot could read menus, hours and zones and send orders to a branch's
incoming queue.

The product owner settled the rules on 2026-12-05:

- **Absorb, not connect.** Bott becomes an ERP module. People use their ERP accounts,
  the ERP's roles, audit log and AI settings. Chatwoot connects to the ERP, and the
  separate service is retired.
- **Orders in the chat.** The bot takes takeaway and delivery orders and sends them to
  the branch's incoming queue. A cashier accepts or rejects them, and the bot tells the
  customer.
- **Branches.** Each Chatwoot inbox (a branch's WhatsApp number, say) is linked to one
  branch.
- **Order status.** The bot reports only orders it took itself.
- **The bot acts.** The bot replies to customers by itself and sends orders. This is a
  recorded exception to ADR 0035, for the customer bot only. Every other AI feature
  stays draft-only.
- **AI settings.** The ERP's (Assistant → Settings), with a new kind of data to accept
  and the bot's own daily spend cap.
- **Payment for bot orders:**
  - pay on collection, for takeaway only;
  - bank transfer, with the branch's account details. The customer sends the
    transfer receipt in the chat, and the bot sends it to the cashier with the order
    (decided 2026-12-09). The cashier confirms the transfer before accepting.

  No online payment link in this phase.
- **Bott's data.** Nothing is migrated. The ERP starts fresh.
- **Roles.** New permissions and two new role templates, Bot Manager and Chat Agent.
- **Kept from bott:**
  - the Chatwoot panel and its copilot;
  - the Playground with Simulate handoff;
  - analytics with CSV;
  - document import;
  - customer memory and chat summaries.
- **Keeping chats.** Transcripts, bot decisions and tool calls are deleted after 90 days
  (editable, to confirm).

## Decisions

**Module.** The work goes in `app/modules/chatbot`. The Chatwoot client is
`app/modules/chatbot/chatwoot.py`. Bott's code is ported to the ERP's conventions:

- sync routes (ADR 0004);
- UUIDv7 keys (ADR 0006);
- Alembic migrations;
- permissions through the policy engine;
- the append-only audit (ADR 0007);
- secrets encrypted at rest (ADR 0011);
- Celery for the slow work.

POS's `/api/v1/pos` stays for other integrations. The chat bot calls the POS services
directly, acting as the Restaurant bot service account from 15f, so its orders carry
that account's permissions (`pos.api.read`, `pos.api.order`) and audit trail.

**Chatwoot.**

- **The webhook:** `POST /webhooks/chatwoot`.
  - **Checking it:**
    - an HMAC over `{timestamp}.{raw body}`, with a ±5-minute window and a
      constant-time compare;
    - a 1 MB limit;
    - de-duplication by message id;
    - a per-conversation rate limit, counted from the transcript in Postgres (so every
      web process sees the same count; built in 16b instead of Redis).
  - **What it does:** answers 200 at once, and a Celery task does the work.
  - **What the bot answers:** only `incoming` messages from a contact, and only while
    the conversation is `pending`. It never answers its own messages or private notes.
- **The connection** (Bot → Settings):
  - the Chatwoot URL, its browser URL and the account id;
  - the agent bot's token and webhook secret, encrypted and never shown again.

  A **Test connection** button checks it.
- **Branch inboxes:** each Chatwoot inbox id is linked to one branch. A message from an
  unlinked inbox is handed to people with the reason "inbox not linked to a branch".
- **The switch:**
  - **On:** normal.
  - **Paused:** the bot does nothing, and conversations stay pending.
  - **Off:** no answers and no AI calls. New conversations are set to open for people.

**Answering.** Bott's pipeline, unchanged in its rules:

1. **Handed off before the model runs:**
   - refund, complaint, allergy, food-poisoning and legal keywords;
   - asking for a person;
   - more than 6 bot turns (to confirm);
   - the daily cap reached.
2. **Finding passages:** the top 4 knowledge passages, with the last 10 messages and the
   customer's memory. The model may call the tools.
3. **The answer:** the model replies in JSON with a confidence. The bot hands off:
   - on low confidence (below 0.6, to confirm);
   - when the model says the customer needs a person;
   - when the reply has a ₦ or NGN amount that no tool returned in that turn.
4. **The handoff:**
   - the customer gets a holding message;
   - the conversation is set to open;
   - a private summary note (3 lines, the question, the reason, 🚩 for refund, allergy
     or complaint) is posted;
   - a private suggested-reply note is posted.
5. **When people hand it back:** a conversation set back to pending resumes with its
   turn count reset.
6. **Languages:** English, Nigerian Pidgin and Yoruba, matching the customer.

**Tools.** Each reads the branch linked to the conversation's inbox.

| Tool | What it returns | From |
|---|---|---|
| `menu_lookup` | Products by name or section, at the branch's price (VAT included), whether available now, and their option groups | the POS menu service (15a, 15d) |
| `delivery_check` | Whether an area is in one of the branch's zones, with the fee and minimum order | the POS delivery zones (15f) |
| `opening_status` | Open now, today's hours, closed dates ahead and when it next opens | the branch's hours and closed dates (15a) |
| `order_status` | The status of orders this bot took for the conversation's phone: incoming, accepted, rejected with the reason, preparing, ready, completed or cancelled | the POS bot orders (15f) |
| `place_order` | Sends the order and returns the quote (goods, charges, delivery fee, total) | the POS bot-order service (15f) |

- **Taking an order:**
  1. The model gathers the lines with their options, takeaway or delivery (with the
     area and address), and how the customer will pay.
  2. It reads the order back with the prices from `menu_lookup` and `delivery_check`.
  3. It calls `place_order` only after the customer says yes.
- **Who the order is for:** the name and phone come from the Chatwoot contact. If the
  contact has no phone, the bot asks for one. The POS links a finance customer only if
  one already has that phone, and the bot never creates customers (ADR 0037).
- **When it's refused:** the POS's own rules refuse the order when the branch is
  closed, a product is unavailable, a delivery is below the zone's minimum, or a
  delivery is paid on collection. The bot tells the customer why.
- **Resending:** each order's id is `chatwoot-{conversation}-{n}`, so a resend returns
  the first.
- **Paying:**
  - **On collection:** takeaway only.
  - **Bank transfer** (decided 2026-12-09): the bot gives the branch's transfer
    account (a bank account from Finance, linked to the branch in the bot's
    settings) and asks for the **transfer receipt**, a screenshot or PDF sent in the
    chat. The order is sent only once a receipt has arrived, and the receipt goes with
    it:
    - the bot saves it from Chatwoot (only from Chatwoot's own address) through the
      files service, which scans it, as a *transfer receipt* on the bot order (PNG,
      JPEG, WebP or PDF, up to 10 MB; kept six years like other financial records, to
      confirm);
    - the cashier sees it in the till's Incoming queue, and confirms the transfer with
      its reference before accepting, as in 15f. The bot doesn't check the receipt.
- **Telling the customer:** when a cashier accepts or rejects a bot order, a Celery task
  posts a message in the conversation, with the order number or the reason. The
  wording is editable.

**AI provider.**

- **Shared settings:** the bot uses the ERP's provider, model and encrypted key
  (ADR 0035).
- **A new kind of data to accept,** *Customer chats*:
  - what customers write;
  - their memory (name, language, preferences, past-chat summaries; never the phone);
  - knowledge passages;
  - menu, hours, zones and order results.

  The bot stays off until it is accepted. Changing it needs a fresh acceptance, as for
  the other kinds.
- **Tool calling:** the provider interface gains a call with tools and a message
  history, beside `generate`. The Anthropic, OpenAI and Gemini adapters each implement
  it, including Gemini's thought signatures that bott already handles.
- **The daily cap:**
  - **The figure:** a US dollar amount per day, in Africa/Lagos time ($5, to confirm).
  - **Prices:** each call's cost comes from a price table per model (editable, to
    confirm).
  - **At the cap:** the bot hands every new message to people.
  - **Who it covers:** the cap covers the bot, the Playground and the copilot. The
    per-person monthly cap doesn't apply to customers.
  - **Usage:** shown on the chat bot's overview, against the cap (16b).
- **Audit:** every AI call is audited with the feature, provider, model and kinds of
  data, never the text (as ADR 0035).

**Knowledge.**

- **Where it's kept:** knowledge files are Markdown, kept in the database with every
  version, not on disk.
- **Searching:** Postgres full-text search, any-word match ranked by relevance.
  Passages are split at headings, and the top 4 are used. This replaces bott's
  in-process BM25 with what the policy library already uses.
- **Editing:**
  - an editor with a sanitised preview;
  - versions, restore and rollback;
  - delete (restorable) and delete forever.
- **Document import:**
  - PDF, Word (`.docx`), `.txt` or `.md`, up to 10 MB, read from memory;
  - the file is converted to Markdown and opened for review before it's saved;
  - the uploaded file itself is never kept.
  - **Safety checks:**
    - the file type is checked from its contents;
    - Word files are checked for zip bombs;
    - PDFs are limited to 300 pages;
    - scanned PDFs are refused.
- **Prices in knowledge are never trusted.** Prices come only from the menu, and fees
  from the zones.

**Customer memory and chats.**

- **Memory:** kept per Chatwoot contact:
  - name and language;
  - preferences and notes;
  - the last 5 bot orders;
  - the last 5 chat summaries.

  It's kept until deleted. The phone is kept to match orders.
- **Summaries:** written when a conversation is resolved, from its transcript, and they
  count toward the daily cap.
- **What's kept for 90 days** (editable, to confirm), then deleted by a nightly task:
  - transcripts;
  - bot turns (question, reply, confidence, passages, tool calls, handoff reason, cost);
  - tool calls;
  - webhook events.
- **Customer data page:**
  - search by name or phone;
  - **Delete memory only** removes the name, phone, preferences, notes, orders and
    summaries;
  - **Delete all stored data** also removes the transcripts, bot turns and
    conversation records.

  The audit records counts only. Chatwoot keeps its own copy.

**The Chatwoot panel.** A tab inside each Chatwoot conversation, at `/chatbot/panel/`.

- **Framing:** it is the only ERP page that allows it, and only by Chatwoot's browser
  origin (`frame-ancestors`). Every other page keeps `DENY`.
- **No cookies:**
  1. The panel shows a one-time code.
  2. The agent confirms it in a signed-in ERP tab (Bot → Link the Chatwoot panel).
  3. The panel gets a bearer token, kept in the tab's `sessionStorage`, with a
     30-minute idle and 12-hour limit.

  Codes expire after 10 minutes, and the confirm page warns against confirming
  someone else's code.
- **The agent's Chatwoot token:** each agent saves their own Chatwoot access token on
  their ERP profile. It's encrypted, and used for everything they send, so their
  messages appear under their name. The panel re-checks their access to the
  conversation with that token.
- **What it shows:**
  - the handoff reason and the bot's last turns;
  - the customer's memory, which the agent can edit;
  - **Generate draft** (from knowledge and the tools);
  - **Translate** (English, Pidgin, Yoruba);
  - **Take over** (set open);
  - **Send**.

**Playground** (`chatbot.playground.use`):

- **Ask:** ask the bot a question for a chosen branch.
- **Simulate handoff:** a short transcript, one message per line, plus an optional name
  and phone. It runs the live code, so the same rules, price check and cap apply.
- **Real calls:** AI calls are real and count toward the cap. Nothing is sent to
  Chatwoot, and `place_order` is never sent from the Playground: it shows what would
  have been sent.

**Analytics** (`chatbot.report.read`):

- **For a period and branch:**
  - chats;
  - answered by the bot and handed off, by reason;
  - unanswered questions;
  - orders taken, accepted and rejected;
  - AI spend by day.
- **CSV:** each table downloads as CSV, with formula injection neutralised.

### Permissions

| Permission | What it allows | Who has it |
|---|---|---|
| `chatbot.bot.switch` | Turn the bot on, paused or off | Bot Managers |
| `chatbot.settings.manage` | The Chatwoot connection and its secrets, branch inboxes and transfer accounts, messages, handoff keywords and phrases, turn limit, confidence, daily cap, keeping period | Bot Managers |
| `chatbot.knowledge.manage` | Knowledge files: write, import, version, restore, delete | Bot Managers |
| `chatbot.playground.use` | The Playground (uses AI credit) | Bot Managers |
| `chatbot.report.read` | The overview and analytics, with CSV | Bot Managers |
| `chatbot.customer.manage` | Customer data: search, read, delete | Bot Managers |
| `chatbot.panel.use` | The Chatwoot panel: read, draft, translate, take over, send, edit memory | Chat Agents, Bot Managers |

- **Scope:** all organisation-scoped. Super Administrators hold them all.
- **AI settings:** the provider, model, key and the acceptance stay with
  `system.ai.manage` (Super Administrators, ADR 0035).
- **Menu, prices, availability, hours and zones** stay with the POS permissions
  (`pos.catalogue.manage`).
- **New role templates:**
  - **Bot Manager:** every permission above.
  - **Chat Agent:** `chatbot.panel.use`.

### Defaults (confirm before go-live)

| Setting | Default |
|---|---|
| Switch | Off until the connection, an inbox and the AI acceptance are set |
| Turn limit | 6 bot turns, then a person |
| Confidence | below 0.6 hands off |
| Daily cap | $5 |
| Keeping chats | 90 days |
| Webhook rate limit | 12 messages a minute per conversation |
| Handoff keywords and phrases | bott's lists (refund, complaint, allergy, food poisoning, legal; "human", "manager"…) |
| Messages | bott's greeting and holding message; new accepted and rejected messages |
| Price table | per model, US dollars per million tokens, from each provider's published prices on the day it's built |

## Stages

Each stage is designed in Stitch first, then built and tested, and committed after
approval.

| Stage | What it builds |
|---|---|
| **16a** Setup and knowledge | The module; permissions and the Bot Manager and Chat Agent templates; settings (switch, the Chatwoot connection with Test connection, branch inboxes with transfer accounts, messages, handoff rules, limits); the *Customer chats* data kind; knowledge files with versions, preview, search, document import, delete and restore. |
| **16b** The bot answers | Tool calling in the three provider adapters; the price table and daily cap; the webhook, Celery processing and Chatwoot client; conversation state, transcripts and memory; the four reading tools on POS data; the answer pipeline, price check and handoffs; summaries at close; the overview page; the Playground with Simulate handoff. |
| **16c** Orders in the chat | `place_order` with read-back and confirmation; collection and transfer payment; the customer told of acceptance or rejection; `order_status` on the bot's orders; orders in the Playground shown, not sent. |
| **16d** The Chatwoot panel | Framing for the panel only; the one-time code link and bearer sessions; the agent's Chatwoot token on their profile; the panel with the copilot (draft, translate, take over, send, memory). |
| **16e** Customer data, analytics and keeping | The customer data pages and the two deletes; analytics with CSV; the nightly 90-day clean-up; the docs and go-live checklist. |

## Consequences

- **The ERP faces Chatwoot.** It must be reachable from Chatwoot at
  `/webhooks/chatwoot`, which is protected by its signature. The panel path is the only
  framed page.
- **Shared AI settings.** The bot uses the assistant's model. A large model makes each
  chat cost more, and the daily cap protects the spend.
- **ADR 0035 is amended:** the customer bot may send replies and orders by itself.
  Every other AI feature still only drafts.
- **New runtime dependencies:** `markdown` and `nh3` for the knowledge preview. Word
  files are read with `defusedxml` and PDFs with `pypdf`, which the ERP already has.
- **New service facades** (modules talk only through `service.py`): `pos/service.py`
  (restaurant branches; later the menu, hours, zones and orders), `assistant/service.py`
  (whether customer chats may leave) and `finance.service.transfer_accounts`.
- **Bott is retired** once 16a–16e are live. Its repository keeps its code; nothing is
  migrated from its database.
- **Not done in this phase:**
  - online payment links (a payment provider is still to be chosen);
  - order status for orders keyed at the till;
  - one inbox serving several branches (since done: ADR 0039, stages 16f–16g).
