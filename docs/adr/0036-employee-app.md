# 0036. The employee app: Expo, a mobile API, announcements and the inbox

- Status: Accepted
- Date: 2026-12-01

## Context

Employees mostly need a few things on their phone: clock in and out, talk to colleagues,
see what's waiting for them, and handle their own leave, pay and requests. Almost all of
this already exists in the web app (attendance with geofencing, chat over WebSocket,
leave, expenses, payslips, the policy assistant), but only as server-rendered pages. There
is no JSON API beyond `/api/me`, no push notifications, no offline clock-in, no company
announcements, and the notifications and approvals inbox (brief section 9.15) was never
built.

The product owner settled the rules on 2026-12-01:

- **App:** React Native built with Expo, in `mobile/` in this repository.
- **Screens:** every app screen designed in Google Stitch first.
- **Sign-in:** the same email, password and two-step verification as the web. The phone
  stays signed in on a device session the person can see and revoke under Security,
  with optional fingerprint or Face ID to open the app.
- **Offline clock-in:** switched on or off in the attendance settings. When on, a
  clock-in stored on the phone is accepted if it arrives within a limit the admin sets
  (default 24 hours, confirm) and is marked "recorded offline" for the manager. The
  location is checked when the phone had one. On 2026-12-02 the owner capped the limit
  at 72 hours and set the clock-in reminder to 15 minutes before the shift by default
  (editable, can be switched off).
- **Announcements:** posted by employees who hold the permission, addressed to everyone
  or to chosen departments or branches within the poster's scope. The poster decides per
  post whether employees must acknowledge it, and sees who has and hasn't.
- **Notifications:** sent for direct messages and mentions, approvals waiting, decisions
  on your own requests, new announcements, and a clock-in reminder near shift start.
  A notification says who and what ("New message from Amaka Okafor"), never the content.
  Each person can set quiet hours (off by default); held notifications wait in the inbox.

## Decision

1. **A versioned JSON API, `/api/v1`, for the app.** It calls the same services as the
   web routes, so every permission check, scope filter, audit record and business rule
   is shared. Nothing about a rule lives in the app.
2. **Device sessions.** Signing in on the app creates a session of kind "device" with a
   bearer token (stored in the phone's secure storage), a device name and, later, its
   push token. It appears under Security with the web sessions, can be revoked there,
   and ends when the password changes or sessions are revoked. Bearer requests carry no
   cookie, so CSRF checks don't apply; rate limits and the audit log do. Biometric unlock
   only gates the stored token on the phone; the server never sees it.
3. **The inbox (section 9.15).** One `notifications` table: who it's for, the kind, a
   short title, a link to the record, read and delivered times. Services add entries for
   the events above; the web gets an inbox page and the bell shows unread; the app's
   Today screen and Inbox read the same rows. Approvals waiting are listed live from each
   module, not copied.
4. **Push through Expo's push service**, sent by the Celery worker after the transaction
   commits, with the who-and-what text only. Quiet hours hold the push; the inbox entry
   is still created. Failed or revoked push tokens are dropped.
5. **Announcements**, a new small module: title, body, audience, require-acknowledgement
   switch, attachments through the files service. Posting needs `announcements.announcement.post`;
   its scope (organisation, department, branch) limits the audiences offered. Each
   recipient's read and acknowledged times are recorded.
6. **Offline clock-in.** The app stores a clock event with the phone's time and location
   when offline and sends it when back online. The server accepts it only when the
   setting is on and it arrives within the limit, records it with source "offline", and
   checks the geofence when a location came with it. Later than the limit, it is refused
   and the person is asked to request a correction.
7. **Real-time chat** uses the existing `/ws/chat` socket with the bearer token instead of
   the cookie; its session checks (live session, two-step done, chat permission, re-checks
   and closing on revocation) are kept. The Origin check stays for the cookie, which a
   browser attaches by itself; a page can't put a header on a WebSocket, so it can't send
   the token, and the phone's connection (whose platform may add its own Origin) isn't
   checked against one. Amended 2026-12-02 in Phase 14f.

## Consequences

- One rule set for web and app; the API is a second front door, not a second backend.
- New tables: device sessions (an extension of the session table), push tokens,
  notifications, announcements and their recipients. New settings: offline clock-in and
  its limit.
- The app needs Apple and Google developer accounts (the owner's) to publish; Expo builds
  can be tested on phones before that.
- Out of scope for now: shared kiosk phones, a location trail beyond the in and out
  points, and offline use of anything but clock-in.
