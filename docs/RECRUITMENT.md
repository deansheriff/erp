# Recruitment

Phase 17 (ADR 0040). Built so far:
- **17a:** requisitions, jobs with screening questions, and the settings.
- **17b:** the public careers page and applying.
- **17c:** the pipeline: applicants, the candidate page, stages, notes, rejection emails
  and withdrawing.
- **17d:** interviews, panels, calendar emails, reminders and scorecards.
- **17e:** offers, their approval, the letter, the candidate's answer and the hire.
- **17f:** employees applying (web and app), internal hires, keeping and erasing data,
  and the report. Permissions are in `docs/PERMISSIONS.md`.

## Tables

| Table | What it holds |
|---|---|
| `recruitment_settings` | One row: the stages between Applied and Offer, rejection reasons, default scorecard criteria, employment types, the rejection email delay, offer expiry, how long applications are kept, the rate limit, CV size, the careers page introduction and the privacy notice with its version. |
| `recruitment_requisitions` | Requests to hire (`REQ-`): an existing vacant position, a new position (its title, department, grade, branch and reporting line until it's created) or standalone; openings, hiring manager, reason, target start, the HR-only budget, and the decision. |
| `recruitment_jobs` | Listings: title, slug, department, branch or remote, employment type, work pattern, openings, closing date, description (Markdown), salary range and whether it's shown, internal only, talent pool, hiring manager, scorecard criteria, and draft, published or closed. |
| `recruitment_job_questions` | A job's screening questions in order: yes/no, choice, short text or number; required; HR only; and the knock-out answer. |
| `recruitment_applications` | Applications (`APP-`): the job, name, email (lower case), phone, where they live, the cover letter (typed) and the CV and cover letter files, the stage and status (active, rejected, withdrawn, hired) with the rejection reason, the source, the privacy notice version they agreed to and when, and the talent-pool choice. |
| `recruitment_answers` | Each answer with the question's text as it was asked, and whether it's HR only. |
| `recruitment_stage_changes` | Every move of an application: the stage and status before and after, the reason, who (none for the careers page or the candidate) and when. |
| `recruitment_notes` | Notes on an application, by HR and the hiring manager. |
| `recruitment_rejection_emails` | The rejection email for an application: when it goes, its subject and text, and waiting, held, sent or cancelled. |
| `recruitment_interviews` | Interviews: the application, when, how long, in person, video or phone, the place or link, a message, booked or cancelled, the update count for calendar files, the candidate's "can't make it" and when the reminder went. |
| `recruitment_interview_panel` | Who's on each interview's panel. |
| `recruitment_scorecards` | A panel member's scorecard: each criterion's score (1 to 5) and comment, the recommendation, notes, and the stage it was first submitted at. |
| `recruitment_offers` | Offers (`OFF-`): the application, position, start date, monthly gross salary, probation months, the work email for their account, how many days it's open, extra terms, the letter (fixed on approval), the status (draft, waiting, returned, sent, accepted, declined, expired), who drafted and decided it with the note, when it was sent, expires and was answered with the candidate's note, the employee it made, problems from the hire, and when the invite went. |
| `recruitment_application_counts` | What's left of a deleted application, for the report: the job, the source, where it ended, when they applied, whether they were interviewed or offered, when they accepted, and why it went (kept too long, or on request). No person. |
| `recruitment_attempts` | One row per post of the careers form: a salted hash of the visitor's address and the time, for the hourly limit. Deleted after a day. |

## Who does what

| Who | What |
|---|---|
| Line Manager | Raises requisitions for vacant or new positions in their team (Team scope). Sees the requisitions they raised or are hiring for. |
| HR Officer | Raises requisitions for any position, and standalone ones. Writes, publishes and closes jobs. Sees every requisition with its budget. |
| HR Officer (offers) | Drafts offers, sends them for approval, and extends sent or expired ones. Erases candidates on request. Reads the report. |
| Employee | Sees open jobs, internal-only ones included, applies, and withdraws their own application (17f). |
| HR Manager | Everything an HR Officer does, plus approving requisitions (never one they raised), approving offers (never one they drafted) and the settings. |

## Requisitions

- **Kinds:**
  - **An existing vacant position:** a position with no holder today, in the raiser's
    team for a line manager.
  - **A new position:** its title, department, grade, branch and who it reports to. A
    line manager's new position must report into their team.
  - **Standalone:** HR only, for a talent pool or general applications. The department
    and location are set on the job.
- **Drafts and sending:** a draft can be saved without a reason; sending needs one.
  Whoever raised it can change a draft, and cancel it while it's a draft or waiting.
- **Approving:**
  - An HR Manager approves or rejects it, in the inbox's approvals (kind "Hiring") or on
    the requisition's page. Rejecting needs a note.
  - Nobody approves a requisition they raised.
  - Approving a requisition for a new position creates the position in the org chart,
    vacant.
  - A position filled since the requisition was raised can't be approved.
- **Notifications:** the approvers are told when one is sent, and the raiser when it's
  decided.
- **The budget** (a monthly range) is seen and set only by HR (job managers and
  approvers).

## Jobs

- **Starting a job:** HR writes a job from an approved requisition (one job each), or
  standalone. A standalone job, or one from a standalone requisition, is a talent pool.
- **Defaults from the requisition:** the title, department, branch, openings and the
  budget as the salary range. The scorecard criteria come from the settings.
- **Location:** a branch, or Remote with the Remote work pattern. The slug for the careers
  page is made from the title and location, and is fixed once published.
- **Publishing:** it needs a description, and a closing date that hasn't passed. A
  published job closes by hand, or by itself the night after its closing date (task
  `recruitment.close_expired_jobs`, 00:05 Lagos time).
- **Salary on the listing:** the range is shown only if HR ticks it.
- **Internal only:** keeps a job off the public careers page; employees see it in 17f.
- **Draft with the assistant** opens the assistant's job description for the job's
  position (needs `assistant.hiring.draft`). Nothing is sent until HR asks for a draft
  there.

### Screening questions

| Kind | Knock-out |
|---|---|
| Yes/No | "Yes" or "No" rejects |
| Choice | Any of the chosen answers rejects (at least one must pass) |
| Number | Answers below a number reject |
| Short text | None |

- An HR-only question (such as expected salary) can't knock anyone out.
- A job has at most 20 questions. They can be reordered, edited and removed until the
  job closes.
- A knock-out answer will reject the application with the reason "Screening answer"
  (17b).

## The careers page (17b)

Public pages; nobody signs in.

| Page | What it shows |
|---|---|
| `/careers` | The organisation's initials and name (there's no uploaded logo), the introduction from the settings, and its published public jobs, newest first, with talent pools last. Filters for department, location and type list only what has open jobs. "New" marks jobs published in the last 7 days. |
| `/careers/{slug}` | The job, its description (Markdown, cleaned to safe tags and links), the salary if HR chose to show it, and the application form. A closed job still shows, without the form. Drafts and internal-only jobs aren't found. |
| `/careers/privacy` | The privacy notice and its version. |

