"""Recruitment permissions (ADR 0040), stage 17a. A line manager raises requisitions for
their team, an HR Manager approves them, and HR writes and publishes the jobs."""

from app.authz.permissions import ORG_ONLY, Permission, Scope

REQUISITION_RAISE = Permission(
    "recruitment.requisition.raise",
    "Raise job requisitions",
    "Ask to hire: for a vacant or new position (in your team, at Team scope), or a "
    "standalone requisition (Organisation scope). See the requisitions you raised.",
    scopes=(Scope.TEAM, Scope.ORGANIZATION),
)
REQUISITION_APPROVE = Permission(
    "recruitment.requisition.approve",
    "Approve job requisitions",
    "Approve or reject requisitions, except ones you raised. Approving a requisition for "
    "a new position creates the position, vacant. See the budget.",
    sensitive=True,
    scopes=ORG_ONLY,
)
JOB_MANAGE = Permission(
    "recruitment.job.manage",
    "Manage jobs",
    "See every requisition with its budget; write, publish and close jobs, with their "
    "screening questions and salary ranges.",
    sensitive=True,
    scopes=ORG_ONLY,
)
SETTINGS_MANAGE = Permission(
    "recruitment.settings.manage",
    "Manage recruitment settings",
    "Change the hiring stages, rejection reasons and emails, scorecard criteria, employment "
    "types, offer expiry, how long applications are kept, and the careers page.",
    scopes=ORG_ONLY,
)

APPLICATION_SUBMIT = Permission(
    "recruitment.application.submit",
    "Send applications",
    "Attach an applicant's CV and cover letter to their application. Held only by the "
    "Careers page service account, which can't sign in.",
    scopes=ORG_ONLY,
)

APPLICANT_READ = Permission(
    "recruitment.applicant.read",
    "See applicants",
    "See a job's applicants, their CVs, answers and notes, and add notes. Self scope: the "
    "jobs you're the hiring manager for; Organisation scope: every job.",
    scopes=(Scope.SELF, Scope.ORGANIZATION),
)
APPLICANT_MOVE = Permission(
    "recruitment.applicant.move",
    "Move applicants",
    "Move applicants between stages, reject them (which queues the rejection email) and "
    "mark them withdrawn. Self scope: your jobs as hiring manager.",
    scopes=(Scope.SELF, Scope.ORGANIZATION),
)
APPLICANT_SALARY = Permission(
    "recruitment.applicant.salary",
    "See applicants' pay answers",
    "See HR-only answers such as expected salary, and hold or edit rejection emails.",
    sensitive=True,
    scopes=ORG_ONLY,
)

INTERVIEW_MANAGE = Permission(
    "recruitment.interview.manage",
    "Book interviews",
    "Book, change and cancel interviews, choosing the panel. Self scope: the jobs you're "
    "the hiring manager for; Organisation scope: every job.",
    scopes=(Scope.SELF, Scope.ORGANIZATION),
)
SCORECARD_SUBMIT = Permission(
    "recruitment.scorecard.submit",
    "Fill in interview scorecards",
    "See the interviews you're on the panel for, the candidate's CV and answers, and fill "
    "in your scorecard. Only panel members can.",
    scopes=(Scope.SELF, Scope.ORGANIZATION),
)

OFFER_DRAFT = Permission(
    "recruitment.offer.draft",
    "Draft job offers",
    "Draft offers (salary, start date, probation, work email, terms), send them for "
    "approval, and extend a sent or expired one.",
    sensitive=True,
    scopes=ORG_ONLY,
)
OFFER_APPROVE = Permission(
    "recruitment.offer.approve",
    "Approve job offers",
    "Approve an offer, which sends it to the candidate, or send it back; never one you "
    "drafted. When the candidate accepts, they become an employee.",
    sensitive=True,
    scopes=ORG_ONLY,
)

PERMISSIONS = (
    REQUISITION_RAISE,
    REQUISITION_APPROVE,
    JOB_MANAGE,
    SETTINGS_MANAGE,
    APPLICATION_SUBMIT,
    APPLICANT_READ,
    APPLICANT_MOVE,
    APPLICANT_SALARY,
    INTERVIEW_MANAGE,
    SCORECARD_SUBMIT,
    OFFER_DRAFT,
    OFFER_APPROVE,
)
SOD_RULES = ()
