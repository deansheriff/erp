"""Recruitment, stage 17f (ADR 0040): employees apply for open jobs themselves (the
Employee role gets `recruitment.application.submit` at Self scope), HR can erase a
candidate (`recruitment.applicant.erase`), and the anonymous counts that stay for the
report once an application is deleted.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-10 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG, SELF = "organization", "self"
PERMISSIONS = [("recruitment.applicant.erase", True)]
TEMPLATE_GRANTS = {
    "organization_administrator": {"recruitment.applicant.erase": ORG},
    "hr_manager": {"recruitment.applicant.erase": ORG},
    "hr_officer": {"recruitment.applicant.erase": ORG},
    "employee": {"recruitment.application.submit": SELF},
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
    op.execute(
        sa.text(
            "DELETE FROM role_grants WHERE permission_key = 'recruitment.application.submit' "
            "AND scope = 'self' AND role_id IN (SELECT id FROM roles WHERE template_key = "
            "'employee')"
        )
    )
    bump_authz_version()


def upgrade() -> None:
    op.create_table(
        "recruitment_application_counts",
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("interviewed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("offered", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("hired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("why", sa.String(length=8), nullable=False),
        sa.Column(
            "erased_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'rejected', 'withdrawn', 'hired')",
            name=op.f("ck_recruitment_application_counts_status"),
        ),
        sa.CheckConstraint(
            "source IN ('careers', 'internal')",
            name=op.f("ck_recruitment_application_counts_source"),
        ),
        sa.CheckConstraint(
            "why IN ('kept', 'request')", name=op.f("ck_recruitment_application_counts_why")
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["recruitment_jobs.id"],
            name=op.f("fk_recruitment_application_counts_job_id_recruitment_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_application_counts")),
    )
    op.create_index(
        op.f("ix_recruitment_application_counts_job_id"),
        "recruitment_application_counts",
        ["job_id"],
        unique=False,
    )
    _seed()


def downgrade() -> None:
    op.drop_index(
        op.f("ix_recruitment_application_counts_job_id"),
        table_name="recruitment_application_counts",
    )
    op.drop_table("recruitment_application_counts")
    _unseed()
