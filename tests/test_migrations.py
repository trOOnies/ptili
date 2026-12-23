import pytest
from alembic import command
from sqlalchemy import create_engine, text

from ptili.cli import alembic_config


@pytest.mark.parametrize(
    ("name", "username"),
    [("Ana", "Ana"), ("  José ", "José"), ("Ana María", None), ("x", None), (None, None)],
)
def test_name_setting_becomes_username(tmp_path, name, username):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    command.upgrade(alembic_config(url), "a0f4afd04728")
    engine = create_engine(url)
    if name is not None:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO settings VALUES ('name', :v)"), {"v": name})

    command.upgrade(alembic_config(url), "head")
    with engine.connect() as conn:
        rows = dict(conn.execute(text("SELECT key, value FROM settings")).all())
    assert rows == ({"username": username} if username else {})

    command.downgrade(alembic_config(url), "a0f4afd04728")
    with engine.connect() as conn:
        rows = dict(conn.execute(text("SELECT key, value FROM settings")).all())
    assert rows == ({"name": username} if username else {})
    engine.dispose()


def test_spanish_course_becomes_spanish_spain(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    command.upgrade(alembic_config(url), "d11b62faa1f0")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO languages VALUES ('es', 'Spanish', 'Español')"))
        conn.execute(text("INSERT INTO languages VALUES ('en', 'English', 'English')"))
        conn.execute(
            text(
                "INSERT INTO courses (id, slug, target_lang, base_lang, title, description) "
                "VALUES (1, 'es-en', 'es', 'en', 'Spanish', '')"
            )
        )

    def slugs():
        with engine.connect() as conn:
            return [row[0] for row in conn.execute(text("SELECT slug FROM courses"))]

    command.upgrade(alembic_config(url), "head")
    assert slugs() == ["es-es-en"]
    command.downgrade(alembic_config(url), "d11b62faa1f0")
    assert slugs() == ["es-en"]
    engine.dispose()
