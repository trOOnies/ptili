"""add items.reading, a pronunciation guide (pinyin, kana/romaji...) shown with the term

Revision ID: d11b62faa1f0
Revises: 7c10c8b093d8
Create Date: 2026-12-17 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d11b62faa1f0"
down_revision: str | None = "7c10c8b093d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("items") as batch:
        batch.add_column(
            sa.Column("reading", sa.String(length=256), nullable=False, server_default="")
        )


def downgrade() -> None:
    with op.batch_alter_table("items") as batch:
        batch.drop_column("reading")
