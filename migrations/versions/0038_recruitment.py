"""Recruitment, stage 17a (ADR 0040): the settings (defaults to confirm), requisitions,
jobs and their screening questions, the REQ- numbers, and the recruitment permissions
for HR Managers, HR Officers and line managers.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-09 12:00:00
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version
from sqlalchemy.dialects import postgresql

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG, TEAM = "organization", "team"
PERMISSIONS = [
    ("recruitment.requisition.raise", False),
    ("recruitment.requisition.approve", True),
    ("recruitment.job.manage", True),
    ("recruitment.settings.manage", False),
]
TEMPLATE_GRANTS = {
    "organization_administrator": {key: ORG for key, _ in PERMISSIONS},
    "hr_manager": {key: ORG for key, _ in PERMISSIONS},
    "hr_officer": {"recruitment.requisition.raise": ORG, "recruitment.job.manage": ORG},
    "line_manager": {"recruitment.requisition.raise": TEAM},
}
SEQUENCES = [("requisition", "REQ-")]

# A frozen copy of the defaults (to confirm before go-live).
STAGES = [
    {"key": "screening", "label": "Screening"},
    {"key": "interview", "label": "Interview"},
]
REASONS = [
    "Not enough experience",
    "Skills don't match",
    "Position filled",
    "Screening answer",
    "Other",
]
CRITERIA = ["Skills", "Experience", "Communication", "Culture"]
TYPES = ["Full-time", "Part-time", "Contract", "Internship"]
PRIVACY_NOTICE = (
    "We use the details you send us (your contact details, CV, cover letter and answers) "
    "only to consider you for jobs with us. HR and the people interviewing you see them. "
    "If you're not hired, we delete them 6 months after the job closes, or 12 months if "
    "you asked to stay in our talent pool. You can ask us to see, correct or delete them "
    "at any time."
)


def seed_defaults(conn: sa.Connection) -> None:
    """The settings row. Tests call this to restore it after a reset."""
    conn.execute(
        sa.text(
            "INSERT INTO recruitment_settings (id, stages, rejection_reasons, "
            "scorecard_criteria, employment_types, privacy_notice) "
            "VALUES (1, CAST(:st AS jsonb), CAST(:r AS jsonb), CAST(:c AS jsonb), "
            "CAST(:t AS jsonb), :p) ON CONFLICT (id) DO NOTHING"
        ),
        {
            "st": json.dumps(STAGES),
            "r": json.dumps(REASONS),
            "c": json.dumps(CRITERIA),
            "t": json.dumps(TYPES),
            "p": PRIVACY_NOTICE,
        },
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
    for key, prefix in SEQUENCES:
        conn.execute(
            sa.text(
                "INSERT INTO number_sequences (key, prefix, padding, next_value) "
                "VALUES (:k, :p, 5, 1) ON CONFLICT DO NOTHING"
            ),
            {"k": key, "p": prefix},
        )
    bump_authz_version()
    seed_defaults(conn)


def _unseed() -> None:
    keys = [k for k, _ in PERMISSIONS]
    op.execute(
        sa.text("DELETE FROM delegations WHERE permission_key = ANY(:keys)").bindparams(keys=keys)
    )
    op.execute(sa.text("DELETE FROM permissions WHERE key = ANY(:keys)").bindparams(keys=keys))
    op.execute(
        sa.text("DELETE FROM number_sequences WHERE key = ANY(:keys)").bindparams(
            keys=[k for k, _ in SEQUENCES]
        )
    )
    bump_authz_version()


def _money(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.Numeric(precision=16, scale=2), nullable=True)


def upgrade() -> None:
    op.create_table(
        "recruitment_settings",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column(
            "stages", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column(
            "rejection_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "scorecard_criteria",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "employment_types",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("rejection_delay_days", sa.SmallInteger(), server_default="2", nullable=False),
        sa.Column("offer_expiry_days", sa.SmallInteger(), server_default="7", nullable=False),
        sa.Column("keep_months", sa.SmallInteger(), server_default="6", nullable=False),
        sa.Column("keep_pool_months", sa.SmallInteger(), server_default="12", nullable=False),
        sa.Column("rate_limit_per_hour", sa.SmallInteger(), server_default="5", nullable=False),
        sa.Column("cv_max_mb", sa.SmallInteger(), server_default="10", nullable=False),
        sa.Column("careers_intro", sa.Text(), server_default="", nullable=False),
        sa.Column("privacy_notice", sa.Text(), server_default="", nullable=False),
        sa.Column("privacy_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "privacy_updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_recruitment_settings_one_row")),
        sa.CheckConstraint(
            "rejection_delay_days BETWEEN 0 AND 30",
            name=op.f("ck_recruitment_settings_rejection_delay"),
        ),
        sa.CheckConstraint(
            "offer_expiry_days BETWEEN 1 AND 90", name=op.f("ck_recruitment_settings_offer_expiry")
        ),
        sa.CheckConstraint(
            "keep_months BETWEEN 1 AND 120", name=op.f("ck_recruitment_settings_keep_months")
        ),
        sa.CheckConstraint(
            "keep_pool_months BETWEEN 1 AND 120",
            name=op.f("ck_recruitment_settings_keep_pool_months"),
        ),
        sa.CheckConstraint(
            "rate_limit_per_hour BETWEEN 1 AND 100", name=op.f("ck_recruitment_settings_rate_limit")
        ),
        sa.CheckConstraint(
            "cv_max_mb BETWEEN 1 AND 25", name=op.f("ck_recruitment_settings_cv_max")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_settings")),
    )
    op.create_table(
        "recruitment_requisitions",
        sa.Column("number", sa.String(length=20), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=10), server_default="draft", nullable=False),
        sa.Column("position_id", sa.Uuid(), nullable=True),
        sa.Column("new_title", sa.String(length=120), nullable=True),
        sa.Column("new_grade_id", sa.Uuid(), nullable=True),
        sa.Column("new_branch_id", sa.Uuid(), nullable=True),
        sa.Column("new_parent_id", sa.Uuid(), nullable=True),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("branch_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("openings", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column("hiring_manager_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.Text(), server_default="", nullable=False),
        sa.Column("target_start", sa.Date(), nullable=True),
        _money("budget_min"),
        _money("budget_max"),
        sa.Column("raised_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('existing', 'new', 'standalone')",
            name=op.f("ck_recruitment_requisitions_kind"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'approved', 'rejected', 'cancelled')",
            name=op.f("ck_recruitment_requisitions_status"),
        ),
        sa.CheckConstraint(
            "openings BETWEEN 1 AND 100", name=op.f("ck_recruitment_requisitions_openings")
        ),
        sa.CheckConstraint(
            "budget_min IS NULL OR budget_max IS NULL OR budget_max >= budget_min",
            name=op.f("ck_recruitment_requisitions_budget"),
        ),
        sa.ForeignKeyConstraint(
            ["position_id"],
            ["positions.id"],
            name=op.f("fk_recruitment_requisitions_position_id_positions"),
        ),
        sa.ForeignKeyConstraint(
            ["new_grade_id"],
            ["grades.id"],
            name=op.f("fk_recruitment_requisitions_new_grade_id_grades"),
        ),
        sa.ForeignKeyConstraint(
            ["new_branch_id"],
            ["branches.id"],
            name=op.f("fk_recruitment_requisitions_new_branch_id_branches"),
        ),
        sa.ForeignKeyConstraint(
            ["new_parent_id"],
            ["positions.id"],
            name=op.f("fk_recruitment_requisitions_new_parent_id_positions"),
        ),
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["departments.id"],
            name=op.f("fk_recruitment_requisitions_department_id_departments"),
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"],
            ["branches.id"],
            name=op.f("fk_recruitment_requisitions_branch_id_branches"),
        ),
        sa.ForeignKeyConstraint(
            ["hiring_manager_id"],
            ["employees.id"],
            name=op.f("fk_recruitment_requisitions_hiring_manager_id_employees"),
        ),
        sa.ForeignKeyConstraint(
            ["raised_by"], ["users.id"], name=op.f("fk_recruitment_requisitions_raised_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_recruitment_requisitions_decided_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_requisitions")),
        sa.UniqueConstraint("number", name=op.f("uq_recruitment_requisitions_number")),
    )
    op.create_index(
        op.f("ix_recruitment_requisitions_status"),
        "recruitment_requisitions",
        ["status"],
        unique=False,
    )
    op.create_table(
        "recruitment_jobs",
        sa.Column("requisition_id", sa.Uuid(), nullable=True),
        sa.Column("position_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=140), nullable=False),
        sa.Column("status", sa.String(length=10), server_default="draft", nullable=False),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("branch_id", sa.Uuid(), nullable=True),
        sa.Column("employment_type", sa.String(length=40), nullable=False),
        sa.Column("work_pattern", sa.String(length=8), server_default="on_site", nullable=False),
        sa.Column("openings", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column("closing_date", sa.Date(), nullable=True),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        _money("salary_min"),
        _money("salary_max"),
        sa.Column("show_salary", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("internal_only", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("talent_pool", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("hiring_manager_id", sa.Uuid(), nullable=True),
        sa.Column(
            "criteria", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'closed')", name=op.f("ck_recruitment_jobs_status")
        ),
        sa.CheckConstraint(
            "work_pattern IN ('on_site', 'hybrid', 'remote')",
            name=op.f("ck_recruitment_jobs_work_pattern"),
        ),
        sa.CheckConstraint("openings BETWEEN 1 AND 100", name=op.f("ck_recruitment_jobs_openings")),
        sa.CheckConstraint(
            "salary_min IS NULL OR salary_max IS NULL OR salary_max >= salary_min",
            name=op.f("ck_recruitment_jobs_salary"),
        ),
        sa.ForeignKeyConstraint(
            ["requisition_id"],
            ["recruitment_requisitions.id"],
            name=op.f("fk_recruitment_jobs_requisition_id_recruitment_requisitions"),
        ),
        sa.ForeignKeyConstraint(
            ["position_id"],
            ["positions.id"],
            name=op.f("fk_recruitment_jobs_position_id_positions"),
        ),
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["departments.id"],
            name=op.f("fk_recruitment_jobs_department_id_departments"),
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_recruitment_jobs_branch_id_branches")
        ),
        sa.ForeignKeyConstraint(
            ["hiring_manager_id"],
            ["employees.id"],
            name=op.f("fk_recruitment_jobs_hiring_manager_id_employees"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_recruitment_jobs_created_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_jobs")),
        sa.UniqueConstraint("requisition_id", name=op.f("uq_recruitment_jobs_requisition_id")),
        sa.UniqueConstraint("slug", name=op.f("uq_recruitment_jobs_slug")),
    )
    op.create_index(
        op.f("ix_recruitment_jobs_status"), "recruitment_jobs", ["status"], unique=False
    )
    op.create_table(
        "recruitment_job_questions",
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("text", sa.String(length=300), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column(
            "choices", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("required", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("hr_only", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("knockout", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('yes_no', 'choice', 'text', 'number')",
            name=op.f("ck_recruitment_job_questions_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["recruitment_jobs.id"],
            name=op.f("fk_recruitment_job_questions_job_id_recruitment_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_job_questions")),
    )
    op.create_index(
        op.f("ix_recruitment_job_questions_job_id"),
        "recruitment_job_questions",
        ["job_id"],
        unique=False,
    )
    _seed()


def downgrade() -> None:
    op.drop_index(
        op.f("ix_recruitment_job_questions_job_id"), table_name="recruitment_job_questions"
    )
    op.drop_table("recruitment_job_questions")
    op.drop_index(op.f("ix_recruitment_jobs_status"), table_name="recruitment_jobs")
    op.drop_table("recruitment_jobs")
    op.drop_index(op.f("ix_recruitment_requisitions_status"), table_name="recruitment_requisitions")
    op.drop_table("recruitment_requisitions")
    op.drop_table("recruitment_settings")
    _unseed()
