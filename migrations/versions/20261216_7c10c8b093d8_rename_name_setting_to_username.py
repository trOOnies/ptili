"""rename the name setting to username

The name was optional and free-form; a username is required and follows stricter rules.
A stored name that doesn't follow them is dropped, so the welcome page asks for one.

Revision ID: 7c10c8b093d8
Revises: a0f4afd04728
Create Date: 2026-12-16 19:00:00
"""

import re
import unicodedata
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c10c8b093d8"
down_revision: str | None = "a0f4afd04728"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A copy of ptili.web.USERNAME_RE as it was when this migration was written.
USERNAME_RE = re.compile(r"[^\W\d_][\w.\-]{1,31}")

settings = sa.table("settings", sa.column("key", sa.String), sa.column("value", sa.String))


def upgrade() -> None:
    conn = op.get_bind()
    name = conn.scalar(sa.select(settings.c.value).where(settings.c.key == "name"))
    conn.execute(sa.delete(settings).where(settings.c.key.in_(["name", "username"])))
    if name is not None:
        name = unicodedata.normalize("NFC", name.strip())
        if USERNAME_RE.fullmatch(name):
            conn.execute(sa.insert(settings).values(key="username", value=name))


def downgrade() -> None:
    op.execute(sa.update(settings).where(settings.c.key == "username").values(key="name"))
