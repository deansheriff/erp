# Employee app (Phase 14)

The employee-facing phone app: attendance and collaboration first, then the rest of an
employee's own HR. Built with React Native and Expo in `mobile/`, talking to the
`/api/v1` JSON API (ADR 0036). Every screen is designed in Google Stitch before it's
built; the ids below are the `screens.yaml` entries.

## Navigation

A bottom tab bar with **Today**, **Attendance**, **Chat**, **Inbox** and **More**. A tab
shows a count when something is waiting. Everything else opens from Today or More.

## Screens

| Id | Screen | What it does |
|---|---|---|
| `app.sign_in` | Sign in | Email and password, the organisation's name and logo |
| `app.two_step` | Two-step code | The authenticator code, as on the web |
| `app.unlock` | Unlock | Fingerprint or Face ID to open a signed-in app (optional) |
| `app.today` | Today | Clock in/out button with shift and time in, then what's waiting: approvals, unread messages, unacknowledged announcements, leave starting soon; quick actions |
| `app.clock` | Clock in | Shift, geofence status and distance, the offline banner when no signal ("will be sent when you're back online") |
| `app.attendance_history` | My attendance | This week and earlier: in/out times, late, hours, "recorded offline" marks |
| `app.correction_new` | Request a correction | Day, what was missed, reason |
| `app.team_today` | Team today (managers) | Who's in, late, absent or on leave |
| `app.inbox` | Inbox | Notifications newest first, unread marked; each opens its record |
| `app.chat_list` | Chats | Channels, groups and direct messages with unread counts |
| `app.chat_conversation` | Conversation | Messages, mentions, reactions, attachments, read receipts, composer |
| `app.chat_new` | New chat | Direct message or new group |
| `app.chat_details` | Chat details | Members, pinned messages, files, leave group |
| `app.customer_chats` | Customer chats (Phase 19e) | The Customers side of the Chat tab: open, pending and resolved, search and filters |
| `app.customer_chat` | A customer's chat | Messages and photos, reply or private note, files, who has it, resolve |
| `app.customer_template` | Send a template | WhatsApp's approved templates, once 24 hours have passed |
| `app.customer_details` | Customer | Their orders, invoices and what the bot remembers; link or add a customer |
| `app.announcements` | Announcements | The feed; "Acknowledge" badge on those that need it |
| `app.announcement` | Announcement | Full text, attachments, the Acknowledge button |
| `app.announcement_new` | Post an announcement | Title, text, attachments, audience (everyone or chosen departments/branches within the poster's scope), "require acknowledgement" switch |
| `app.announcement_acks` | Acknowledgements | For the poster: who has and hasn't acknowledged |
| `app.leave` | Leave | Balances and my requests with their status |
| `app.leave_new` | Request leave | Type, dates, days counted, note |
| `app.approvals` | Approvals (managers) | Leave, expenses, timesheets and corrections waiting, in one list |
| `app.approval` | Approval | The request and Approve / Reject with a note |
| `app.payslips` | Payslips | By month; tax certificates |
| `app.payslip` | Payslip | Earnings, deductions, net; open the PDF |
| `app.expenses` | My expenses | Claims and their status |
| `app.expense_new` | New claim | Receipt photo from the camera, amount, category, note |
| `app.directory` | People | Search colleagues |
| `app.person` | Colleague | Name, role, department, contact, start a chat |
| `app.me` | Me | Profile summary and links to the rest |
| `app.security` | Security | Signed-in devices and sessions (revoke), password, two-step |
| `app.notification_settings` | Notifications | Quiet hours (off by default) |
| `app.assistant` | Ask about a policy | The policy assistant, when it's switched on |
| `app.more` | More | Leave, pay, expenses, announcements, people, assistant, agents' tasks, settings, sign out |
| `app.tasks` | Tasks (Phase 18g) | Work given to AI agents, by status; tasks left this month |
| `app.task_new` | New task | Choose an agent, say what it should do, add photos |
| `app.task` | A task | The timeline, answering, drafts to confirm, replies to copy or share |

### Web screens added in this phase

| Id | Screen |
|---|---|
| `core.inbox` | Inbox (section 9.15): the same notifications, and the bell shows unread |
| `announcements.list` | Announcements: the feed and, for posters, their posts with acknowledgement counts |
| `announcements.post` | Post an announcement (same fields as the app) |
| `announcements.detail` | Announcement, with who has and hasn't acknowledged for the poster |
| `attendance.settings` (changed) | Adds "Allow offline clock-in" and its time limit |

## Settings (confirm)

- Offline clock-in: off by default; time limit 24 hours (confirm), at most 72.
- Clock-in reminder: 15 minutes before shift start (confirm); 1 to 120, or off.
- Quiet hours: per person, off by default.

## Built so far

### 14a: inbox, notifications, phone sign-in

- **Inbox (section 9.15):** `/notifications` lists a person's notifications (the bell
  shows unread), and `/approvals` lists everything waiting for their decision, live from
  leave, expenses, project timesheets and attendance corrections.
