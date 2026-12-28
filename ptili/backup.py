"""Copies of the database: one a day in ``backups/``, next to it, and the one to download."""

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from ptili import db

BACKUPS_KEPT = 14


def database_path() -> Path | None:
    """The file of the database in use. None if there is none, as with one in memory."""
    engine = db.get_engine()
    if engine.dialect.name != "sqlite" or engine.url.database in (None, "", ":memory:"):
        return None
    path = Path(engine.url.database)
    return path if path.is_file() else None


def backup(path: Path, dest: Path) -> None:
    """A copy of the database at ``path`` in ``dest``, one self-contained file. SQLite's
    backup API takes a consistent copy even while the app is writing."""
    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(dest)) as copy:
        source.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")  # no -wal file next to the copy


def daily_backup(path: Path, day: date, keep: int = BACKUPS_KEPT) -> Path:
    """The copy of ``day`` (``backups/ptili-YYYY-MM-DD.db``, replaced by a later one of the same
    day), keeping the ``keep`` latest. Written next to its final name first, so a copy cut short
    never replaces a good one."""
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    final = folder / f"ptili-{day.isoformat()}.db"
    partial = final.with_suffix(".partial")
    backup(path, partial)
    partial.replace(final)
    for old in sorted(folder.glob("ptili-????-??-??.db"))[:-keep]:
        old.unlink()
    return final
