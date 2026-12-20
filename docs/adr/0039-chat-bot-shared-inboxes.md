# 0039: Chat bot inboxes shared by several branches

Status: accepted and built (Phase 16, stages 16f–16g), decisions confirmed 2026-12-09. Amends ADR 0038.

## Context

ADR 0038 linked each Chatwoot inbox to exactly one restaurant branch. The branch decides
the menu, prices, hours, delivery zones, the transfer account and where orders go. It
listed "one inbox serving several branches" as not done.

A restaurant with one WhatsApp number for every branch needs one inbox to serve several
branches. The product owner settled the rules on 2026-12-09:

- **Choosing the branch.** In an inbox that serves several branches, the bot asks which
  branch, listing them, and the customer picks one. An inbox that serves one branch
  never asks.
- **Which branches.** A Bot Manager ticks the branches each inbox serves. A new branch
  is added by hand.
- **Before a branch is chosen.** The bot answers general questions from the knowledge
  files. It asks for the branch before anything that depends on it: the menu, prices,
  hours, delivery and orders.
- **Switching.** The customer can change branch until they place an order in that
  conversation. A change after an order hands the chat to people.
- **Returning customers.** The bot suggests the branch they chose last time ("Lekki
  again?") and the customer confirms or picks another.
- **Transfers.** Each branch in an inbox has its own transfer account, or none (pay on
  collection only).
- **Handoffs.** Each branch in an inbox can be linked to a Chatwoot team. A handoff is
  assigned to the chosen branch's team, and the private note names the branch.
- **Both kinds.** Inboxes that serve one branch keep working as they do now.

## Decision

**One model for both kinds.** An inbox has a list of branches, each with its own transfer
account and Chatwoot team. An inbox with one branch is a list of one: its chats get that
branch at once, as now. Inboxes with more than one branch ask.

- **The table:** `chatbot_inbox_branches` (inbox, branch, transfer account, Chatwoot team
  id), unique per inbox and branch.
- **The migration:** it moves each inbox's branch and transfer account into one row, then
  drops those two columns from `chatbot_inboxes`. Existing inboxes behave as before.
- **The conversation's branch:** `chatbot_conversations.branch_id`, as now. It is set when
  the inbox has one branch, otherwise when the customer chooses. Until then it is
  empty.
- **Memory:** `chatbot_contacts.last_branch_id` remembers the last branch chosen. It is
  part of the customer's memory, so "Delete memory" deletes it.

**Settings → Branch inboxes.**

- Each inbox is a card with its Chatwoot id and name, and a row per branch it serves:
  the branch, the transfer account, and the Chatwoot team id (optional).
- An inbox needs at least one branch. A branch appears once per inbox, but it may be in
  several inboxes.
- The team id is typed in, like the inbox id. The bot's token can't list Chatwoot's
  teams.

**In the chat (an inbox with several branches):**

1. **No branch yet.** The system prompt lists the inbox's branches and says what
   needs a branch. It includes "last time: Lekki" when the bot remembers one. The model
   answers general questions from the knowledge files, and asks for the branch before
   menu, prices, hours, delivery or orders.
2. **Choosing.** A new tool, `choose_branch(branch)`, takes a name or number from the
   list. It refuses a branch the inbox doesn't serve, and returns the list again. On
   success it sets the conversation's branch and the contact's last branch. The other
   tools then read that branch.
3. **Tools without a branch.** `menu_lookup`, `delivery_check`, `opening_status` and
   `place_order` answer "ask the customer which branch first", with the list.
   `order_status` doesn't need a branch: it finds the bot's orders by phone, as now.
4. **Switching.** `choose_branch` with another branch works while the conversation has
   placed no orders. After an order, it hands the chat to people with the reason "wants
   to change branch after ordering".
5. **The ₦ check.** It is unchanged: an amount must come from a tool in that turn.

**Handoffs.**

- **The team:** when the conversation's branch has a Chatwoot team in this inbox, the
  bot assigns the conversation to it, with the bot token, after setting it open.
- **The note:** the private summary note names the branch, or says "Branch not chosen
  yet".
- **If Chatwoot refuses:** some versions don't let an agent bot assign teams. The handoff
  still happens, and the note adds "Couldn't assign the team: …" so people see it.
- **No branch yet:** a handoff before a branch is chosen isn't assigned to a team: it
  stays in the inbox, unassigned (confirmed 2026-12-09).

**Elsewhere.**

- **Playground:** the branch list adds "Ask the customer (inbox …)" for each inbox with
  several branches. The run starts with no branch, and the model can call
  `choose_branch`.
- **Analytics:** chats with no branch count under "Branch not chosen". The branch filter
  is unchanged.
- **Chatwoot panel:** it shows the conversation's branch, or "Not chosen yet".
- **Customers:** a customer's page shows "Last branch" in what the bot remembers.

## Consequences

- **Data:** one new table and one new column. The migration rewrites existing inboxes as
  lists of one. No business data changes.
- **Inbox settings screen:** redesigned in Stitch for the branch rows.
- **Team assignment** depends on the customer's Chatwoot version letting an agent bot
  assign teams. If it doesn't, the private note makes up for it, and the risk is written
  in `docs/CHATBOT.md`.
- **Not done:** agents can't change a conversation's branch from the panel; an inbox with
  several branches has no default branch.

## Stages

| Stage | What |
|---|---|
| **16f** Inboxes with several branches | The table, migration 0050, Settings → Branch inboxes redesigned with branch rows, transfer accounts and team ids; `where()` reads the conversation's inbox-branch row; one-branch inboxes unchanged. |
| **16g** Choosing the branch in the chat | The system prompt without a branch, `choose_branch`, tools that need a branch, switching until an order, the last branch suggested, team assignment and the branch in handoff notes, the Playground, Analytics ("Branch not chosen"), the panel and the customer page. |