- **Events:** leave, expense, timesheet and correction requests notify whoever may decide
  the current step (worked out with each module's own check), and the requester hears
  the decision. A direct message notifies the other person; in groups and channels only
  a mention does. Titles say who and what, never a message's text.
- **Push:** a worker sweeps pending notifications every 30 seconds (and is nudged after
  each commit) and sends them through Expo to the person's signed-in phones. Quiet hours
  hold the push; the inbox entry stays. A phone that removed the app loses its token.
  Set `KX_EXPO_ACCESS_TOKEN` only if push security is on in the Expo account.
- **Phone sign-in:** `/api/v1/auth/sign-in` and `/api/v1/auth/two-step` create a device
  session (bearer token `kxd_…`). It's listed under Security as "<phone> (Kxmeleon app)",
  can be revoked there, doesn't time out when idle, and lasts `device_session_days`
  (365, confirm). A cookie can't use it, and it carries no CSRF token.
- **API for the app:** `/api/v1/me`, `/me/sessions` (and revoke), `/me/push-token`,
  `/notifications` (list, summary, read, read all), `/me/notification-settings`
  (quiet hours) and `/approvals`.

### 14b: announcements

- **Who may post:** anyone with `announcements.announcement.post`. HR officers, HR
  managers, directors and organisation admins get it for the whole organisation; a role
  granted it at department scope may address only the poster's own departments and those
  under them.
- **Audience:** everyone, or chosen departments and branches (a department includes the
  departments under it). The recipients are fixed when it is posted, so someone who joins
  later doesn't receive older announcements. The poster isn't a recipient.
- **Acknowledgement:** the poster decides per post. Recipients see "Acknowledge" in the
  feed and on the announcement; only the poster sees who has and hasn't acknowledged.
- **Notifications:** each recipient gets "Announcement: <title>" from the poster (with
  "please acknowledge" when asked), in the inbox and as a push.
- **Attachments:** optional, PDF, image or Office document up to 25 MB, visible to the
  poster and the recipients. A withdrawn announcement disappears for recipients.
- **Web:** `/announcements` (all, to acknowledge, mine), `/announcements/new` and
  `/announcements/{id}`.
- **API for the app:** `/api/v1/announcements` (feed and post), `/audience` (what the
  poster may choose), `/{id}`, `/{id}/acknowledge` and `/{id}/acknowledgements`.

### 14c: offline clock-in and the clock-in reminder

- **Setting:** Attendance → Settings → Phone app. "Allow offline clock-in" is off by
  default; when on, a clock event stored on the phone is accepted within the limit the
  admin sets (24 hours by default, 1 to 72, confirm). Later than that, the person is
  told to request a correction.
- **What's kept:** the phone's time (a phone up to 5 minutes fast is taken as now,
  confirm), marked "recorded offline" on the timesheet, Team today and in the app. The
  geofence is checked when the phone had a location and skipped when it didn't. A photo
  is still needed where the branch asks for one.
- **Sent twice:** each stored event carries an id the phone chooses, so a resend returns
  the same record instead of clocking twice. A stored clock-in can't land before a
  clock-out already made that day; the person requests a correction instead.
- **Reminder:** a push "Time to clock in" (with the shift and its start) goes 15 minutes
  before the shift (1 to 120, confirm; can be switched off), once per person and day, only
  to people with a sign-in who haven't clocked in and aren't on leave or a public holiday.
  The worker checks every minute.
- **API for the app:** `/api/v1/attendance/today` (the day, the branch's geofence, whether
  offline clock-in is allowed), `/clock` (multipart: `action`, location, `photo`, and
  `recorded_at` with `event_id` for a stored event), `/days?month=YYYY-MM`,
  `/corrections` and `/team`.

### 14d: the app (first part)

The Expo app in `mobile/` (Expo SDK 58, Expo Router, TypeScript). How to run and build it
is in [mobile/README.md](../mobile/README.md).

- **First launch:** the person enters the organisation's address once (HTTPS is assumed;
  plain HTTP only for a local development address). The app checks it against
  `/api/v1/organisation` and shows the organisation's name and mark from then on.
