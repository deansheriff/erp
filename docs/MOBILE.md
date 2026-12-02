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
| `app.more` | More | Leave, pay, expenses, announcements, people, assistant, settings, sign out |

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
