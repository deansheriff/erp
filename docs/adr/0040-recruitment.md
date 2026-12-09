# 0040: Recruitment and the careers page

Status: accepted (Phase 17), decisions confirmed 2026-12-09; 17a built

## Context

ADR 0017 moved recruitment to a later HR phase. The organisation now wants to list jobs
on a public careers page, take applications, interview, make offers and turn the person
hired into an employee. The pieces it builds on already exist:

- **The org chart** (ADR 0015): positions with department, grade, branch and reporting
  line, and vacancies.
- **The HR record** (ADR 0017): adding an employee, onboarding checklists, the invite.
- **Files** (ADR 0016): uploads in quarantine until scanned, purposes, retention.
- **The mail outbox** (ADR 0012) and **approvals in the inbox**.
- **The assistant** (ADR 0035), which already drafts a job description and interview
  questions from a position.
- **Service accounts** (used by the POS bot), for actions that come from outside.

The product owner settled the rules on 2026-12-09:

- **Opening a job:** a line manager (for their team) or HR raises a requisition; an HR
  Manager approves it; HR writes the listing and publishes it.
- **Positions:** a job either fills a position (a vacant one, or a new one created when
  the requisition is approved) or stands alone, for a talent pool or general
  applications.
- **Careers page:** a public page on the ERP's own address, in the organisation's name.
  No feed for now.
- **Applying:** contact details and a CV, an optional cover letter, screening questions
  set per job (with optional knock-out answers), and a required consent to the privacy
  notice (Nigeria Data Protection Act).
- **Stages:** Applied → Screening → Interview → Offer → Hired, plus Rejected and
  Withdrawn. HR can rename, add and reorder the stages between Applied and Offer for the
  organisation.
- **Who sees applicants:**
  - HR Officers and HR Managers see every job.
  - The hiring manager sees and moves their own job's applicants.
  - Interviewers see only the candidates they interview, and fill in a scorecard.
  - Expected salary and offer figures are HR only: not the hiring manager, not
    interviewers.
- **Interviews:** booked with a date, time, place or video link and a panel. The panel
  and the candidate get emails with a calendar file. Each panel member rates set
  criteria and recommends hire or not.
- **Emails to candidates:**
  - No acknowledgement email: the careers page confirms on screen.
  - Rejection emails go automatically after a delay (2 days, to confirm). While one
    waits, HR can hold it or edit it for that candidate.
  - Interview invitations with the details and a calendar file.
- **Offers:** HR drafts the offer (salary, start date, terms) from an editable letter
  template; an HR Manager approves it; the candidate gets a PDF and accepts or declines
  through a private link.
- **Hiring:** the accepted candidate becomes an employee. The position is assigned from
  the start date, onboarding starts, and they're invited to sign in on the start date.
  Their CV moves to their HR documents.
- **Keeping data:** unsuccessful applications are deleted 6 months after the job closes,
  or 12 months if the candidate opted in to the talent pool. Both are editable and to
  confirm.
- **Employees:** they see open jobs in the web app and the phone app and apply with
  their record. A job can be internal-only, which keeps it off the public page.
- **Spam:** a rate limit per address and a hidden trap field. No third-party check.

## Decisions

### Module and boundaries

The work goes in `app/modules/recruitment`. It talks to other modules only through their
`service.py`:

- `org.service` to read positions and create one on approval;
- `hr.service` to add the employee, assign the position, start onboarding and schedule
  the invite (a new `hire_from_recruitment` facade);
- `files.service` for CVs, cover letters and offer PDFs;
- `assistant.service` to open the existing job-description draft from a listing.

HR never imports recruitment.

### Requisitions

- **Raising:** a line manager raises a requisition for a position in their team (an
  existing vacant one, or a new one with title, department, grade and branch). HR may
  raise one for any position, or a standalone one.
- **Approving:** an HR Manager approves it in the inbox, and can't approve their own.
  Approving a requisition for a new position creates the position, vacant.
- **Hiring manager:** the person who raised it. For HR-raised requisitions, it's the
  position's manager from the resolver, or one HR names.

### Jobs and the careers page

