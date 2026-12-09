"""Recruitment, stage 17d (ADR 0040): interviews with their panels and scorecards, and
the interview permissions (Self scope for hiring managers and panel members through the
Employee role; Organisation scope for HR).

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-10 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version
from sqlalchemy.dialects import postgresql

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG, SELF = "organization", "self"
PERMISSIONS = [
    ("recruitment.interview.manage", False),
    ("recruitment.scorecard.submit", False),
]
ALL = {key: ORG for key, _ in PERMISSIONS}
TEMPLATE_GRANTS = {
    "organization_administrator": ALL,
    "hr_manager": ALL,
    "hr_officer": ALL,
    "employee": {key: SELF for key, _ in PERMISSIONS},
}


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


def _unseed() -> None:
    keys = [k for k, _ in PERMISSIONS]
    op.execute(
        sa.text("DELETE FROM delegations WHERE permission_key = ANY(:keys)").bindparams(keys=keys)
    )
    op.execute(sa.text("DELETE FROM permissions WHERE key = ANY(:keys)").bindparams(keys=keys))
    bump_authz_version()


def upgrade() -> None:
    op.create_table(
        "recruitment_interviews",
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("minutes", sa.SmallInteger(), nullable=False),
        sa.Column("mode", sa.String(length=10), nullable=False),
        sa.Column("place", sa.String(length=200), server_default="", nullable=False),
        sa.Column("video_link", sa.String(length=500), server_default="", nullable=False),
        sa.Column("message", sa.Text(), server_default="", nullable=False),
        sa.Column("status", sa.String(length=10), server_default="booked", nullable=False),
        sa.Column("sequence", sa.Integer(), server_default="0", nullable=False),
        sa.Column("booked_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cant_make_it_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cant_make_it_note", sa.Text(), nullable=True),
        sa.Column("reminded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "mode IN ('in_person', 'video', 'phone')", name=op.f("ck_recruitment_interviews_mode")
        ),
        sa.CheckConstraint(
            "status IN ('booked', 'cancelled')", name=op.f("ck_recruitment_interviews_status")
        ),
        sa.CheckConstraint(
            "minutes BETWEEN 10 AND 480", name=op.f("ck_recruitment_interviews_minutes")
        ),
        sa.ForeignKeyConstraint(
            ["application_id"],
            ["recruitment_applications.id"],
            name=op.f("fk_recruitment_interviews_application_id_recruitment_applications"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["booked_by"], ["users.id"], name=op.f("fk_recruitment_interviews_booked_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_interviews")),
    )
    for column in ("application_id", "starts_at"):
        op.create_index(
            op.f(f"ix_recruitment_interviews_{column}"),
            "recruitment_interviews",
            [column],
            unique=False,
        )
    op.create_table(
        "recruitment_interview_panel",
        sa.Column("interview_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["recruitment_interviews.id"],
            name=op.f("fk_recruitment_interview_panel_interview_id_recruitment_interviews"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_recruitment_interview_panel_employee_id_employees"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_interview_panel")),
        sa.UniqueConstraint(
            "interview_id",
            "employee_id",
            name=op.f("uq_recruitment_interview_panel_interview_id_employee_id"),
        ),
    )
    for column in ("interview_id", "employee_id"):
        op.create_index(
            op.f(f"ix_recruitment_interview_panel_{column}"),
            "recruitment_interview_panel",
            [column],
            unique=False,
        )
    op.create_table(
        "recruitment_scorecards",
        sa.Column("interview_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column(
            "ratings", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("recommendation", sa.String(length=10), nullable=False),
        sa.Column("notes", sa.Text(), server_default="", nullable=False),
        sa.Column("stage", sa.String(length=40), nullable=False),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "recommendation IN ('strong_no', 'no', 'yes', 'strong_yes')",
            name=op.f("ck_recruitment_scorecards_recommendation"),
        ),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["recruitment_interviews.id"],
            name=op.f("fk_recruitment_scorecards_interview_id_recruitment_interviews"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_recruitment_scorecards_employee_id_employees"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_scorecards")),
        sa.UniqueConstraint(
            "interview_id",
            "employee_id",
            name=op.f("uq_recruitment_scorecards_interview_id_employee_id"),
        ),
    )
    op.create_index(
        op.f("ix_recruitment_scorecards_interview_id"),
        "recruitment_scorecards",
        ["interview_id"],
        unique=False,
    )
    _seed()


def downgrade() -> None:
    op.drop_index(
        op.f("ix_recruitment_scorecards_interview_id"), table_name="recruitment_scorecards"
    )
    op.drop_table("recruitment_scorecards")
    for column in ("interview_id", "employee_id"):
        op.drop_index(
            op.f(f"ix_recruitment_interview_panel_{column}"),
            table_name="recruitment_interview_panel",
        )
    op.drop_table("recruitment_interview_panel")
    for column in ("application_id", "starts_at"):
        op.drop_index(
            op.f(f"ix_recruitment_interviews_{column}"), table_name="recruitment_interviews"
        )
    op.drop_table("recruitment_interviews")
    _unseed()
