"""The restaurant chat bot, stage 16a (ADR 0038): its settings (off, with bott's handoff
rules and messages as defaults to confirm), Chatwoot inboxes linked to branches,
knowledge files with versions and searchable passages, its permissions, and the Bot
Manager and Chat Agent role templates.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-06 10:00:00
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version
from sqlalchemy.dialects import postgresql

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG = "organization"
PERMISSIONS = [
    ("chatbot.bot.switch", False),
    ("chatbot.settings.manage", True),
    ("chatbot.knowledge.manage", False),
    ("chatbot.playground.use", False),
    ("chatbot.report.read", False),
    ("chatbot.customer.manage", True),
    ("chatbot.panel.use", False),
]
ROLES = [
    (
        "bot_manager",
        "Bot Manager",
        "Runs the restaurant chat bot: its settings, knowledge, playground, reports and "
        "customer data, and the panel in Chatwoot.",
    ),
    ("chat_agent", "Chat Agent", "Answers customers in Chatwoot, with the chat bot's panel."),
]
TEMPLATE_GRANTS = {
    "organization_administrator": {key: ORG for key, _ in PERMISSIONS},
    "auditor": {"chatbot.report.read": ORG},
    "bot_manager": {key: ORG for key, _ in PERMISSIONS},
    "chat_agent": {"chatbot.panel.use": ORG},
}

# A frozen copy of bott's defaults (to confirm before go-live).
KEYWORDS = {
    "refund": ["refund", "money back", "chargeback", "reimburse", "reimbursement"],
    "complaint": [
        "complaint",
        "complain",
        "complaining",
        "terrible service",
        "unacceptable",
        "disgusting",
    ],
    "allergy": [
        "allergy",
        "allergies",
        "allergic",
        "allergen",
        "anaphylaxis",
        "peanut",
        "nut free",
        "gluten free",
    ],
    "food_poisoning": [
        "food poisoning",
        "got sick",
        "fell sick",
        "vomit",
        "vomiting",
        "diarrhea",
        "diarrhoea",
        "stomach upset",
    ],
    "legal": [
        "lawyer",
        "sue",
        "suing",
        "legal action",
        "court",
        "solicitor",
        "consumer protection",
        "fccpc",
    ],
}
PHRASES = [
    "human",
    "real person",
    "speak to someone",
    "talk to someone",
    "speak to a person",
    "talk to a person",
    "customer care",
    "customer service",
    "manager",
    "representative",
    "live agent",
    "an agent",
]


def seed_defaults(conn: sa.Connection) -> None:
    """The settings row, off. Tests call this to restore it after a reset."""
    conn.execute(
        sa.text(
            "INSERT INTO chatbot_settings (id, switch, handoff_keywords, human_phrases, "
            "greeting, holding_message, accepted_message, rejected_message) VALUES "
            "(1, 'off', CAST(:kw AS jsonb), CAST(:ph AS jsonb), :greeting, :holding, "
            ":accepted, :rejected) ON CONFLICT (id) DO NOTHING"
        ),
        {
            "kw": json.dumps(KEYWORDS),
            "ph": json.dumps(PHRASES),
            "greeting": "Hi! I'm the restaurant's virtual assistant.",
            "holding": (
                "Thanks for your patience. I'm passing you to a member of our team, who will "
                "reply here shortly."
            ),
            "accepted": "Your order {number} is accepted and on its way to the kitchen.",
            "rejected": "Sorry, we couldn't take order {number}: {reason}.",
        },
    )


def _seed() -> None:
    conn = op.get_bind()
    for key, name, description in ROLES:
        conn.execute(
            sa.text(
                "INSERT INTO roles (id, name, description, template_key, requires_mfa, protected, "
                "grants_all) VALUES (gen_random_uuid(), :n, :d, :k, false, false, false) "
                "ON CONFLICT DO NOTHING"
            ),
            {"k": key, "n": name, "d": description},
        )
    add_permissions(PERMISSIONS)
    for template_key, grants in TEMPLATE_GRANTS.items():
        for key, scope in grants.items():
            conn.execute(
                sa.text(
                    "INSERT INTO role_grants (role_id, permission_key, scope) "
                    "SELECT id, :k, :s FROM roles WHERE template_key = :t ON CONFLICT DO NOTHING"
                ),
                {"k": key, "s": scope, "t": template_key},
            )
    bump_authz_version()
    seed_defaults(conn)


def _unseed() -> None:
    keys = [k for k, _ in PERMISSIONS]
    roles = [k for k, _, _ in ROLES]
    op.execute(
        sa.text("DELETE FROM delegations WHERE permission_key = ANY(:keys)").bindparams(keys=keys)
    )
    op.execute(sa.text("DELETE FROM permissions WHERE key = ANY(:keys)").bindparams(keys=keys))
    op.execute(
        sa.text(
            "DELETE FROM role_assignments WHERE role_id IN "
            "(SELECT id FROM roles WHERE template_key = ANY(:keys))"
        ).bindparams(keys=roles)
    )
    op.execute(sa.text("DELETE FROM roles WHERE template_key = ANY(:keys)").bindparams(keys=roles))
    bump_authz_version()


def upgrade() -> None:
    op.create_table(
        "chatbot_settings",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("switch", sa.String(length=6), server_default="off", nullable=False),
        sa.Column("chatwoot_url", sa.String(length=300), nullable=True),
        sa.Column("chatwoot_public_url", sa.String(length=300), nullable=True),
        sa.Column("chatwoot_account_id", sa.Integer(), nullable=True),
        sa.Column("bot_token_encrypted", sa.Text(), nullable=True),
        sa.Column("bot_token_hint", sa.String(length=8), nullable=True),
        sa.Column("webhook_secret_encrypted", sa.Text(), nullable=True),
        sa.Column("webhook_secret_hint", sa.String(length=8), nullable=True),
        sa.Column(
            "handoff_keywords",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "human_phrases",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("max_turns", sa.SmallInteger(), server_default="6", nullable=False),
        sa.Column(
            "confidence", sa.Numeric(precision=3, scale=2), server_default="0.60", nullable=False
        ),
        sa.Column(
            "daily_cap_usd",
            sa.Numeric(precision=10, scale=2),
            server_default="5.00",
            nullable=False,
        ),
        sa.Column("keep_days", sa.SmallInteger(), server_default="90", nullable=False),
        sa.Column("greeting", sa.Text(), server_default="", nullable=False),
        sa.Column("holding_message", sa.Text(), server_default="", nullable=False),
        sa.Column("accepted_message", sa.Text(), server_default="", nullable=False),
        sa.Column("rejected_message", sa.Text(), server_default="", nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_chatbot_settings_one_row")),
        sa.CheckConstraint(
            "switch IN ('on', 'paused', 'off')", name=op.f("ck_chatbot_settings_switch")
        ),
        sa.CheckConstraint(
            "max_turns BETWEEN 1 AND 50", name=op.f("ck_chatbot_settings_max_turns")
        ),
        sa.CheckConstraint(
            "confidence BETWEEN 0 AND 1", name=op.f("ck_chatbot_settings_confidence")
        ),
        sa.CheckConstraint(
            "daily_cap_usd >= 0 AND daily_cap_usd <= 10000",
            name=op.f("ck_chatbot_settings_daily_cap"),
        ),
        sa.CheckConstraint(
            "keep_days BETWEEN 1 AND 3650", name=op.f("ck_chatbot_settings_keep_days")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_settings")),
    )
    op.create_table(
        "chatbot_inboxes",
        sa.Column("inbox_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("transfer_account_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_chatbot_inboxes_branch_id_branches")
        ),
        sa.ForeignKeyConstraint(
            ["transfer_account_id"],
            ["bank_accounts.id"],
            name=op.f("fk_chatbot_inboxes_transfer_account_id_bank_accounts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_inboxes")),
        sa.UniqueConstraint("inbox_id", name=op.f("uq_chatbot_inboxes_inbox_id")),
    )
    op.create_index("ix_chatbot_inboxes_branch_id", "chatbot_inboxes", ["branch_id"], unique=False)
    op.create_table(
        "chatbot_knowledge_files",
        sa.Column("filename", sa.String(length=80), nullable=False),
        sa.Column("version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["deleted_by"], ["users.id"], name=op.f("fk_chatbot_knowledge_files_deleted_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_knowledge_files")),
        sa.UniqueConstraint("filename", name=op.f("uq_chatbot_knowledge_files_filename")),
    )
    op.create_table(
        "chatbot_knowledge_versions",
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_chatbot_knowledge_versions_created_by_users"),
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["chatbot_knowledge_files.id"],
            name=op.f("fk_chatbot_knowledge_versions_file_id_chatbot_knowledge_files"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_knowledge_versions")),
        sa.UniqueConstraint(
            "file_id", "version", name=op.f("uq_chatbot_knowledge_versions_file_id_version")
        ),
    )
    op.create_table(
        "chatbot_knowledge_passages",
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("heading", sa.String(length=300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "search",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector('english', heading), 'A') || "
                "setweight(to_tsvector('english', body), 'B')",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["chatbot_knowledge_files.id"],
            name=op.f("fk_chatbot_knowledge_passages_file_id_chatbot_knowledge_files"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_knowledge_passages")),
    )
    op.create_index(
        "ix_chatbot_knowledge_passages_file_id",
        "chatbot_knowledge_passages",
        ["file_id"],
        unique=False,
    )
    op.create_index(
        "ix_chatbot_knowledge_passages_search",
        "chatbot_knowledge_passages",
        ["search"],
        unique=False,
        postgresql_using="gin",
    )
    _seed()


def downgrade() -> None:
    op.drop_index("ix_chatbot_knowledge_passages_search", table_name="chatbot_knowledge_passages")
    op.drop_index("ix_chatbot_knowledge_passages_file_id", table_name="chatbot_knowledge_passages")
    op.drop_table("chatbot_knowledge_passages")
    op.drop_table("chatbot_knowledge_versions")
    op.drop_table("chatbot_knowledge_files")
    op.drop_index("ix_chatbot_inboxes_branch_id", table_name="chatbot_inboxes")
    op.drop_table("chatbot_inboxes")
    op.drop_table("chatbot_settings")
    _unseed()
