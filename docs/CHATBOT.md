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
| 16b | The bot answers | Planned |
| 16c | Orders in the chat | Planned |
| 16d | The Chatwoot panel | Planned |
| 16e | Customer data, analytics and keeping | Planned |

## Tables

| Table | What it holds |
|---|---|
| `chatbot_settings` | One row: the switch (on, paused, off); the Chatwoot address, browser address and account; the bot token and webhook secret, encrypted, with their last four characters; handoff keywords by category and the phrases that ask for a person; the turn limit, confidence, daily AI spend cap and keeping period; the greeting, holding, accepted and rejected messages. |
| `chatbot_inboxes` | Each Chatwoot inbox the bot answers: its number and name, the restaurant branch it answers for, and the Finance bank account given to customers who pay by transfer (none: pay on collection only). |
| `chatbot_knowledge_files` | Knowledge files by name, with the current version, and who deleted one and when. |
| `chatbot_knowledge_versions` | Every version's text, its SHA-256, a note, who saved it and when. |
| `chatbot_knowledge_passages` | The current version split at headings into passages of about 900 characters, with a full-text index (headings weigh more). Deleted files have none. |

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
4. **Branch inboxes:** link each Chatwoot inbox (its number from Chatwoot) to the branch
   it answers for, with the bank account for transfers, or none for pay on collection
   only. Transfer accounts come from Finance → Bank accounts, with the bank, number
   and name filled in. Only restaurant branches can be linked.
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

## Defaults (confirm before go-live)

| Setting | Default |
|---|---|
| Switch | Off |
| Turn limit | 6 bot turns, then a person |
| Confidence | below 0.6 hands off |
| Daily AI spend cap | $5 |
| Keeping chats | 90 days |
| Handoff keywords | refund, complaint, allergy, food poisoning, legal (bott's lists) |
| Asking for a person | human, real person, manager, customer care, an agent… |
| Messages | bott's greeting and holding message; "Your order {number} is accepted and on its way to the kitchen."; "Sorry, we couldn't take order {number}: {reason}." |
