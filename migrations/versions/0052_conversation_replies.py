"""Customer conversations, stage 19b (ADR 0042): replying. Whether staff were told a
customer is waiting, messages Chatwoot couldn't deliver, and the reply permission.

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-23 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KEY = "conversations.chat.reply"
ROLES = ("organization_administrator", "conversations_manager", "chat_agent")
DESCRIPTIONS = {
    "chat_agent": (
        "Answers their branch's customers, in the ERP's Conversations or in Chatwoot with the "
        "chat bot's panel.",
        "Answers customers in Chatwoot, with the chat bot's panel, and reads their branch's "
        "customer conversations in the ERP.",
    ),
    "conversations_manager": (
        "Sets up Customer conversations (which Chatwoot inboxes show and their branches) and "
        "reads and answers every branch's chats.",
        "Sets up Customer conversations (which Chatwoot inboxes show and their branches) and "
        "reads every branch's chats.",
    ),
}


def _describe(which: int) -> None:
    for template_key, texts in DESCRIPTIONS.items():
        op.execute(
            sa.text("UPDATE roles SET description = :d WHERE template_key = :k").bindparams(
                d=texts[which], k=template_key
            )
        )


def upgrade() -> None:
    op.add_column(
        "conversation_chats",
        sa.Column("waiting_told_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "conversation_messages",
        sa.Column("failed", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    add_permissions([(KEY, True)])
    for template_key in ROLES:
        op.execute(
            sa.text(
                "INSERT INTO role_grants (role_id, permission_key, scope) "
                "SELECT id, :k, 'organization' FROM roles WHERE template_key = :t "
                "ON CONFLICT DO NOTHING"
            ).bindparams(k=KEY, t=template_key)
        )
    _describe(0)
    bump_authz_version()


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM delegations WHERE permission_key = :k").bindparams(k=KEY))
    op.execute(sa.text("DELETE FROM permissions WHERE key = :k").bindparams(k=KEY))
    _describe(1)
    bump_authz_version()
    op.drop_column("conversation_messages", "failed")
    op.drop_column("conversation_chats", "waiting_told_at")
