"""add placement tests, words and lessons placed as known, and exercise results

Revision ID: 8b3f6d20c1a7
Revises: c4d7e2a91f35
Create Date: 2026-12-25 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8b3f6d20c1a7"
down_revision: str | None = "c4d7e2a91f35"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Plain ADD COLUMN: recreating "cards" would delete the reviews that point to it.
    for table in ("cards", "lesson_progress"):
        op.add_column(
            table, sa.Column("placed", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    op.create_table(
        "placements",
        sa.Column("enrollment_id", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("answers", sa.JSON(), nullable=False),
        sa.Column("question", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["enrollment_id"], ["enrollments.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("enrollment_id"),
    )
    op.create_table(
        "exercise_results",
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("topic", sa.String(length=32), nullable=False),
        sa.Column("activity", sa.String(length=16), nullable=False),
        sa.Column("best", sa.Integer(), nullable=False),
        sa.Column("rounds", sa.Integer(), nullable=False),
        sa.Column("played_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("course_id", "topic", "activity"),
    )


def downgrade() -> None:
    op.drop_table("exercise_results")
    op.drop_table("placements")
    for table in ("lesson_progress", "cards"):
        op.drop_column(table, "placed")
