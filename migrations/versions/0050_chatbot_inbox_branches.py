"""The restaurant chat bot, stage 16f (ADR 0039): an inbox answers for a list of branches,
each with its own transfer account and Chatwoot team. Each inbox's branch and account
move into one row, so existing inboxes work as before. The contact's last branch is
remembered for next time.

Revision ID: 0050
Revises: 0049
Create Date: 2026-12-20 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chatbot_inbox_branches",
        sa.Column("chatbot_inbox_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("transfer_account_id", sa.Uuid(), nullable=True),
        sa.Column("team_id", sa.Integer(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["chatbot_inbox_id"],
            ["chatbot_inboxes.id"],
            name=op.f("fk_chatbot_inbox_branches_chatbot_inbox_id_chatbot_inboxes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"],
            ["branches.id"],
            name=op.f("fk_chatbot_inbox_branches_branch_id_branches"),
        ),
        sa.ForeignKeyConstraint(
            ["transfer_account_id"],
            ["bank_accounts.id"],
            name=op.f("fk_chatbot_inbox_branches_transfer_account_id_bank_accounts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_inbox_branches")),
        sa.UniqueConstraint(
            "chatbot_inbox_id",
            "branch_id",
            name=op.f("uq_chatbot_inbox_branches_chatbot_inbox_id_branch_id"),
        ),
    )
    op.create_index("ix_chatbot_inbox_branches_branch_id", "chatbot_inbox_branches", ["branch_id"])
    op.execute(
        "INSERT INTO chatbot_inbox_branches "
        "(id, chatbot_inbox_id, position, branch_id, transfer_account_id) "
        "SELECT gen_random_uuid(), id, 0, branch_id, transfer_account_id FROM chatbot_inboxes"
    )
    op.drop_index("ix_chatbot_inboxes_branch_id", table_name="chatbot_inboxes")
    op.drop_column("chatbot_inboxes", "transfer_account_id")
    op.drop_column("chatbot_inboxes", "branch_id")

    op.add_column("chatbot_contacts", sa.Column("last_branch_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_chatbot_contacts_last_branch_id_branches"),
        "chatbot_contacts",
        "branches",
        ["last_branch_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_chatbot_contacts_last_branch_id_branches"), "chatbot_contacts", type_="foreignkey"
    )
    op.drop_column("chatbot_contacts", "last_branch_id")

    op.add_column("chatbot_inboxes", sa.Column("branch_id", sa.Uuid(), nullable=True))
    op.add_column("chatbot_inboxes", sa.Column("transfer_account_id", sa.Uuid(), nullable=True))
    # Each inbox keeps its first branch; an inbox with none can't be kept.
    op.execute(
        "UPDATE chatbot_inboxes i SET branch_id = b.branch_id, "
        "transfer_account_id = b.transfer_account_id FROM ("
        "SELECT DISTINCT ON (chatbot_inbox_id) chatbot_inbox_id, branch_id, transfer_account_id "
        "FROM chatbot_inbox_branches ORDER BY chatbot_inbox_id, position) b "
        "WHERE b.chatbot_inbox_id = i.id"
    )
    op.execute("DELETE FROM chatbot_inboxes WHERE branch_id IS NULL")
    op.alter_column("chatbot_inboxes", "branch_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_chatbot_inboxes_branch_id_branches"),
        "chatbot_inboxes",
        "branches",
        ["branch_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_chatbot_inboxes_transfer_account_id_bank_accounts"),
        "chatbot_inboxes",
        "bank_accounts",
        ["transfer_account_id"],
        ["id"],
    )
    op.create_index("ix_chatbot_inboxes_branch_id", "chatbot_inboxes", ["branch_id"])
    op.drop_table("chatbot_inbox_branches")
