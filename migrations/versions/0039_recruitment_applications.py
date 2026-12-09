"""Recruitment, stage 17b (ADR 0040): applications from the careers page with their
answers, the hourly rate-limit records, the APP- numbers, and the Careers Page role for
the service account that attaches CVs.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-09 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG = "organization"
PERMISSIONS = [("recruitment.application.submit", False)]
ROLES = [
    (
        "careers_page",
        "Careers Page",
        "The careers page's service account: attaches applicants' CVs and cover letters.",
    )
]
TEMPLATE_GRANTS = {
    "organization_administrator": {"recruitment.application.submit": ORG},
    "careers_page": {"recruitment.application.submit": ORG},
}
SEQUENCES = [("application", "APP-")]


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
    for key, prefix in SEQUENCES:
        conn.execute(
            sa.text(
                "INSERT INTO number_sequences (key, prefix, padding, next_value) "
                "VALUES (:k, :p, 5, 1) ON CONFLICT DO NOTHING"
            ),
            {"k": key, "p": prefix},
        )
    bump_authz_version()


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
    op.execute(
        sa.text("DELETE FROM number_sequences WHERE key = ANY(:keys)").bindparams(
            keys=[k for k, _ in SEQUENCES]
        )
    )
    bump_authz_version()


def upgrade() -> None:
    op.create_table(
        "recruitment_applications",
        sa.Column("number", sa.String(length=20), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("first_name", sa.String(length=80), nullable=False),
        sa.Column("last_name", sa.String(length=80), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("phone", sa.String(length=30), nullable=False),
        sa.Column("location", sa.String(length=120), server_default="", nullable=False),
        sa.Column("cover_letter", sa.Text(), nullable=True),
        sa.Column("cv_file_id", sa.Uuid(), nullable=True),
        sa.Column("cover_file_id", sa.Uuid(), nullable=True),
        sa.Column("stage", sa.String(length=40), server_default="applied", nullable=False),
        sa.Column("status", sa.String(length=10), server_default="active", nullable=False),
        sa.Column("rejection_reason", sa.String(length=60), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source", sa.String(length=8), server_default="careers", nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("consent_version", sa.Integer(), nullable=False),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("talent_pool", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "created_at",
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
            "status IN ('active', 'rejected', 'withdrawn', 'hired')",
            name=op.f("ck_recruitment_applications_status"),
        ),
        sa.CheckConstraint(
            "source IN ('careers', 'internal')", name=op.f("ck_recruitment_applications_source")
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["recruitment_jobs.id"],
            name=op.f("fk_recruitment_applications_job_id_recruitment_jobs"),
        ),
        sa.ForeignKeyConstraint(
            ["cv_file_id"], ["files.id"], name=op.f("fk_recruitment_applications_cv_file_id_files")
        ),
        sa.ForeignKeyConstraint(
            ["cover_file_id"],
            ["files.id"],
            name=op.f("fk_recruitment_applications_cover_file_id_files"),
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_recruitment_applications_employee_id_employees"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_applications")),
        sa.UniqueConstraint("number", name=op.f("uq_recruitment_applications_number")),
    )
    for column in ("job_id", "email", "status"):
        op.create_index(
            op.f(f"ix_recruitment_applications_{column}"),
            "recruitment_applications",
            [column],
            unique=False,
        )
    op.create_table(
        "recruitment_answers",
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=True),
        sa.Column("question", sa.String(length=300), nullable=False),
        sa.Column("hr_only", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("value", sa.Text(), server_default="", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["application_id"],
            ["recruitment_applications.id"],
            name=op.f("fk_recruitment_answers_application_id_recruitment_applications"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["recruitment_job_questions.id"],
            name=op.f("fk_recruitment_answers_question_id_recruitment_job_questions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_answers")),
    )
    op.create_index(
        op.f("ix_recruitment_answers_application_id"),
        "recruitment_answers",
        ["application_id"],
        unique=False,
    )
    op.create_table(
        "recruitment_attempts",
        sa.Column("address_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_attempts")),
    )
    for column in ("address_hash", "created_at"):
        op.create_index(
            op.f(f"ix_recruitment_attempts_{column}"),
            "recruitment_attempts",
            [column],
            unique=False,
        )
    _seed()


def downgrade() -> None:
    for column in ("address_hash", "created_at"):
        op.drop_index(op.f(f"ix_recruitment_attempts_{column}"), table_name="recruitment_attempts")
    op.drop_table("recruitment_attempts")
    op.drop_index(op.f("ix_recruitment_answers_application_id"), table_name="recruitment_answers")
    op.drop_table("recruitment_answers")
    for column in ("job_id", "email", "status"):
        op.drop_index(
            op.f(f"ix_recruitment_applications_{column}"), table_name="recruitment_applications"
        )
    op.drop_table("recruitment_applications")
    _unseed()
