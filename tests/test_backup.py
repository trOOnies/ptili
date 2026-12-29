"""Backups: the one to download, and the one of each day, written on closing."""

import logging
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ptili import backup, db, main

LOCAL = "http://127.0.0.1"


def username_in(path: Path) -> str:
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        return conn.execute("SELECT value FROM settings WHERE key = 'username'").fetchone()[0]


@pytest.fixture
def folder(db_url, tmp_path) -> Path:
    return tmp_path / "backups"


def test_download(client, tmp_path):
    client.post("/settings", data={"username": "Ana", "ui_locale": "en"})
    assert 'href="/settings/backup" download' in client.get("/settings").text
    response = client.get("/settings/backup")
    assert response.status_code == 200
    assert f'filename="ptili-{date.today()}.db"' in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "no-store"
    copy = tmp_path / "copy.db"
    copy.write_bytes(response.content)
    assert username_in(copy) == "Ana"  # the latest changes are in it


def test_the_temporary_file_is_deleted(client, tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    assert client.get("/settings/backup").status_code == 200
    monkeypatch.setattr("ptili.routes.pages.backup", lambda path, dest: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        client.get("/settings/backup")
    assert list((tmp_path / "tmp").iterdir()) == []


def test_no_database_file(client, monkeypatch):
    monkeypatch.setattr("ptili.routes.pages.database_path", lambda: None)
    assert client.get("/settings/backup").status_code == 404


def test_a_copy_on_closing(folder, tmp_path):
    for name in ("Ana", "Eva"):  # the second one of the day replaces the first
        with TestClient(main.create_app(), base_url=LOCAL) as client:
            client.post("/settings", data={"username": name, "ui_locale": "en"})
            assert (tmp_path / "test.db-wal").exists()
        assert [f.name for f in folder.iterdir()] == [f"ptili-{date.today()}.db"]
        assert username_in(folder / f"ptili-{date.today()}.db") == name
        # The database is whole in its own file, so it can be copied or replaced.
        assert not (tmp_path / "test.db-wal").exists()


def test_a_failed_copy_does_not_stop_the_closing(folder, monkeypatch, caplog):
    def full(path, day):
        raise OSError("No space left on device")

    monkeypatch.setattr(main, "daily_backup", full)
    with caplog.at_level(logging.ERROR), TestClient(main.create_app(), base_url=LOCAL):
        pass
    assert "couldn't write today's backup" in caplog.text


def test_only_the_latest_days_are_kept(folder, tmp_path):
    folder.mkdir()
    (folder / "ptili-mine.db").write_text("not one of its own")
    first = date(2026, 1, 30)
    for n in range(5):
        backup.daily_backup(tmp_path / "test.db", first + timedelta(days=n), keep=3)
    assert sorted(f.name for f in folder.iterdir()) == [
        "ptili-2026-02-01.db",
        "ptili-2026-02-02.db",
        "ptili-2026-02-03.db",
        "ptili-mine.db",
    ]


def test_only_a_database_in_a_file_has_copies(db_url, tmp_path):
    assert backup.database_path() == tmp_path / "test.db"
    db.configure(f"sqlite:///{tmp_path / 'nothing-yet.db'}")
    assert backup.database_path() is None
    db.configure("sqlite:///:memory:")
    assert backup.database_path() is None
