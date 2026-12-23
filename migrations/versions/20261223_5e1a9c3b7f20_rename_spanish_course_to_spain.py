"""rename the Spanish course to Spanish (Spain)

Spanish is now taught as two courses, Spain (es-es-en) and Latin America (es-419-en).
The old es-en course was Spain-first, so it becomes es-es-en and keeps its progress.

Revision ID: 5e1a9c3b7f20
Revises: d11b62faa1f0
Create Date: 2026-12-23 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5e1a9c3b7f20"
down_revision: str | None = "d11b62faa1f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

courses = sa.table("courses", sa.column("slug", sa.String))


def _rename(old: str, new: str) -> None:
    conn = op.get_bind()
    if conn.scalar(sa.select(sa.func.count()).select_from(courses).where(courses.c.slug == new)):
        return
    conn.execute(sa.update(courses).where(courses.c.slug == old).values(slug=new))


def upgrade() -> None:
    _rename("es-en", "es-es-en")


def downgrade() -> None:
    _rename("es-es-en", "es-en")
