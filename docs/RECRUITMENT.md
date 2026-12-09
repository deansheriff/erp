# Recruitment

Phase 17 (ADR 0040). Built so far:
- **17a:** requisitions, jobs with screening questions, and the settings.
- **17b:** the public careers page and applying.

Still to come: the pipeline (17c), interviews (17d), offers and hiring (17e), and
employees applying and keeping data (17f). Permissions are in `docs/PERMISSIONS.md`.

## Tables

| Table | What it holds |
|---|---|
| `recruitment_settings` | One row: the stages between Applied and Offer, rejection reasons, default scorecard criteria, employment types, the rejection email delay, offer expiry, how long applications are kept, the rate limit, CV size, the careers page introduction and the privacy notice with its version. |
| `recruitment_requisitions` | Requests to hire (`REQ-`): an existing vacant position, a new position (its title, department, grade, branch and reporting line until it's created) or standalone; openings, hiring manager, reason, target start, the HR-only budget, and the decision. |
| `recruitment_jobs` | Listings: title, slug, department, branch or remote, employment type, work pattern, openings, closing date, description (Markdown), salary range and whether it's shown, internal only, talent pool, hiring manager, scorecard criteria, and draft, published or closed. |
| `recruitment_job_questions` | A job's screening questions in order: yes/no, choice, short text or number; required; HR only; and the knock-out answer. |
| `recruitment_applications` | Applications (`APP-`): the job, name, email (lower case), phone, where they live, the cover letter (typed) and the CV and cover letter files, the stage and status (active, rejected, withdrawn, hired) with the rejection reason, the source, the privacy notice version they agreed to and when, and the talent-pool choice. |
| `recruitment_answers` | Each answer with the question's text as it was asked, and whether it's HR only. |
| `recruitment_attempts` | One row per post of the careers form: a salted hash of the visitor's address and the time, for the hourly limit. Deleted after a day. |

## Who does what

| Who | What |
|---|---|
| Line Manager | Raises requisitions for vacant or new positions in their team (Team scope). Sees the requisitions they raised or are hiring for. |
| HR Officer | Raises requisitions for any position, and standalone ones. Writes, publishes and closes jobs. Sees every requisition with its budget. |
| HR Manager | Everything an HR Officer does, plus approving requisitions (never one they raised) and the settings. |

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

## Settings

Every figure is a default **to confirm** before go-live:

| Setting | Default |
|---|---|
| Stages | Applied, then Screening and Interview (editable), then Offer and Hired; Rejected and Withdrawn |
| Rejection email delay | 2 days |
| Offer expiry | 7 days |
| Keeping applications | 6 months after the job closes; 12 for talent-pool opt-ins |
| Rate limit | 5 applications an hour per address |
| CV size | 10 MB, PDF or Word |
| Rejection reasons | Not enough experience, Skills don't match, Position filled, Screening answer, Other |
| Scorecard criteria | Skills, Experience, Communication, Culture |
| Employment types | Full-time, Part-time, Contract, Internship |
| Privacy notice | A short notice (version 1) |

- A renamed stage keeps its key, so applications in it stay put.
- Changing the privacy notice starts a new version. Applicants consent to the version
  they saw.

## Screens

Requisitions, Raise a requisition, a requisition, Jobs, a job, and Recruitment settings,
under HR → Recruitment. See `docs/SCREENS.md`.