- **The listing:** a job is drafted from an approved requisition, or standalone by HR.
  It has:
  - a title, department, location (branch or remote);
  - an employment type (full-time, part-time, contract, internship; editable list);
  - a work pattern (on-site, hybrid, remote);
  - a description in plain Markdown, with "Draft with the assistant" opening the
    existing job-description feature for the position;
  - screening questions;
  - an optional closing date;
  - an optional salary range, shown only if HR ticks it;
  - an internal-only flag.
- **Publishing:** HR publishes and closes jobs. A job closes by itself after its closing
  date. Closing keeps its applicants.
- **`/careers`** (public, no sign-in) lists published public jobs with filters
  (department, location, type). `/careers/{slug}` shows the job and its form. Both use
  the organisation's name, logo and an editable introduction.
- **Applying:** applications arrive through a "Careers page" service account (no
  password, can't sign in) that holds only `recruitment.application.submit`. This keeps
  uploads within the files module's actor rules.
  - CVs are PDF or Word, up to 10 MB (to confirm), quarantined and scanned like every
    upload.
  - The form needs the consent tick and offers the talent-pool tick. Both are recorded
    with the time and the privacy notice's version.
  - Knock-out answers still save the application, which goes straight to Rejected with
    the reason "screening answer".
  - A second application from the same email to the same job replaces the first while
    it's still in Applied; later, it's refused with a message.
- **Spam:** at most 5 applications an hour from one address (to confirm). A hidden
  field that people never fill in quietly discards the post. The anonymous form uses the
  same Origin check and SameSite rules as sign-in.

### The pipeline

- **The applicants page:** each job has applicants in a list and a board by stage.
- **The candidate page:**
  - their answers, CV and cover letter (opened through the files module);
  - notes, the stage history, interviews and scorecards;
  - salary fields for HR only.
- **Moving stages:** HR and the hiring manager move candidates between stages. Moving
  to Rejected needs a reason (an editable list) and queues the rejection email.
- **The rejection email** is queued with a send time 2 days ahead (to confirm). Until
  then HR can hold it or edit its text for that candidate; a held email never sends. A
  candidate moved back out of Rejected cancels it.
- **Withdrawn** is set by HR, or by the candidate through their private link.
- **Duplicates:** the same email across jobs links the applications on the candidate
  page.

### Interviews and scorecards

- **Booking:** HR or the hiring manager books an interview with a date, time, length,
  place or video link, and a panel of employees.
- **Emails:** the panel and the candidate get emails with an `.ics` file. Changes and
  cancellations send updates.
- **Scorecards:** criteria come from an editable default list (e.g. skills, experience,
  communication, culture), copied per job and editable there. Each criterion is rated
  1–5, with a recommendation (strong yes, yes, no, strong no) and notes.
- **Who sees scorecards:** panel members see others' scorecards only after submitting
  their own. HR and the hiring manager see all of them.
- **What interviewers see:** only the candidates they're booked with, and only their
  CV, answers and the interview. No salary, no other candidates.

### Offers and hiring

- **Drafting:** HR drafts an offer from a letter template (editable, with merge fields):
  salary, start date, position, terms and an expiry (7 days, to confirm).
- **Approval:** an HR Manager approves it in the inbox, and can't approve one they
  drafted. Approval makes the PDF and emails the candidate a private link.
- **The private link:** signed, single-purpose, expiring with the offer. The candidate
  sees the letter and accepts or declines, with an optional message. Withdrawal uses
  the same kind of link.
- **Acceptance** moves the candidate to Hired and calls `hr.hire_from_recruitment`:
  1. the employee record is created from the candidate's details (names, email,
     phone);
  2. the position is assigned from the start date;
  3. the onboarding checklist starts (the most specific template);
  4. the sign-in invite is scheduled for the start date;
  5. the CV is copied to the employee's documents.

  If the position has a holder by then, the hire is still made and HR is told.
- **Closing the job:** when the job has filled every opening, HR is asked to close it.
  A job has a number of openings, default 1.

### Employees applying

- **Where:** Jobs appear in `/me/jobs` and in the phone app (Jobs, under More), with
  internal-only jobs included.
- **Applying:** an employee applies with one tap and answers the screening questions.
  Their name, email and current position come from their record; a CV is optional.
- **The line manager is not told** unless HR shares it (to confirm). HR sees the
  candidate is internal.
