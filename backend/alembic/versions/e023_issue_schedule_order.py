"""Add per-milestone issue ordering."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e023"
down_revision: str | None = "e022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "issue_milestones",
        sa.Column("schedule_order", sa.Integer(), nullable=False, server_default="0"),
    )

    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            """
            SELECT issue_milestones.issue_id, issue_milestones.milestone_id
            FROM issue_milestones
            JOIN issues ON issues.id = issue_milestones.issue_id
            ORDER BY issue_milestones.milestone_id, issues.created_at, issues.id
            """
        )
    ).all()
    order_by_milestone: dict[str, int] = {}
    for row in rows:
        position = order_by_milestone.get(row.milestone_id, 0)
        connection.execute(
            sa.text(
                "UPDATE issue_milestones SET schedule_order = :position "
                "WHERE issue_id = :issue_id AND milestone_id = :milestone_id"
            ),
            {"position": position, "issue_id": row.issue_id, "milestone_id": row.milestone_id},
        )
        order_by_milestone[row.milestone_id] = position + 1

    op.create_index(
        "ix_issue_milestones_milestone_order",
        "issue_milestones",
        ["milestone_id", "schedule_order"],
    )


def downgrade() -> None:
    op.drop_index("ix_issue_milestones_milestone_order", table_name="issue_milestones")
    op.drop_column("issue_milestones", "schedule_order")
