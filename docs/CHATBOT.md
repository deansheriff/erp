# Chat bot

Phase 16 (ADR 0038): the restaurant chat bot, absorbed from bott into the ERP. It
answers customers in Chatwoot from the POS's menu, hours and delivery zones and the
knowledge files, takes orders into the till's Incoming queue, and hands chats to people
when it should. Permissions are in `docs/PERMISSIONS.md`, and the screens in
`docs/SCREENS.md`.

## Stages

| Stage | What it builds | State |
|---|---|---|
| 16a | Setup and knowledge | Built |
| 16b | The bot answers | Built |
| 16c | Orders in the chat | Built |
| 16d | The Chatwoot panel | Built |
| 16e | Customer data, analytics and keeping | Built |
| 16f | Inboxes with several branches (ADR 0039) | Built |
| 16g | Choosing the branch in the chat (ADR 0039) | Built |

## Tables

| Table | What it holds |
|---|---|
| `chatbot_settings` | One row: the switch (on, paused, off); the Chatwoot address, browser address and account; the bot token and webhook secret, encrypted, with their last four characters; handoff keywords by category and the phrases that ask for a person; the turn limit, confidence, daily AI spend cap and keeping period; the greeting, holding, accepted and rejected messages. |
| `chatbot_inboxes` | Each Chatwoot inbox the bot answers: its number and name. |
| `chatbot_inbox_branches` | The branches each inbox answers for (ADR 0039), in the order the bot lists them, each with the Finance bank account given to customers who pay by transfer (none: pay on collection only) and the Chatwoot team its handoffs go to (none: unassigned). |
| `chatbot_knowledge_files` | Knowledge files by name, with the current version, and who deleted one and when. |
| `chatbot_knowledge_versions` | Every version's text, its SHA-256, a note, who saved it and when. |
| `chatbot_knowledge_passages` | The current version split at headings into passages of about 900 characters, with a full-text index (headings weigh more). Deleted files have none. |
| `chatbot_conversations` | Each Chatwoot conversation the bot has seen: its contact, inbox and branch, whether the bot is active or has handed it off (why and when), its turn count and last status. |
| `chatbot_messages` | The bot's copy of each conversation's messages (in and out, private or not). |
| `chatbot_turns` | Each decision: the question, the reply or handoff and its reason, the passages and tool calls used, confidence, cost and model. Playground runs are marked as dry runs. |
| `chatbot_webhook_events` | What arrived from Chatwoot and what became of it (accepted, ignored, duplicate, rejected, error), never the text. |
| `chatbot_usage` | Every AI call: provider, model, purpose, tokens and cost in US dollars. |
| `chatbot_notices` | Messages telling a customer their order was accepted or rejected: waiting, sent or failed (after five tries). |
| `chatbot_agent_tokens` | Each person's own Chatwoot access token, encrypted, with who Chatwoot says they are. |
| `chatbot_panel_links` | One-time codes that link a panel: the code, its secret's hash, who confirmed it and when, and when it was used (ten minutes). |
| `chatbot_panel_sessions` | Linked panels: the bearer token's hash, its CSRF token, the browser, when it was made and last used, and when it was signed out. |
| `chatbot_contacts` | What the bot remembers about a Chatwoot contact: name, phone (never sent to the AI), language, preferences, notes and the last five chat summaries. |

## Turning it on (16a)

1. **Assistant → Settings** (a Super Administrator): the provider, model and key, and
   tick **Customer chats** under what may leave the system, then accept. Customer chats
   are what customers write, what the bot remembers about them (never the phone),
   knowledge passages, and the menu, hours, zones and order results.
2. **POS setup:** the branches the bot answers for are restaurants, with their menu,
   hours and delivery zones.