**Applying:**
- **What they give:** first and last name, email, phone, where they live (optional),
  their CV (PDF or Word, within the CV size limit), and a cover letter, typed (up to
  5,000 characters) or uploaded.
- **The questions:** they answer the job's screening questions. Required ones must be
  answered; choices and yes/no must be one of the answers, and numbers must be numbers.
- **Consent:** they must tick that they agree to the privacy notice. The version they
  saw is recorded with the time. The talent-pool tick is optional.
- **Confirmation:** it shows on the page with their reference (`APP-00001`). No email is
  sent.

**What happens to it:**
- **Files:** the CV and cover letter are attached by the Careers page service account,
  which is made on first use, can't sign in, and holds only
  `recruitment.application.submit` (Careers Page role). They're scanned like every
  upload, and HR opens them (`recruitment.job.manage`).
- **Knock-outs:** a knock-out answer saves the application as Rejected, with the reason
  "Screening answer". Rejection emails arrive with the pipeline (17c).
- **Applying twice:** the same email applying again for the same job replaces the first
  application while it's still in Applied. After that, it's refused.

**Protection:**
- **Rate limit:** at most N posts an hour from one address (5, to confirm). Addresses
  are kept only as a salted hash, for a day.
- **Trap field:** a hidden field that people never see. A post with it filled in is
  counted, shows a confirmation, and is dropped.
- **Other sites:** a post from another website is refused by the Origin check.
- **Signed-in staff:** they can apply from the same page. The form is sent by htmx, so
  it carries their CSRF token.

## The pipeline (17c)

**Who sees what:**
- **HR (Organisation scope):** HR Officers and HR Managers see and move every job's
  applicants. They also see HR-only answers, such as expected salary, and hold or edit
  rejection emails (`recruitment.applicant.salary`).
- **The hiring manager (Self scope, through the Employee role):** sees and moves their
  own jobs' applicants, opens their CVs and adds notes. They don't see HR-only answers.
  They get an inbox note for each application that passes screening; knocked-out ones
  don't notify.

**The applicants page** (`/hr/recruitment/jobs/{id}/applicants`):
- **List:** stage tabs with counts, plus Offer, Hired, Rejected and Withdrawn. Search by
  name or email, and a talent-pool filter.
- **New:** a lime dot marks an application nobody has opened yet.
- **Moving:** a menu on each row, and bulk moves on the selected rows.
- **Board:** a column per stage, with Rejected and Withdrawn as counts at the end.

