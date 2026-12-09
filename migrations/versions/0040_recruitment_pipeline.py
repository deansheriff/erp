"""Recruitment, stage 17c (ADR 0040): the pipeline. Stage history, notes on candidates,
the delayed rejection email and its wording (a default to confirm), when an application
was first opened, and the applicant permissions (Self scope for hiring managers through
the Employee role; Organisation scope for HR).

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-10 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG, SELF = "organization", "self"
PERMISSIONS = [
    ("recruitment.applicant.read", False),
    ("recruitment.applicant.move", False),
    ("recruitment.applicant.salary", True),
]
ALL = {key: ORG for key, _ in PERMISSIONS}
TEMPLATE_GRANTS = {
    "organization_administrator": ALL,
    "hr_manager": ALL,
    "hr_officer": ALL,
    "employee": {"recruitment.applicant.read": SELF, "recruitment.applicant.move": SELF},
}
# A frozen copy of the default wording (to confirm before go-live).
SUBJECT = "Your application for {job}"
BODY = (
    "Dear {first_name},\n\n"
    "Thank you for applying for {job} at {organisation}, and for the time you gave it.\n\n"
    "After careful consideration, we won't be taking your application further this time. "
    "We'll keep your details only as our privacy notice says, and we hope you'll apply "
    "for other roles with us.\n\n"
    "With best wishes,\n"
    "The {organisation} recruitment team"
)


def seed_defaults(conn: sa.Connection) -> None:
    """The rejection email's default wording. Tests call this after a reset."""
    conn.execute(
        sa.text(
            "UPDATE recruitment_settings SET rejection_subject = :s, rejection_body = :b "
            "WHERE id = 1 AND rejection_body = ''"
        ),
        {"s": SUBJECT, "b": BODY},
    )


def _seed() -> None:
    conn = op.get_bind()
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
    op.execute(
        sa.text("DELETE FROM delegations WHERE permission_key = ANY(:keys)").bindparams(keys=keys)
    )
    op.execute(sa.text("DELETE FROM permissions WHERE key = ANY(:keys)").bindparams(keys=keys))
    bump_authz_version()


def upgrade() -> None:
    op.add_column(
        "recruitment_settings",
        sa.Column("rejection_subject", sa.String(length=200), server_default="", nullable=False),
    )
    op.add_column(
        "recruitment_settings",
        sa.Column("rejection_body", sa.Text(), server_default="", nullable=False),
    )
    op.add_column(
        "recruitment_applications",
        sa.Column("viewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("recruitment_applications", sa.Column("withdrawn_note", sa.Text(), nullable=True))
    op.create_table(
        "recruitment_stage_changes",
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("from_stage", sa.String(length=40), nullable=True),
        sa.Column("from_status", sa.String(length=10), nullable=True),
        sa.Column("to_stage", sa.String(length=40), nullable=False),
        sa.Column("to_status", sa.String(length=10), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("moved_by", sa.Uuid(), nullable=True),
        sa.Column(
            "moved_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["application_id"],
            ["recruitment_applications.id"],
            name=op.f("fk_recruitment_stage_changes_application_id_recruitment_applications"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["moved_by"], ["users.id"], name=op.f("fk_recruitment_stage_changes_moved_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_stage_changes")),
    )
    op.create_index(
        op.f("ix_recruitment_stage_changes_application_id"),
        "recruitment_stage_changes",
        ["application_id"],
        unique=False,
    )
    op.create_table(
        "recruitment_notes",
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["application_id"],
            ["recruitment_applications.id"],
            name=op.f("fk_recruitment_notes_application_id_recruitment_applications"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], name=op.f("fk_recruitment_notes_author_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_notes")),
    )
    op.create_index(
        op.f("ix_recruitment_notes_application_id"),
        "recruitment_notes",
        ["application_id"],
        unique=False,
    )
    op.create_table(
        "recruitment_rejection_emails",
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("send_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=10), server_default="waiting", nullable=False),
        sa.Column("edited_by", sa.Uuid(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('waiting', 'held', 'sent', 'cancelled')",
            name=op.f("ck_recruitment_rejection_emails_status"),
        ),
        sa.ForeignKeyConstraint(
            ["application_id"],
            ["recruitment_applications.id"],
            name=op.f("fk_recruitment_rejection_emails_application_id_recruitment_applications"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["edited_by"],
            ["users.id"],
            name=op.f("fk_recruitment_rejection_emails_edited_by_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_rejection_emails")),
        sa.UniqueConstraint(
            "application_id", name=op.f("uq_recruitment_rejection_emails_application_id")
        ),
    )
    op.create_index(
        op.f("ix_recruitment_rejection_emails_send_at"),
        "recruitment_rejection_emails",
        ["send_at"],
        unique=False,
    )
    _seed()


def downgrade() -> None:
    op.drop_index(
        op.f("ix_recruitment_rejection_emails_send_at"), table_name="recruitment_rejection_emails"
    )
    op.drop_table("recruitment_rejection_emails")
    op.drop_index(op.f("ix_recruitment_notes_application_id"), table_name="recruitment_notes")
    op.drop_table("recruitment_notes")
    op.drop_index(
        op.f("ix_recruitment_stage_changes_application_id"), table_name="recruitment_stage_changes"
    )
    op.drop_table("recruitment_stage_changes")
    op.drop_column("recruitment_applications", "withdrawn_note")
    op.drop_column("recruitment_applications", "viewed_at")
    op.drop_column("recruitment_settings", "rejection_body")
    op.drop_column("recruitment_settings", "rejection_subject")
    _unseed()
