"""Announcement permissions (ADR 0036). Reading is for everyone an announcement is
addressed to; posting needs `announcements.announcement.post`, whose scope limits the audiences:
the whole organisation, or one's own department and those under it."""

from app.authz.permissions import Permission, Scope

POST = Permission(
    "announcements.announcement.post",
    "Post announcements",
    "Post announcements to everyone or to chosen departments or branches, and see who has "
    "acknowledged them.",
    scopes=(Scope.DEPARTMENT, Scope.ORGANIZATION),
)

PERMISSIONS = (POST,)
SOD_RULES = ()
