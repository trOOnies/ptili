import shutil

import pytest
from sqlalchemy import func, inspect, select

from ptili import db
from ptili.cli import main
from ptili.config import ROOT_DIR, get_settings
from ptili.models import Course


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    """Point the settings (and the shared engine) at a fresh, empty database."""
    path = tmp_path / "cli.db"
    url = f"sqlite:///{path}"
    monkeypatch.setenv("PTILI_DATABASE_URL", url)
    get_settings.cache_clear()
    db.configure(url)
    yield path
    db.get_engine().dispose()
    get_settings.cache_clear()


@pytest.fixture
def broken_content(tmp_path, monkeypatch):
    target = tmp_path / "content"
    shutil.copytree(ROOT_DIR / "content", target)
    (target / "courses/it-en/units/a1-01-greetings.yaml").write_text("items: [", encoding="utf-8")
    monkeypatch.setenv("PTILI_CONTENT_DIR", str(target))
    get_settings.cache_clear()
    return target


def test_check_content(capsys):
    assert main(["check-content"]) == 0
    out = capsys.readouterr().out
    assert "✓ it-en:" in out and "units" in out and "lessons" in out


def test_check_content_reports_errors(broken_content, capsys):
    assert main(["check-content"]) == 1
    assert "invalid YAML" in capsys.readouterr().err


def test_migrate_creates_schema(db_path):
    assert main(["migrate"]) == 0
    assert "courses" in inspect(db.get_engine()).get_table_names()


def test_seed_loads_content_and_is_repeatable(db_path, capsys):
    assert main(["seed"]) == 0
    assert "✓ Loaded 10 courses" in capsys.readouterr().out
    with db.session_factory()() as session:
        assert session.scalar(select(func.count()).select_from(Course)) == 10
    assert main(["seed"]) == 0


def test_seed_reports_removed_content(db_path, tmp_path, monkeypatch, capsys):
    assert main(["seed"]) == 0
    content = tmp_path / "content"
    shutil.copytree(ROOT_DIR / "content", content)
    shutil.rmtree(content / "courses/it-en")
    monkeypatch.setenv("PTILI_CONTENT_DIR", str(content))
    get_settings.cache_clear()
    capsys.readouterr()
    assert main(["seed"]) == 0
    assert "removed course it-en" in capsys.readouterr().out


def test_seed_reports_content_errors(db_path, broken_content, capsys):
    assert main(["seed"]) == 1
    assert "invalid YAML" in capsys.readouterr().err


def test_reset_with_yes(db_path, capsys):
    main(["seed"])
    db.get_engine().dispose()
    assert db_path.exists()
    assert main(["reset", "--yes"]) == 0
    assert not db_path.exists()
    assert not db_path.with_name("cli.db-wal").exists()
    out = capsys.readouterr().out
    assert "Deleted" in out and "backups" not in out


def test_reset_keeps_the_backups(db_path, capsys):
    main(["migrate"])
    copy = db_path.parent / "backups" / "ptili-2026-01-01.db"
    copy.parent.mkdir()
    copy.touch()
    assert main(["reset", "--yes"]) == 0
    assert copy.exists()
    assert str(copy.parent) in capsys.readouterr().out


@pytest.mark.parametrize(("answer", "deleted"), [("yes", True), (" YES ", True), ("no", False)])
def test_reset_asks_first(db_path, monkeypatch, answer, deleted):
    main(["migrate"])
    db.get_engine().dispose()
    monkeypatch.setattr("builtins.input", lambda _prompt: answer)
    assert main(["reset"]) == (0 if deleted else 1)
    assert db_path.exists() is not deleted


def test_reset_refuses_other_databases(monkeypatch, capsys):
    monkeypatch.setenv("PTILI_DATABASE_URL", "postgresql://localhost/ptili")
    get_settings.cache_clear()
    try:
        assert main(["reset", "--yes"]) == 1
    finally:
        get_settings.cache_clear()
    assert "only supports SQLite" in capsys.readouterr().err


def test_unknown_command_exits():
    with pytest.raises(SystemExit):
        main(["frobnicate"])