**Stages:**
- **Where people can move an application:** Applied and the organisation's own stages.
  Offer and Hired come through offers (17e): approving an offer moves the candidate to
  Offer, and accepting it to Hired.
- **Rejected and Withdrawn are statuses:** the application keeps the stage it reached,
  and moving it back to a stage makes it active again.
- **History:** every move is kept in the stage history.

**Rejecting:**
- **A reason is needed:** one from the settings' list.
- **The email:** rejecting queues the rejection email from the settings' wording, with
  {first_name}, {job} and {organisation} filled in. It goes after the delay (2 days, to
  confirm); a task checks every 15 minutes.
- **Before it goes:** HR can hold it (it never sends) or change its text for that
  candidate.
- **Moving back:** moving the candidate back cancels it. Someone already told isn't
  emailed again.

**Withdrawing:** HR marks it, or the candidate uses the private link on their
confirmation page (`/careers/withdraw/{token}`, signed with the server's secret). They
can leave a reason. It can't be undone, and it cancels a waiting rejection email.

**The candidate page:**
- what they sent: contact details, the CV and cover letter, and their answers;
- notes (HR and the hiring manager);
- the waiting rejection email;
- the stage history;
- their other applications, by the same email, on jobs you can see.

## Interviews (17d)

**Booking:**
- **Who:** HR, or the job's hiring manager (`recruitment.interview.manage`, Self scope
  through the Employee role), books from the candidate's page.
- **What:** the date, start time (Lagos time), length (30, 45, 60 or 90 minutes), in
  person (the place), video (an https link) or phone, a panel of 1 to 8 employees, and
  an optional message for the candidate.
- **The emails:** the candidate and each panel member get an email with a calendar file
  (`interview.ics`). The file is PUBLISH, so calendars add it without asking for a
  reply.
  - Changing an interview sends everyone an update, with the same UID and a higher
    SEQUENCE.
  - Anyone taken off the panel gets a cancellation.
  - Cancelling sends the event with STATUS:CANCELLED.
- **Inbox:** panel members get an inbox note.

**The candidate:**
- **Their link:** the email has a private link (`/careers/interview/{token}`) with the
  details, the video link and "Add to calendar".
- **Can't make it:** they can say so there, with a reason. HR (whoever booked it) and
  the hiring manager are told, to rebook.

**Reminders:** the panel and the candidate get one the day before, at 08:00 Lagos time
(to confirm; task `recruitment.interview_reminders`).

