# ADR 0042: Customer conversations inside the ERP, through Chatwoot

- **Status:** proposed (2026-12-20)
- **Builds on:** ADR 0038 (the restaurant chat bot and the Chatwoot panel), ADR 0039
  (inboxes shared by several branches)

## Context

Staff already talk to customers in Chatwoot. The ERP only joins in through the chat
bot and its panel tab. The owner wants staff to read and answer customers from inside
the ERP (and the phone app), next to the customer's orders and invoices, without
giving up Chatwoot.

## Decisions agreed with the owner (2026-12-20)

1. **Who sees what: by branch.**
   - Each Chatwoot inbox the ERP shows is given one or more branches.
   - Staff see a conversation when they work at one of its branches.
   - People with all-branch access see every conversation.
   - A shared inbox's chat counts for the branch the customer chose (ADR 0039). Until
     the customer chooses, it counts for all the inbox's branches.
   - An inbox with no branch is seen only by people with all-branch access.
2. **Both work.**
   - Staff can reply from the ERP or from Chatwoot.
   - Chatwoot stays the source of truth. The ERP keeps a copy, kept in step by
     Chatwoot's webhooks and a regular check for missed events.
3. **Channels at first:** WhatsApp, Instagram and Facebook messages, and website live
   chat. Email is left for later.
4. **WhatsApp after 24 hours: approved templates.**
   - Free typing is locked once 24 hours have passed since the customer's last message.
   - Staff pick one of the inbox's WhatsApp-approved templates (read from Chatwoot)
     and fill in its blanks.

## Design

**A new module, `app/modules/conversations`.**
- It reuses the chat bot's Chatwoot connection (address, account, webhook).
- It reuses each person's own Chatwoot access token (`ChatbotAgentToken`). Replies
  therefore go out under the person's own name, and Chatwoot's own access rules still
  apply.
- Someone without a saved token can read but not reply. The reply box asks for the token
  there and then.

**Inboxes and branches.**
- A settings screen lists the account's Chatwoot inboxes with their channel.
- For each inbox it sets:
  - whether the ERP shows it;
  - its branches.
- The bot's inboxes (ADR 0039) keep their branch list. The same list is used here, so
  a branch is set once.

