"""Company announcements (Phase 14b, ADR 0036): posts, who each was sent to with read
and acknowledged times, attachments, and the announcements.announcement.post permission.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-01 17:05:57.950990
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version
from sqlalchemy.dialects import postgresql

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


ORG = "organization"
# Frozen copy of the Phase 14b catalogue addition: (key, sensitive).
PERMISSIONS = [("announcements.announcement.post", False)]
TEMPLATE_GRANTS = {
    "organization_administrator": ORG,
    "hr_officer": ORG,
    "hr_manager": ORG,
    "director": ORG,
}


def _seed() -> None:
    add_permissions(PERMISSIONS, grant_to_templates=TEMPLATE_GRANTS)
    bump_authz_version()


def _unseed() -> None:
    keys = [k for k, _ in PERMISSIONS]
    op.execute(
        sa.text("DELETE FROM delegations WHERE permission_key = ANY(:keys)").bindparams(keys=keys)
    )
    op.execute(sa.text("DELETE FROM permissions WHERE key = ANY(:keys)").bindparams(keys=keys))
    bump_authz_version()


def upgrade() -> None:
    op.create_table(
        "announcements",
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("audience", sa.String(length=8), nullable=False),
        sa.Column(
            "department_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "branch_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("requires_ack", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("posted_by", sa.Uuid(), nullable=False),
        sa.Column(
            "posted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "audience IN ('everyone', 'chosen')", name=op.f("ck_announcements_audience")
        ),
        sa.ForeignKeyConstraint(
            ["posted_by"], ["users.id"], name=op.f("fk_announcements_posted_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_announcements")),
    )
    op.create_index("ix_announcements_posted_at", "announcements", ["posted_at"], unique=False)
    op.create_table(
        "announcement_attachments",
        sa.Column("announcement_id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["announcement_id"],
            ["announcements.id"],
            name=op.f("fk_announcement_attachments_announcement_id_announcements"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["file_id"], ["files.id"], name=op.f("fk_announcement_attachments_file_id_files")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_announcement_attachments")),
    )
    op.create_index(
        "ix_announcement_attachments_announcement",
        "announcement_attachments",
        ["announcement_id"],
        unique=False,
    )
    op.create_table(
        "announcement_recipients",
        sa.Column("announcement_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["announcement_id"],
            ["announcements.id"],
            name=op.f("fk_announcement_recipients_announcement_id_announcements"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_announcement_recipients_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "announcement_id", "user_id", name=op.f("pk_announcement_recipients")
        ),
    )
    op.create_index(
        "ix_announcement_recipients_user", "announcement_recipients", ["user_id"], unique=False
    )
    _seed()


def downgrade() -> None:
    _unseed()
    op.drop_index("ix_announcement_recipients_user", table_name="announcement_recipients")
    op.drop_table("announcement_recipients")
    op.drop_index("ix_announcement_attachments_announcement", table_name="announcement_attachments")
    op.drop_table("announcement_attachments")
    op.drop_index("ix_announcements_posted_at", table_name="announcements")
    op.drop_table("announcements")