**The panel:**
- **What they see:** only the interviews they're on. That means the interview, the CV
  and cover letter (linked to the interview when it's booked), and the answers that
  aren't HR-only. They don't see the candidate's page, notes or other candidates.
- **Where:** a "Your interviews" card on their profile page (`/me`), and the email's
  link.
- **Scorecards:** each panel member rates every criterion from 1 to 5, with an optional
  comment, gives a recommendation (strong no, no, yes, strong yes) and can add notes.
  - They see the others' scorecards, the averages and the tally of recommendations
    once they've submitted their own. HR and the hiring manager see them all.
  - A scorecard can be changed until the candidate moves to another stage.
- **On the candidate's page:** its interviews, and how many scorecards are in.

## Offers and hiring (17e)

**Drafting** (`recruitment.offer.draft`, HR Officers and Managers), from an active
candidate's page:
- **Position:** the job's own, or for a job without one, any vacant position.
- **Start date** (today or later), **monthly gross salary**, **probation** (0 to 24
  months, default from the settings), **how many days it's open** once sent (1 to 90),
  and optional **extra terms** for the letter.
- **Work email:** where their sign-in invite goes. It mustn't belong to anyone already.
- One offer at a time for a candidate. It's saved as a draft or sent for approval; HR
  Managers who could approve it get an inbox item.

**Approving** (`recruitment.offer.approve`, HR Managers), on the offer's page or in the
inbox (web and app), never by whoever drafted it:
- **Approve:** the letter is filled in from the settings' template and fixed, the
  candidate moves to Offer, and they're emailed the letter as a PDF with a private link
  (`/careers/offer/{token}`).
- **Send back:** with a note; the drafter is told and can change it and send it again.

**The candidate's link:** the start date, salary, probation, the answer-by date and the
letter (PDF). They accept (ticking that they've read it) or decline, with an optional
reason. Once it expires the link says so.

**Accepting** makes the hire. No person acts; the approved offer authorises it:
- The application moves to **Hired**.
- HR makes the **employee**: name, work and personal email, phone, hire date and the
  probation end.
- They're **assigned the position** from the start date, **onboarding** starts from the
  best template, and their **CV** is filed on their record under the HR document category
  "CV".
- If the position is taken by then, there's no onboarding template, or the work email
  has been taken meanwhile, the hire is still made and the offer shows what needs
  attention.
- The drafter and the hiring manager are told. When every opening is filled, the drafter
  is asked to close the job.
- **The sign-in invite** goes to the work email on the start date at 07:00 Lagos time (to
  confirm; task `recruitment.invite_hires`), with the Employee role. If it can't go (mail
  isn't set up, say), the offer shows why and it's tried again the next day.

**Declining** marks the candidate Withdrawn with the reason "Declined the offer" and
their note; the drafter and hiring manager are told.

**Expiry:** an unanswered offer expires at the end of its days (task
`recruitment.expire_offers`, every 15 minutes) and the drafter is told. HR can extend a
sent or expired offer by 1 to 90 days without another approval, as nothing else
changes; the candidate is emailed the new date.

## Employees applying (17f)

- **Who:** any employee who's employed (active or on leave) and not leaving
  (`recruitment.application.submit`, Self scope through the Employee role).
- **Where:** HR → Jobs (`/me/jobs`) on the web, and Jobs under More in the app
  (`/api/v1/recruitment`). Every published job that hasn't closed shows, internal-only
  ones included.
- **Applying:** their name, email, phone and current position come from their HR record.
  They answer the screening questions (knock-outs work as on the careers page) and may
  add a CV and a note to HR. One application per job; the job's hiring manager can't
  apply for it.
- **Who's told:** the job's hiring manager, as for any applicant. Their line manager
  isn't. HR sees the candidate is internal (the source "Internal").
- **Their view:** a simple status: Applied, In progress, Not progressed, Offer, Hired or
  Withdrawn, never the stage names or reasons. They can withdraw while it's Applied or
  In progress.
- **An internal hire:** the offer keeps their work email and account. Accepting moves
  them: their primary position ends the day before the start date and the new one
  starts on it. No new record, onboarding or invite. The offer reminds HR to apply the
  new pay and probation in HR and payroll.

## Keeping and erasing data (17f)

- **The nightly clean-up** (02:30 Lagos time, task `recruitment.clean_up_applications`)
  deletes every application of a closed job once the keeping period has passed since it
  closed: 6 months, or 12 for talent-pool opt-ins (Recruitment settings, to confirm).
  Applications mid-offer are skipped.
- **Erasing on request:** HR (`recruitment.applicant.erase`) erases a candidate from
  their page, typing "erase" to confirm. Not while an offer to them is waiting or open.
- **What goes:** the application with its answers, notes, stage history, rejection email,
  interviews with their panels and scorecards, and offers; its files (a hire's CV stays on
  their HR record); the inbox notes about it; and the outbox's copies of the
  recruitment emails to them.
- **What stays:** an anonymous count for the report, and an audit entry that it was done
  (on the job, with nothing erased in it).

## The report (17f)

HR → Recruitment → Reports (`recruitment.job.manage`): everyone who applied in a period
(this quarter, last quarter, this year or chosen dates), followed through:
applications, from staff, interviewed (an interview that wasn't cancelled), offered (an
offer sent), hired (accepted), the average days from applying to accepting, and offers
accepted as a share of those offered. By job, with a total, by source, and as CSV.
Deleted applications still count.

## Settings

Every figure is a default **to confirm** before go-live:

| Setting | Default |
|---|---|
| Stages | Applied, then Screening and Interview (editable), then Offer and Hired; Rejected and Withdrawn |
| Rejection email delay | 2 days |
| Offer expiry | 7 days |
| Probation | 6 months |
| Offer letter | A short letter with the role, start date, salary, probation, terms and the answer-by date |
| New hires' invite | On the start date, at 07:00 Lagos time |
| Line manager told of an internal application | No |
| Keeping applications | 6 months after the job closes; 12 for talent-pool opt-ins |
| Rate limit | 5 applications an hour per address |
| CV size | 10 MB, PDF or Word |
| Rejection reasons | Not enough experience, Skills don't match, Position filled, Screening answer, Other |
| Scorecard criteria | Skills, Experience, Communication, Culture |
| Employment types | Full-time, Part-time, Contract, Internship |
| Privacy notice | A short notice (version 1) |
| Rejection email | "Your application for {job}" and a short, kind message |
| Interview reminders | The day before, at 08:00 Lagos time |

- A renamed stage keeps its key, so applications in it stay put.
- Changing the privacy notice starts a new version. Applicants consent to the version
  they saw.

## Screens

Requisitions, Raise a requisition, a requisition, Jobs, a job, the applicants, a
candidate, interviews, offers, Recruitment settings and the email and letter templates,
under HR → Recruitment, with the report; HR → Jobs for employees, and Jobs in the app;
and the careers page with the candidate's private links. See `docs/SCREENS.md`.