- **Sign-in:** email and password, then the two-step code (or a recovery code) when the
  account uses it. The device session token is kept in the phone's secure store; a 401
  from the server (revoked or expired) signs the app out.
- **Unlock:** optional fingerprint or Face ID, switched on under More or Security. It is
  asked for when the app opens, and again after more than a minute in the background.
- **Push:** after sign-in the app asks for permission and sends its Expo push token to
  `/me/push-token` (cleared on sign-out). A tapped notification opens what it's about.
  Push needs the app linked to an Expo project (`eas init`), which adds the project id.
- **Clocking:** the location is taken when the person clocks in or out and compared with
  the branch's geofence on screen; the server decides. Where the branch asks for a photo,
  the front camera opens. Without signal, and when offline clock-in is switched on, the
  event is kept on the phone (time, location, photo, an id) and sent oldest first as soon
  as the phone is back online; anything refused is shown with a link to request a
  correction.
- **Screens built:** setup, sign in, two-step, unlock, Today, Attendance (today and week
  by week), clock in, request a correction, team today, Inbox, approvals (the list; each
  opens on the web until 14e), announcements (feed, announcement with attachments and
  Acknowledge, post, acknowledgements), Me, Security, Notifications (quiet hours), More.
- **Not yet:** posting attachments from the app (post on the web), deciding approvals,
  leave, payslips, expenses and people (14e), chat and the assistant (14f). The app icon
  and splash are still Expo's placeholders.

### 14e: leave, approving, payslips, expenses and people

- **Leave:** this year's balances, my requests with their status and who has them, and
  cancelling (as on the web, leave that has started is cancelled by HR). Requesting shows
  the days it uses as the dates are chosen, with public holidays that aren't counted and
  whether a sick note is needed; the sick note can be photographed afterwards.
- **Approving:** each item in Approvals opens with what the module says about it (dates
  and days, claim lines with their receipts, timesheet entries, the times asked for
  against those recorded) and Approve / Reject, plus Send back for expenses. Each module's
  own rules apply, including whether a note is needed and who may decide.
- **Payslips:** by month from paid payroll runs, each with earnings and deductions as
  printed on the PDF, the year so far, and the PDF; tax certificates by year.
- **Expenses:** my claims and advances with their status and lines. A quick claim is one
  line from a receipt photo (camera or photos): amount, category, date and what it was,
  sent for approval at once, or a reason when there's no receipt above the category's
  amount. Claims with several lines, drafts and advances are made on the web.
- **People:** the colleague directory with the same fields and scope as on the web (name,
  position, department, branch, work email), searchable, with an email button.
- **Today:** quick actions for requesting leave and claiming an expense, and approved
  leave starting in the next week under "Waiting for you".
- **API for the app:** `/api/v1/leave` (and `/preview`, `/{id}/cancel`,
  `/{id}/certificate`), `/api/v1/approvals/{kind}/{id}` (GET the request, POST the
  decision), `/api/v1/payslips` (and `/{id}`), `/api/v1/expenses` (and `/categories`,
  `/claims`, `/{id}`, `/{id}/cancel`) and `/api/v1/people` (and `/{id}`).

### 14f: chat and the policy assistant

- **Chat tab:** channels, groups and direct messages with unread counts, searchable and
  filtered (unread, people, groups); the tab shows how many have unread messages.
- **A conversation:** messages with mentions highlighted (yours stand out), attachments
  that open on the phone, reactions, the pinned message, and "Seen by" under your last
  message (a count in channels). Hold a message to react, edit it (within the edit
  window), pin it or delete it, with the same rules as the web. Photos can be taken or
  chosen and sent; other files are sent from the web. Read-only channels say so instead
  of showing the composer.