3. **Chat bot → Settings → Connection** (`chatbot.settings.manage`):
   - Chatwoot's address as the ERP reaches it, and as browsers reach it (https);
   - the account number;
   - the agent bot's access token and webhook secret (Chatwoot → Settings →
     Integrations → Agent Bots). They're encrypted and never shown again; leave them
     blank to keep them.
   - **Test connection** checks that Chatwoot answers and accepts the token. (It asks
     for a conversation that doesn't exist: 404 means the token was accepted, 401 that
     it wasn't. Reasonable, not a documented contract.)
   - Paste the **webhook URL** shown into the agent bot in Chatwoot.
4. **Branch inboxes:** link each Chatwoot inbox (its number from Chatwoot) to the
   branches it answers for (ADR 0039). With one branch, every chat gets that branch.
   With several, the bot asks the customer which (16g). For each branch:
   - the bank account for transfers, or none for pay on collection only. Transfer
     accounts come from Finance → Bank accounts, with the bank, number and name filled
     in;
   - the Chatwoot team its handoffs go to (the team's number from Chatwoot → Teams), or
     none to leave them unassigned.

   Only restaurant branches can be linked, each once per inbox; a branch may be in
   several inboxes. **Add a branch** and **Remove** change the rows before you save.
5. **Rules and messages:** the handoff keywords and phrases, limits and messages. The
   order messages may use `{number}`, and the rejected one `{reason}`.
6. **The switch** (`chatbot.bot.switch`): On needs the connection, an inbox and customer
   chats accepted. Paused and Off always work.
   - **On:** the bot answers pending chats.
   - **Paused:** it does nothing, and chats stay pending.
   - **Off:** no answers and no AI calls; new chats go to people.

## Knowledge (16a)

Chat bot → Knowledge (`chatbot.knowledge.manage`).

- **Files** are Markdown, named like `faq.md`. Each save is a version; the bot uses it
  at once. Start each topic with a heading: each heading and its text is a passage
  the bot can find.
- **Versions:** open an old one to see what changed since and its preview; **Make this
  the current version** saves its text as a new version.
- **Delete** stops the bot using a file at once; **Restore** brings it back; **Delete
  forever** removes it with every version.
- **Try the search** shows the passages the bot would read for a question.
- **Prices in knowledge are never trusted.** The bot quotes prices only from the menu
  and fees only from the zones.

### Importing a document

PDF, Word (`.docx`), `.txt` or `.md`, up to 10 MB.

1. Choose the file and, optionally, a name to save as.
2. It's converted to Markdown and opened in the editor. **Nothing is live yet.**
3. Check the headings, lists and tables, then **Save version**.

- **Word:** headings become headings, lists become lists, tables become tables.
- **PDF:** text is re-flowed into paragraphs. Columns and tables can't be fully
  recovered, so the editor says so. Only the first 300 pages are read.
- **Questions:** a short line ending in "?" becomes a heading, so each question and its
  answer is its own passage.
- **Refused:** scanned PDFs (no text), password-protected PDFs, old `.doc` files, other
  Office files, and Word files that unpack too large.
- **The upload itself isn't kept;** only the text you save.

## The bot answers (16b)

1. **Chatwoot posts** each message to `/webhooks/chatwoot`. The ERP checks the signature
   (an HMAC of the timestamp and raw body with the webhook secret, within five
   minutes), keeps the message, answers 200 and queues the work for a Celery worker.
   Duplicates are ignored, and more than 12 messages a minute in one conversation are
   too (confirm).
2. **The worker answers** only an incoming message from a contact in a **pending**
   conversation. Once a person owns it (open, snoozed, resolved) the bot stays silent;
   set back to pending, it starts again with a fresh turn count.
3. **The switch:** Paused does nothing. Off sets new chats to open, with no AI calls.
4. **Handed to people before the model runs:**
   - the inbox isn't linked to a branch (an inbox with several branches asks instead:
     see below);
   - the daily AI cap is reached;
   - a handoff keyword (refund, complaint, allergy, food poisoning, legal) as a whole
     word, or asking for a person;
   - the turn limit is reached.
5. **Answering:** the top 4 knowledge passages, the last 10 messages and what the bot
   remembers about the customer go to the model, which may call:

   | Tool | What it reads, for the inbox's branch |
   |---|---|
   | `menu_lookup` | Products by name or section at the branch price (VAT included), whether available now, and their options |
   | `delivery_check` | Whether an area is in one of the branch's zones, with the fee and minimum |
   | `opening_status` | Open now, today's hours, closed dates ahead, when it next opens |
   | `order_status` | The orders this bot took for the chat's phone (from 16c) |

   The tools act as the **Restaurant bot** service account from POS Setup, so the bot
   can't be switched on until it's set up.
6. **Handed to people after the model:** a ₦ amount no tool returned, the model saying it
   can't answer, or confidence below the threshold.
7. **A handoff:** the holding message to the customer, the chat set to open, a private
   summary note (🚩 for refund, complaint, allergy, food poisoning and legal) and, when
   the knowledge covers it, a private suggested reply.
8. **Memory:** when a chat is resolved, a one- or two-sentence summary is added to the
   customer's memory.
9. **The first reply** in a chat starts with the greeting.

**AI calls** go to the provider in Assistant → Settings, only while *Customer chats* is
accepted. Each call is recorded with its cost and audited (provider, model, purpose and
the kind of data, never the text). At the daily cap every new message goes to people.

**Prices** for the cap, US dollars per million tokens (input / output), from the
providers' published prices on 2026-12-06 (confirm): Claude Opus 5.5 $4 / $20, Sonnet 5.5
$2 / $10, Haiku 5.5 $0.10 / $0.50, Fable 5.2 $8 / $40; OpenAI and Gemini as bott priced
them. An unknown model is priced at $10 / $50, so the cap errs on the safe side.

## Orders in the chat (16c)

1. **The bot takes the order:** it checks each item with `menu_lookup` (and the address
   with `delivery_check`), asks for anything missing (quantities, options, takeaway or
   delivery and the address, how they'll pay, a phone number when the chat has none),
   then reads the order back with prices, fees and the total.
2. **Only after the customer says yes** does it call `place_order`, which sends the
   order to the branch's Incoming queue as the Restaurant bot, with its own id
   (`chatwoot-{conversation}-{n}`), so a resend can't make a second order.
3. **The POS's rules still apply:** a closed branch, an unavailable product, a delivery
   below its zone's minimum, or a delivery paid on collection is refused, and the bot
   tells the customer why.
4. **Paying:**
   - **On collection:** takeaway only. It becomes an open order in the till's Tabs.
   - **Bank transfer:** the bot gives the inbox's transfer account and asks for the
     **transfer receipt** (a screenshot or PDF) in the chat. The order is sent only
     once a receipt has arrived, and the receipt goes with it:
     - it's fetched from Chatwoot's own address only (PNG, JPEG, WebP or PDF, up to
       10 MB) and kept through the files service as a *Transfer receipt* on the bot
       order (kept six years, to confirm);
     - a receipt that can't be read is set aside, and the bot asks for another;
     - the cashier sees it in the till's Incoming queue once it's been scanned, checks
       the amount and account, and enters the reference to accept. The bot doesn't
       check receipts.
5. **The customer is told** when a cashier accepts or rejects (with the reason), with
   the messages from Rules and messages. The message is written with the cashier's
   decision and a worker sends it within a minute.
6. **Order status:** the bot reports the orders it took for the chat's phone.



- **Chat bot → Overview** (`chatbot.report.read`): the switch; today's chats, answered
  and handed off, and spend against the cap; handoffs by reason; unanswered questions;
  each branch; whether Chatwoot's messages are arriving and any rejected signatures;
  the latest turns. Playground runs aren't counted.
- **Chat bot → Playground** (`chatbot.playground.use`):
  - **Ask the bot:** a branch, an optional name and phone, and a message. Shows the
    reply, confidence, language and cost, and why (passages and tool calls).
  - **Simulate a chat:** a short conversation (`Customer:` / `Bot:` lines), with the
    real rules or always a handoff, and a tick for "the customer has sent a transfer
    receipt" (the Playground can't attach files). Shows what would happen: the message
    to the customer, a handoff in Chatwoot, or the order the bot would send to the till.
  - The AI calls are real and count toward the cap. Nothing is sent to Chatwoot, and
    orders are priced and checked by the POS, then undone.

## Inboxes with several branches (16f–16g)

ADR 0039. One WhatsApp number (one Chatwoot inbox) can serve several branches.

1. **Before a branch is chosen,** the bot answers general questions from the knowledge
   files. Its instructions list the inbox's branches and say that the menu, prices,
   hours, delivery and orders need a branch.
2. **Choosing:** the bot asks, listing the branches; the customer answers with a name or
   number, and the bot calls `choose_branch`. A branch the inbox doesn't serve is refused
   and the list given again. The chat's branch is set, and it's remembered for the
   customer. The tool returns that branch's transfer account.
3. **Tools without a branch:** `menu_lookup`, `delivery_check`, `opening_status` and
   `place_order` answer "ask the customer which branch first", with the list.
   `order_status` finds the bot's orders by phone, whatever the branch.
4. **Switching:** the customer can change branch until they order in that chat. After an
   order, a change hands the chat to people ("Another branch after ordering").
5. **Returning customers:** the bot suggests the branch they chose last time ("Lekki
   again?"); the customer confirms or picks another.
6. **Handoffs:** the private note names the branch, or "Branch not chosen yet". A chat
   with a branch is assigned to that branch's Chatwoot team in this inbox, if it has one.
   Before a branch is chosen it stays in the inbox, unassigned.
   - **Risk:** some Chatwoot versions don't let an agent bot assign teams. The handoff
     happens anyway, and the note adds "Couldn't assign the team: …" so people see it.
7. **Elsewhere:**
   - **Playground:** "Ask the customer (inbox …)" runs as a chat in that inbox before a
     branch is chosen, and says which branch the customer chose.
   - **Analytics:** turns before a choice count under "Branch not chosen"; a chat that
     went on to choose counts under its branch.
   - **The Chatwoot panel** shows the chat's branch, or "Branch not chosen yet", and its
     suggested replies know the branch list.
   - **Customers:** a customer's page shows "Last branch". Delete memory deletes it.
- **Not done:** agents can't change a chat's branch from the panel, and an inbox with
  several branches has no default branch.

## Customer data, analytics and keeping (16e)

**Chat bot → Customers** (`chatbot.customer.manage`, Bot Managers):
- search by name or phone; phones are shown masked (0803 *** 4412);
- a customer's page: what the bot remembers, their orders through the bot, and their
  chats with the transcripts kept;
- **Delete memory only:** name, phone, language, preferences, notes and summaries. Their
  chats stay until they're past the keeping period.
- **Delete all stored data:** the memory and every conversation the bot kept for them
  (messages, the bot's turns, conversation records, webhook events and waiting notices).
- The audit log records counts only, never what was erased. Chatwoot keeps its own copy:
  delete it there too for an erasure request.

**Chat bot → Analytics** (`chatbot.report.read`): a period (today, this week, this month,
last month, or dates) and a branch:
- chats, answered by the bot, handed to people, orders taken (accepted, rejected,
  waiting) and AI spend;
- handoffs by reason (red-flagged), unanswered questions, AI spend by day against the
  cap, and each branch;
- each table as CSV. A value that a spreadsheet would read as a formula (starting `=`,
  `+`, `-` or `@`) is written with a leading `'`, since questions come from customers.
- Playground runs aren't counted, and only what's still kept is.

**Keeping** (a nightly task at 02:10): transcripts, the bot's turns (with their passages
and tool calls), webhook events and sent or failed notices older than the keeping period
(90 days, to confirm) are deleted, with the counts audited. Customer memory stays until
deleted; AI usage stays for the spend history; expired panel codes go after a day.

## Defaults (confirm before go-live)

| Setting | Default |
|---|---|
| Switch | Off |
| Turn limit | 6 bot turns, then a person |
| Confidence | below 0.6 hands off |
| Daily AI spend cap | $5 |
| Keeping chats | 90 days |
| Webhook rate limit | 12 messages a minute per conversation |
| Handoff keywords | refund, complaint, allergy, food poisoning, legal (bott's lists) |
| Asking for a person | human, real person, manager, customer care, an agent… |
| Messages | bott's greeting and holding message; "Your order {number} is accepted and on its way to the kitchen."; "Sorry, we couldn't take order {number}: {reason}." |
