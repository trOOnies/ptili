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
