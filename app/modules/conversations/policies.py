"""Customer conversations permissions (ADR 0042). All organisation-scoped: who sees which
chat is decided by branch, from the person's HR record, not by the grant's scope."""

from app.authz.permissions import ORG_ONLY, Permission

READ = Permission(
    "conversations.chat.read",
    "Read customer conversations",
    "Read the customer chats of the branch you work at, with their messages, photos and "
    "files, the customer's POS orders at every branch, and what the chat bot remembers about "
    "them. Chats of an inbox with no branch need every branch's conversations.",
    sensitive=True,
    scopes=ORG_ONLY,
)
ALL_BRANCHES = Permission(
    "conversations.all_branches.read",
    "Read every branch's conversations",
    "Read every customer chat the ERP shows, whatever the branch, including inboxes with "
    "no branch.",
    sensitive=True,
    scopes=ORG_ONLY,
)
REPLY = Permission(
    "conversations.chat.reply",
    "Reply to customers",
    "In the chats you can read: reply under your own Chatwoot name, add private notes, send "
    "photos and files, assign a chat, and resolve or reopen it. Also told when a customer is "
    "waiting at your branch.",
    sensitive=True,
    scopes=ORG_ONLY,
)
SETTINGS = Permission(
    "conversations.settings.manage",
    "Manage Conversations settings",
    "Which Chatwoot inboxes show in the ERP and their branches, the reading token, the "
    "webhook address and how far back chats are copied.",
    sensitive=True,
    scopes=ORG_ONLY,
)

PERMISSIONS = (READ, ALL_BRANCHES, REPLY, SETTINGS)
SOD_RULES = ()