**Reading Chatwoot (decided while building 19a).**
- The copy is read with one **reading token**, saved in Conversations settings. It must
  be a Chatwoot administrator's: agents' and the bot's tokens can't list every inbox.
  It is checked when saved (Chatwoot's profile must say administrator), stored
  encrypted, and only its last four characters are ever shown.
- Replying (19b) still uses each person's own token, as above.

**The copy.**
- Tables:
  - conversations: Chatwoot id, inbox, contact, status, who it is assigned to, team,
    the branch, the customer's last message time;
  - messages: incoming, outgoing and private notes, plus attachments' links.
- Webhooks: `message_created`, `message_updated`, `conversation_created`,
  `conversation_status_changed`, `conversation_updated`.
  - They come to their own address, `/webhooks/chatwoot/conversations/<key>`. The key
    is a random secret made on the settings screen; a wrong key gets 404. Chatwoot's
    account webhooks aren't signed, so the key is the proof.
  - The body is never trusted. It only names a conversation; the ERP then reads that
    conversation from Chatwoot with the reading token. A forged call can at most make
    the ERP re-read a chat.
- A Celery job every 2 minutes reads recent changes, inbox by inbox, to catch missed
  webhooks. Check now on the settings screen runs it at once.
- The first time, the last 30 days (to confirm) are copied.
- Attachments are not copied. The ERP fetches them from Chatwoot when someone opens
  them, after checking that person may see the chat. Only Chatwoot's own address is
  fetched; photos show inline, anything else downloads.
- Inboxes of the "API" kind (often a WhatsApp provider's) may be shown too, labelled
  "Other (API)". Email, SMS and Telegram are listed as "Not supported yet".

**Who sees which chat.**
- A chat in an inbox with one branch belongs to that branch.
- In an inbox shared by several branches, it belongs to the branch the customer chose
  with the bot (ADR 0039). Until they choose, every branch of the inbox sees it, marked
  "Branch not chosen yet".
- An inbox shown with no branch is seen only by people with the all-branches
  permission.
- A person's branch is their HR employee record's branch.

**Permissions (built in 19a).**
- `conversations.chat.read`: see your branch's conversations.
- `conversations.all_branches.read`: see every branch's conversations.
- `conversations.settings.manage`: the settings screen.
- All three are sensitive: chats hold customers' names, numbers and messages.
- Roles:
  - a new **Conversations Manager** template has all three;
  - **Chat Agent** gains `conversations.chat.read`;
  - **Auditor** reads both, as it reads everything;
  - the **Organization Administrator** has all three.
- `conversations.chat.reply` (19b, sensitive): answer the chats you can read. The
  Organization Administrator, Conversations Manager and Chat Agent have it.

**Replying (19b, decided with the owner 2026-12-23).**
- **A reply takes the chat over:** it opens the chat, stops the bot, and assigns the chat
  to the sender if nobody has it. A private note changes nothing.
- **Anyone who may reply can assign:** to themselves, to nobody, or to a colleague who may
  reply, saved a Chatwoot token and can see that chat.
- Replies go out with the person's own Chatwoot token. If Chatwoot refuses or is down,
  nothing is saved and the words stay in the box. If the message went but the take-over
  didn't, the page says so and the message isn't sent twice.
- Files: photos, PDF, Word, Excel, audio and MP4, up to 15 MB (5 MB for a WhatsApp photo;
  both to confirm). They are checked and scanned like every upload, then passed on, not kept.
- WhatsApp closes for free typing 24 hours after the customer's last message, also on the
  server. Templates (19c) take its place; private notes still work.
- A message Chatwoot couldn't deliver is marked "Not delivered".
- An open chat asks for changes every 5 seconds and the list every 20, without touching
  what someone is typing. Enter makes a new line; only Send sends.

**WhatsApp templates (19c, decided with the owner 2026-12-23).**
- Templates only reopen chats with customers who already wrote. Starting a chat with
  someone who never wrote isn't offered.
- **A manager chooses which templates staff may send,** per WhatsApp inbox, in
  Conversations settings. A newly approved template starts switched off.
- They are offered only once the 24 hours have passed. Before that staff type freely.
- The list comes from Chatwoot, which copies it from Meta or Twilio. Templates are written
  and approved there, not in the ERP.
- A template whose header is a photo, video or document can't be sent from the ERP:
  Chatwoot needs a public link to the file, and the ERP's files are private. Settings says
  to send those from Chatwoot. The same goes for carousels, forms and sign-in codes.
- Staff fill in the blanks and see the finished message first. Each blank shows WhatsApp's
  example, or the words around it. New lines, straight quotes and angle brackets don't
  survive WhatsApp and Chatwoot, so they are tidied before the preview.
- Sending one takes the chat over, as any reply does. Typing stays closed until the
  customer answers.
- A template Meta pauses or removes stops being offered at the next check, and keeps its
  switch in case it comes back.
- An "API" inbox in Chatwoot has no template list and no 24-hour lock in the ERP.

**The customer side panel (19d, decided with the owner 2026-12-24).**
- **Matching:** on WhatsApp, a number that belongs to exactly one active customer links by
  itself, because WhatsApp proves the number. On every other channel, or when several
  customers match, the panel only suggests matches (by phone or email) and staff confirm:
  website visitors type their own details and could give someone else's.
- **POS orders:** everyone who can read the chat sees the customer's recent orders, from
  every branch, each marked with its branch.
- **Invoices and what they owe:** only people who can already read sales in Finance
  (`finance.sales.read`).
- **Linking, unlinking and adding a customer** (a name with a phone or email, as at the
  till) need `conversations.chat.reply` on that chat. All are audited.

Agreed when the designs were approved (2026-12-25):
- A link a person makes belongs to the Chatwoot contact, so it holds for all their chats.
- A link a person removed isn't made again by itself.
- Everyone who can read the chat sees what the bot remembers, to read only. Editing it
  stays in the Chatwoot panel, and deleting it in the bot's Customer data page.

How it's built:
- `conversation_contact_links` keeps only what a person decided: a customer, or no
  customer when they removed the link. The WhatsApp match is worked out each time, on
  WhatsApp chats only, so it stops by itself if a second customer gets the number.
- Numbers are compared whole, in one form (`0803…`, `+234803…`), so a foreign number
  never matches a Nigerian one with the same last ten digits.
- Orders are the POS sales with that customer on them. A sale where the cashier picked no
  customer isn't shown.
- The panel shows the latest 5 orders and 5 invoices (unpaid first), and the bot's last 2
  chat summaries.

**The phone app (19e, decided with the owner 2026-12-25).**
- **Where:** in the Chat tab, which gets a Team / Customers switch for people who may read
  customer chats. The bottom bar keeps its five tabs, and the tab's number counts both.
- **What:** everything the web does except the settings: reply, private notes, photos and
  files, templates, assign, resolve and reopen, and the customer panel with linking and
  adding a customer.
- The number counts open chats still waiting for staff to answer that are the person's own
  or nobody's.
- `/api/v1/conversations` calls the same services as the web, so the same rules hold.
- The phone never talks to Chatwoot. Photos and files come through the ERP with the
  phone's sign-in.
- Tapping a notification about a chat opens that chat.
- If the phone gets no answer after sending, it says the message may have gone and to check
  the chat, so nobody sends it twice.

**Notifications (19b).**
- A new customer message in a chat assigned to you rings in the ERP (with sound and a
  pop-up, as other notifications do) and on the phone. So does being given a chat.
- An unassigned chat that needs a person tells everyone who may reply at its branch, once
  per wait. If the branch isn't chosen yet, that is everyone at the inbox's branches.

## Phases

| Phase | What | Screens (Stitch first) |
| --- | --- | --- |
| 19a | Settings (inboxes, branches), the copy and its sync, the conversations list and a read-only chat, permissions | Conversations settings; Conversations list with chat |
| 19b | Replying under your own name, private notes, images and files, assign, resolve and reopen, notifications | The chat's reply box, assign and status controls |
| 19c | The WhatsApp 24-hour window and approved templates | The template picker |
| 19d | The customer side panel: match or link the contact to an ERP customer; recent invoices and POS orders; the bot's memory of them | The side panel |
| 19e | The phone app: list, chat, reply, templates, push | Phone list and chat |

## Not decided yet (asked before the phase that needs it)

- How long the copy is kept. For now there is no limit, and a chat deleted in Chatwoot
  stays in the copy. "Copy the last days" only sets how far back the first copy
  reaches.

## Consequences

- Chatwoot stays required. If it is down, the ERP shows the last copy and replying
  waits.
- Every replying staff member needs a Chatwoot agent seat and their own token.
- Email can be added later as another channel without changing this design.