- **New chat and details:** a direct message to anyone who can use chat (one
  conversation per pair), or a named group; details list members, pinned messages and
  files, and let group admins rename the group and remove people; anyone can leave a
  group. A colleague's page has a Message button.
- **Live:** the app keeps one connection to `/ws/chat`, signed in with the device token
  (`Authorization: Bearer kxd_…`). The Origin check stays for the browser's cookie; a page
  elsewhere can't attach the token, so the phone's connection isn't checked against an
  Origin. It still only carries "something changed in conversation X", never message text,
  and closes when the session is revoked. The app reconnects after a drop, waiting longer
  each time, and at once when it comes back to the foreground.
- **Ask about a policy:** the same assistant as on the web, answering only from the policy
  documents HR has added, with the quotes it relied on checked against them, a warning when
  an answer couldn't be checked, this month's use against the cap, and past questions. It
  says so when the assistant is switched off.
- **API for the app:** `/api/v1/chat` (list, `/people`, `/direct`, `/groups`, `/{id}`,
  `/{id}/messages` (GET with `before`/`after`, POST multipart), `/{id}/messages/{m}/react`,
  `edit`, `delete`, `pin`, `/{id}/read`, `/{id}/rename`, `add`, `remove`, `admin`, `leave`)
  and `/api/v1/assistant` (overview, ask, a past answer). `/api/v1/people` now includes
  each colleague's `user_id`, to start a chat.

### 18g: agents' tasks

- **More → Tasks**, for people who may give tasks, with how many wait for them. Give a
  task with up to five photos, follow it, answer the agent, confirm or discard its drafts
  (line items are edited on the web) and copy or share its replies. Details in
  `docs/AGENTS.md`.
- **Chat:** an agent's card shows under its message; a link to a task opens it in the
  app, other links on the web. A notification about a task opens the task.
- **API for the app:** `/api/v1/agents` (`summary`, `tasks`, `tasks/{id}` and its
  actions, `drafts/{id}/confirm` and `discard`).

### 19e: customer chats

- **Chat tab:** staff who may read customer chats get a Team / Customers switch. Everyone
  else sees the tab as before. Its number is unread team chats plus open customer chats
  still waiting for an answer that are the person's own or nobody's.
- **A chat** asks the ERP for changes every 5 seconds while it's open, the list every 20.
  Photos and files come through the ERP with the phone's sign-in, never from Chatwoot.
- **Replying** needs the person's own Chatwoot access token, asked for once. After
  WhatsApp's 24 hours the reply box offers the approved templates instead.
- **Files:** photos from the camera or library, or a document up to 15 MB. Choosing
  documents uses `expo-document-picker`, so phones need a build made after 19e.
- **No answer after sending** (the wait is 2 minutes) says the message may have gone and to
  check the chat first.
- **Notifications** about a customer chat open that chat.
- **API for the app:** `/api/v1/conversations` (`summary`, the list, `/{id}`, and its
  `reply`, `templates`, `template`, `assign`, `status`, `token` and `customer` actions).
  Rules and decisions: `docs/adr/0042-customer-conversations.md`.

### Phone app: logo, Android push, test builds

- **Sign-in shows the organisation's logo** from `GET /api/v1/organisation/logo`
  (public, no sign-in: the logo's files purpose has no view permission). Only PNG, JPEG
  or WebP; an SVG logo, or none, shows the initials.
- **Android push needs Firebase:** a Firebase project with the Android app
  `com.sherpackage.kxmeleon`; its `google-services.json` is uploaded to EAS as the file
  variable `GOOGLE_SERVICES_JSON` (`app.config.js` adds it to the build), and Firebase's
  service account key is added under the project's Android credentials on expo.dev (FCM
  V1). Neither file goes in the repository. Without them the app works but gets no push.
- **Notifications on the phone** use the channel "Notifications" at high importance (a
  pop-up and the phone's sound) and are sent at high priority. Android keeps a channel's
  importance once created, so phones that had the app earlier keep a quieter channel
  until it's reinstalled.
- **Test build:** `npx eas-cli build --profile preview --platform android` makes an APK.