- **API:** `/api/v1/recruitment/jobs` and `.../apply` for the app, with the app's
  device session.

### Keeping data

- **The nightly task:** it deletes unsuccessful and withdrawn applications 6 months
  after the job closed, or 12 months for talent-pool opt-ins (both editable, to
  confirm). It removes their files, answers, notes and scorecards, and keeps only
  counts for reports.
- **Hired candidates** keep nothing in recruitment beyond the link to the employee:
  their data lives on in HR.
- **On request:** HR can erase a candidate at any time. The audit log records that it
  was done, not what was erased.

### Permissions and roles

| Permission | Who (template) |
|---|---|
| `recruitment.requisition.raise` | Line Manager (their team), HR Officer, HR Manager |
| `recruitment.requisition.approve` | HR Manager |
| `recruitment.job.manage` (draft, publish, close) | HR Officer, HR Manager |
| `recruitment.applicant.read` / `.move` | HR Officer, HR Manager; the hiring manager on their jobs (scope) |
| `recruitment.applicant.salary` | HR Officer, HR Manager |
| `recruitment.interview.manage` | HR Officer, HR Manager; the hiring manager on their jobs |
| `recruitment.scorecard.submit` | anyone on the panel (scope) |
| `recruitment.offer.draft` | HR Officer, HR Manager |
| `recruitment.offer.approve` | HR Manager |
| `recruitment.settings.manage` | HR Manager |
| `recruitment.application.submit` | the Careers page service account; every employee (their own) |

### Defaults (confirm before go-live)

| Setting | Default |
|---|---|
| Stages | Applied, Screening, Interview, Offer, Hired; Rejected, Withdrawn |
| Rejection email delay | 2 days |
| Offer expiry | 7 days |
| Keeping applications | 6 months after closing; 12 with talent-pool opt-in |
| Rate limit | 5 applications an hour per address |
| CV size | 10 MB, PDF or Word |
| Rejection reasons | Not enough experience, Skills don't match, Position filled, Screening answer, Other |
| Scorecard criteria | Skills, Experience, Communication, Culture |
| Employment types | Full-time, Part-time, Contract, Internship |
| Internal applicants' managers | Not told |

## Stages

Each stage is designed in Stitch first (black and white, DESIGN.md section 3), then
built and tested, and committed after approval.

| Stage | What it builds |
|---|---|
| **17a** Setup, requisitions and jobs | The module, permissions and role templates, settings (stages, reasons, criteria, types, delays, keeping, careers introduction, privacy notice); requisitions with inbox approval and new positions; jobs with screening questions, publishing and closing; "Draft with the assistant". |
| **17b** The careers page | `/careers` and the job page; the application form with CV and cover letter upload through the service account; knock-outs, consent and talent pool; rate limit and trap field; the confirmation page. |
| **17c** The pipeline | Applicants list and board; the candidate page; moving stages; rejection reasons and the delayed, holdable rejection email; withdrawal through the private link; duplicates; access scopes and the HR-only salary fields. |
| **17d** Interviews and scorecards | Booking, the panel, `.ics` emails, updates and cancellations; scorecards with criteria per job; the interviewer's limited view. |
| **17e** Offers and hiring | Letter templates; offers with inbox approval; the PDF and the private accept/decline link; `hr.hire_from_recruitment` with the position, onboarding, scheduled invite and CV. |
| **17f** Employees, the app and keeping | `/me/jobs` and internal-only jobs; the app's Jobs screens and `/api/v1/recruitment`; the nightly clean-up and erasure; a short report (applicants and hires per job, time to hire). |

## Consequences

- **The ERP serves public pages beyond sign-in for the first time.** They're marked
  `@public`, carry no session, and are covered by the same CSP and rate limits.
- **Candidates are a new kind of personal data.** Their fields get a field class,
  `candidate`, readable through the recruitment permissions. Salary has its own
  permission.
- **ADR 0017's "recruitment later" is resolved here.**
- **Not done in this phase:**
  - a feed or job-board posting (LinkedIn, Jobberman);
  - CV parsing into fields (the roadmap's "CVs become new-employee drafts" is an AI
    item);
  - referrals and referral bonuses;
  - assessments and tests;
  - e-signature beyond accepting through the link.
