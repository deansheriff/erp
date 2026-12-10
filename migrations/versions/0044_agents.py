"""The AI workforce, stage 18a (ADR 0041): the limits, agents, tasks and their timelines,
the permissions (Organisation Administrators manage agents; giving tasks is granted to no
other role by default), and TSK- numbers.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-10 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version
from sqlalchemy.dialects import postgresql

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG = "organization"
PERMISSIONS = [("agents.task.give", False), ("agents.agent.manage", True)]
TEMPLATE_GRANTS = {"organization_administrator": {k: ORG for k, _ in PERMISSIONS}}
SEQUENCES = [("agent_task", "TSK-")]


def seed_defaults(conn: sa.Connection) -> None:
    """The limits row (to confirm). Tests call this after a reset."""
    conn.execute(
        sa.text(
            "INSERT INTO agent_settings (id, task_cap, step_cap) VALUES (1, 100, 25) "
            "ON CONFLICT (id) DO UPDATE SET task_cap = 100, step_cap = 25"
        )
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


def upgrade() -> None:
    op.create_table(
        "agent_settings",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("task_cap", sa.Integer(), server_default="100", nullable=False),
        sa.Column("step_cap", sa.Integer(), server_default="25", nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_agent_settings_one_row")),
        sa.CheckConstraint("task_cap BETWEEN 1 AND 10000", name=op.f("ck_agent_settings_task_cap")),
        sa.CheckConstraint("step_cap BETWEEN 5 AND 200", name=op.f("ck_agent_settings_step_cap")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_settings")),
    )
    op.create_table(
        "agents",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("job", sa.String(length=160), nullable=False),
        sa.Column("instructions", sa.Text(), server_default="", nullable=False),
        sa.Column("role_id", sa.Uuid(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_agents_user_id_users")),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], name=op.f("fk_agents_role_id_roles")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_agents_created_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agents")),
        sa.UniqueConstraint("user_id", name=op.f("uq_agents_user_id")),
        sa.UniqueConstraint("name", name=op.f("uq_agents_name")),
    )
    op.create_table(
        "agent_tasks",
        sa.Column("number", sa.String(length=20), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("given_by", sa.Uuid(), nullable=False),
        sa.Column("request", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=10), server_default="queued", nullable=False),
        sa.Column("waiting_for", sa.String(length=10), nullable=True),
        sa.Column("steps", sa.Integer(), server_default="0", nullable=False),
        sa.Column("step_budget", sa.Integer(), nullable=False),
        sa.Column(
            "transcript",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("input_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error", sa.String(length=200), nullable=True),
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
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'working', 'waiting', 'done', 'failed', 'cancelled')",
            name=op.f("ck_agent_tasks_status"),
        ),
        sa.CheckConstraint(
            "waiting_for IS NULL OR waiting_for IN ('question', 'steps')",
            name=op.f("ck_agent_tasks_waiting_for"),
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"], ["agents.id"], name=op.f("fk_agent_tasks_agent_id_agents")
        ),
        sa.ForeignKeyConstraint(
            ["given_by"], ["users.id"], name=op.f("fk_agent_tasks_given_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_tasks")),
        sa.UniqueConstraint("number", name=op.f("uq_agent_tasks_number")),
    )
    for column in ("agent_id", "given_by", "status"):
        op.create_index(op.f(f"ix_agent_tasks_{column}"), "agent_tasks", [column], unique=False)
    op.create_table(
        "agent_task_events",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("text", sa.Text(), server_default="", nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('request', 'message', 'question', 'answer', 'lookup', 'result', 'note', "
            "'error')",
            name=op.f("ck_agent_task_events_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["agent_tasks.id"],
            name=op.f("fk_agent_task_events_task_id_agent_tasks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_task_events")),
    )
    op.create_index(
        op.f("ix_agent_task_events_task_id"), "agent_task_events", ["task_id"], unique=False
    )
    _seed()


def downgrade() -> None:
    op.drop_index(op.f("ix_agent_task_events_task_id"), table_name="agent_task_events")
    op.drop_table("agent_task_events")
    for column in ("agent_id", "given_by", "status"):
        op.drop_index(op.f(f"ix_agent_tasks_{column}"), table_name="agent_tasks")
    op.drop_table("agent_tasks")
    op.drop_table("agents")
    op.drop_table("agent_settings")
    _unseed()
