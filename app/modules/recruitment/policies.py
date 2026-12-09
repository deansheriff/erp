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

PERMISSIONS = (
    REQUISITION_RAISE,
    REQUISITION_APPROVE,
    JOB_MANAGE,
    SETTINGS_MANAGE,
    APPLICATION_SUBMIT,
)
SOD_RULES = ()
