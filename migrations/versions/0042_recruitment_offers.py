"""Recruitment, stage 17e (ADR 0040): offers, their approval and the hire. Adds the offer
letter template and default probation to the settings, the offers table and its OFF-
numbers, the offer permissions (HR Officers draft, HR Managers draft and approve), and an
HR document category "CV" so a hire's CV is filed on their record.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-11 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version
from sqlalchemy.dialects import postgresql

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG = "organization"
PERMISSIONS = [
    ("recruitment.offer.draft", True),
    ("recruitment.offer.approve", True),
]
TEMPLATE_GRANTS = {
    "organization_administrator": {key: ORG for key, _ in PERMISSIONS},
    "hr_manager": {key: ORG for key, _ in PERMISSIONS},
    "hr_officer": {"recruitment.offer.draft": ORG},
}
SEQUENCES = [("offer", "OFF-")]

# The default letter (to confirm): HR edits it in Recruitment settings → Offers.
LETTER = (
    "Dear {first_name} {last_name},\n\n"
    "Offer of employment: {position}\n\n"
    "We are pleased to offer you the role of {job} at {organisation}, starting on "
    "{start_date}.\n\n"
    "Your monthly gross salary will be {salary}, paid through our payroll less tax, "
    "pension and other deductions the law requires.\n\n"
    "Your first {probation} will be a probation period.\n\n"
    "{terms}\n\n"
    "This offer is open until {expiry_date}. Please accept or decline it through the link "
    "in our email.\n\n"
    "We look forward to welcoming you.\n\n"
    "Yours sincerely,\n"
    "The {organisation} recruitment team"
)


def seed_defaults(conn: sa.Connection) -> None:
    """The offer letter's default wording. Tests call this after a reset."""
    conn.execute(
        sa.text(
            "UPDATE recruitment_settings SET offer_letter = :l WHERE id = 1 AND offer_letter = ''"
        ),
        {"l": LETTER},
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
    conn.execute(
        sa.text(
            "INSERT INTO employee_document_categories (id, name, field_class) "
            "VALUES (gen_random_uuid(), 'CV', 'personal') ON CONFLICT (name) DO NOTHING"
        )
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
    # The CV category stays: documents may have been filed under it.
    bump_authz_version()


def upgrade() -> None:
    op.add_column(
        "recruitment_settings",
        sa.Column("offer_letter", sa.Text(), server_default="", nullable=False),
    )
    op.add_column(
        "recruitment_settings",
        sa.Column("probation_months", sa.SmallInteger(), server_default="6", nullable=False),
    )
    op.create_table(
        "recruitment_offers",
        sa.Column("number", sa.String(length=20), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("position_id", sa.Uuid(), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("salary", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("probation_months", sa.SmallInteger(), nullable=False),
        sa.Column("work_email", sa.String(length=254), nullable=False),
        sa.Column("expiry_days", sa.SmallInteger(), nullable=False),
        sa.Column("terms", sa.Text(), server_default="", nullable=False),
        sa.Column("letter", sa.Text(), server_default="", nullable=False),
        sa.Column("status", sa.String(length=10), server_default="draft", nullable=False),
        sa.Column("drafted_by", sa.Uuid(), nullable=False),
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
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answer_note", sa.Text(), nullable=True),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column(
            "hire_problems",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("invited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'waiting', 'returned', 'sent', 'accepted', 'declined', 'expired')",
            name=op.f("ck_recruitment_offers_status"),
        ),
        sa.CheckConstraint("salary >= 0", name=op.f("ck_recruitment_offers_salary")),
        sa.CheckConstraint(
            "probation_months BETWEEN 0 AND 24", name=op.f("ck_recruitment_offers_probation")
        ),
        sa.CheckConstraint(
            "expiry_days BETWEEN 1 AND 90", name=op.f("ck_recruitment_offers_expiry")
        ),
        sa.ForeignKeyConstraint(
            ["application_id"],
            ["recruitment_applications.id"],
            name=op.f("fk_recruitment_offers_application_id_recruitment_applications"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["position_id"],
            ["positions.id"],
            name=op.f("fk_recruitment_offers_position_id_positions"),
        ),
        sa.ForeignKeyConstraint(
            ["drafted_by"], ["users.id"], name=op.f("fk_recruitment_offers_drafted_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_recruitment_offers_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_recruitment_offers_employee_id_employees"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recruitment_offers")),
        sa.UniqueConstraint("number", name=op.f("uq_recruitment_offers_number")),
    )
    for column in ("application_id", "status"):
        op.create_index(
            op.f(f"ix_recruitment_offers_{column}"), "recruitment_offers", [column], unique=False
        )
    _seed()


def downgrade() -> None:
    for column in ("application_id", "status"):
        op.drop_index(op.f(f"ix_recruitment_offers_{column}"), table_name="recruitment_offers")
    op.drop_table("recruitment_offers")
    op.drop_column("recruitment_settings", "probation_months")
    op.drop_column("recruitment_settings", "offer_letter")
    _unseed()
