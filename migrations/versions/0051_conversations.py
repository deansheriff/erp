"""Customer conversations, stage 19a (ADR 0042): the settings, Chatwoot's inboxes and their
branches, and the ERP's copy of the chats and their messages.

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-20 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version
from sqlalchemy.dialects import postgresql

revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)
ORG = "organization"
PERMISSIONS = [
    ("conversations.chat.read", True),
    ("conversations.all_branches.read", True),
    ("conversations.settings.manage", True),
]
ROLE = (
    "conversations_manager",
    "Conversations Manager",
    "Sets up Customer conversations (which Chatwoot inboxes show and their branches) and "
    "reads every branch's chats.",
)
CHAT_AGENT = (
    "Answers customers in Chatwoot, with the chat bot's panel, and reads their branch's "
    "customer conversations in the ERP."
)
TEMPLATE_GRANTS = {
    "organization_administrator": {key: ORG for key, _ in PERMISSIONS},
    "auditor": {"conversations.chat.read": ORG, "conversations.all_branches.read": ORG},
    "conversations_manager": {key: ORG for key, _ in PERMISSIONS},
    "chat_agent": {"conversations.chat.read": ORG},
}


def _seed() -> None:
    conn = op.get_bind()
    key, name, description = ROLE
    conn.execute(
        sa.text(
            "INSERT INTO roles (id, name, description, template_key, requires_mfa, protected, "
            "grants_all) VALUES (gen_random_uuid(), :n, :d, :k, false, false, false) "
            "ON CONFLICT DO NOTHING"
        ),
        {"k": key, "n": name, "d": description},
    )
    conn.execute(
        sa.text("UPDATE roles SET description = :d WHERE template_key = 'chat_agent'"),
        {"d": CHAT_AGENT},
    )
    add_permissions(PERMISSIONS)
    for template_key, grants in TEMPLATE_GRANTS.items():
        for permission, scope in grants.items():
            conn.execute(
                sa.text(
                    "INSERT INTO role_grants (role_id, permission_key, scope) "
                    "SELECT id, :k, :s FROM roles WHERE template_key = :t ON CONFLICT DO NOTHING"
                ),
                {"k": permission, "s": scope, "t": template_key},
            )
    bump_authz_version()


def _unseed() -> None:
    keys = [k for k, _ in PERMISSIONS]
    op.execute(
        sa.text("DELETE FROM delegations WHERE permission_key = ANY(:keys)").bindparams(keys=keys)
    )
    op.execute(sa.text("DELETE FROM permissions WHERE key = ANY(:keys)").bindparams(keys=keys))
    op.execute(
        sa.text(
            "DELETE FROM role_assignments WHERE role_id IN "
            "(SELECT id FROM roles WHERE template_key = :k)"
        ).bindparams(k=ROLE[0])
    )
    op.execute(sa.text("DELETE FROM roles WHERE template_key = :k").bindparams(k=ROLE[0]))
    bump_authz_version()


def upgrade() -> None:
    op.create_table(
        "conversation_settings",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("copy_days", sa.SmallInteger(), server_default="30", nullable=False),
        sa.Column("reader_token_encrypted", sa.Text(), nullable=True),
        sa.Column("reader_token_hint", sa.String(length=8), nullable=True),
        sa.Column("reader_name", sa.String(length=255), nullable=True),
        sa.Column("webhook_key_encrypted", sa.Text(), nullable=True),
        sa.Column("last_sync_at", TZ, nullable=True),
        sa.Column("last_sync_ok", sa.Boolean(), nullable=True),
        sa.Column("last_sync_message", sa.String(length=300), nullable=True),
        sa.Column("last_webhook_at", TZ, nullable=True),
        sa.Column("updated_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_conversation_settings_one_row")),
        sa.CheckConstraint(
            "copy_days BETWEEN 1 AND 365", name=op.f("ck_conversation_settings_copy_days")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_settings")),
    )

    op.create_table(
        "conversation_inboxes",
        sa.Column("inbox_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("channel", sa.String(length=10), nullable=False),
        sa.Column("shown", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("in_chatwoot", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("synced_to", TZ, nullable=True),
        sa.Column("created_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "channel IN ('whatsapp', 'instagram', 'facebook', 'website', 'email', 'sms', "
            "'telegram', 'other')",
            name=op.f("ck_conversation_inboxes_channel"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_inboxes")),
        sa.UniqueConstraint("inbox_id", name=op.f("uq_conversation_inboxes_inbox_id")),
    )

    op.create_table(
        "conversation_inbox_branches",
        sa.Column("conversation_inbox_id", sa.Uuid(), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_inbox_id"],
            ["conversation_inboxes.id"],
            name=op.f("fk_conversation_inbox_branches_conversation_inbox_id_conversation_inboxes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"],
            ["branches.id"],
            name=op.f("fk_conversation_inbox_branches_branch_id_branches"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_inbox_branches")),
        sa.UniqueConstraint(
            "conversation_inbox_id",
            "branch_id",
            name=op.f("uq_conversation_inbox_branches_conversation_inbox_id_branch_id"),
        ),
    )
    op.create_index(
        "ix_conversation_inbox_branches_branch_id", "conversation_inbox_branches", ["branch_id"]
    )

    op.create_table(
        "conversation_chats",
        sa.Column("chatwoot_id", sa.Integer(), nullable=False),
        sa.Column("inbox_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("contact_id", sa.Integer(), nullable=True),
        sa.Column("contact_name", sa.String(length=255), server_default="", nullable=False),
        sa.Column("contact_phone", sa.String(length=40), nullable=True),
        sa.Column("contact_email", sa.String(length=255), nullable=True),
        sa.Column("assignee_id", sa.Integer(), nullable=True),
        sa.Column("assignee_name", sa.String(length=255), nullable=True),
        sa.Column("team_id", sa.Integer(), nullable=True),
        sa.Column("team_name", sa.String(length=255), nullable=True),
        sa.Column("branch_id", sa.Uuid(), nullable=True),
        sa.Column("unread", sa.Integer(), server_default="0", nullable=False),
        sa.Column("preview", sa.String(length=200), server_default="", nullable=False),
        sa.Column("last_message_at", TZ, nullable=True),
        sa.Column("last_incoming_at", TZ, nullable=True),
        sa.Column("started_at", TZ, nullable=True),
        sa.Column("copied_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('open', 'pending', 'snoozed', 'resolved')",
            name=op.f("ck_conversation_chats_status"),
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"],
            ["branches.id"],
            name=op.f("fk_conversation_chats_branch_id_branches"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_chats")),
        sa.UniqueConstraint("chatwoot_id", name=op.f("uq_conversation_chats_chatwoot_id")),
    )
    op.create_index(
        "ix_conversation_chats_inbox_status", "conversation_chats", ["inbox_id", "status"]
    )
    op.create_index(
        "ix_conversation_chats_last_message_at", "conversation_chats", ["last_message_at"]
    )
    op.create_index("ix_conversation_chats_contact_id", "conversation_chats", ["contact_id"])
    op.create_index("ix_conversation_chats_branch_id", "conversation_chats", ["branch_id"])

    op.create_table(
        "conversation_messages",
        sa.Column("chat_id", sa.Uuid(), nullable=False),
        sa.Column("chatwoot_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("private", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("content", sa.Text(), server_default="", nullable=False),
        sa.Column("sender_kind", sa.String(length=7), nullable=False),
        sa.Column("sender_name", sa.String(length=255), server_default="", nullable=False),
        sa.Column(
            "files", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("sent_at", TZ, nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('incoming', 'outgoing', 'activity', 'template')",
            name=op.f("ck_conversation_messages_kind"),
        ),
        sa.CheckConstraint(
            "sender_kind IN ('contact', 'user', 'bot', 'system')",
            name=op.f("ck_conversation_messages_sender_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["chat_id"],
            ["conversation_chats.id"],
            name=op.f("fk_conversation_messages_chat_id_conversation_chats"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_messages")),
        sa.UniqueConstraint("chatwoot_id", name=op.f("uq_conversation_messages_chatwoot_id")),
    )
    op.create_index(
        "ix_conversation_messages_chat_sent", "conversation_messages", ["chat_id", "sent_at"]
    )
    _seed()


def downgrade() -> None:
    _unseed()
    op.drop_table("conversation_messages")
    op.drop_table("conversation_chats")
    op.drop_table("conversation_inbox_branches")
    op.drop_table("conversation_inboxes")
    op.drop_table("conversation_settings")
