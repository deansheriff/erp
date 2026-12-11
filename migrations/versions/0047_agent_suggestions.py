"""The AI workforce (ADR 0041): which fields of a draft the agent filled with its own
suggestion, so the person checks them.

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-11 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_drafts",
        sa.Column(
            "suggested",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("agent_drafts", "suggested")
