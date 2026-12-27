"""Command line: ``python -m ptili.cli <command>`` (or ``uv run ptili <command>``)."""

import argparse
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import func, make_url, select

from ptili import server
from ptili.config import ROOT_DIR, get_settings
from ptili.daily_backup import back_up_on_starting
from ptili.db import session_factory
from ptili.models import Course
from ptili.services.loader import ContentError, load_content, parse_all, parse_exercises


def alembic_config(database_url: str | None = None) -> Config:
    cfg = Config(str(ROOT_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", database_url or get_settings().database_url)
    return cfg


def migrate(database_url: str | None = None) -> None:
    """Create or upgrade the database, after today's copy of it if there is none yet."""
    url = database_url or get_settings().database_url
    back_up_on_starting(Path(make_url(url).database or ""))
    command.upgrade(alembic_config(url), "head")


def cmd_check(content_dir: Path) -> int:
    try:
        languages, courses = parse_all(content_dir)
        pairs = {(c.course.target, c.course.base) for c in courses}
        topics = parse_exercises(content_dir, pairs)
    except ContentError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    for course in courses:
        print(
            f"✓ {course.slug}: {len(course.units)} units, {len(course.items)} cards, "
            f"{len(course.lessons)} lessons"
        )
    words = sum(len(topic.words) for topic in topics.values())
    print(f"✓ exercises: {len(topics)} topics, {words} words")
    return 0


def cmd_seed(content_dir: Path) -> int:
    migrate()
    try:
        with session_factory()() as session:
            report = load_content(session, content_dir)
    except ContentError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    print(
        f"✓ Loaded {report.courses} courses, {report.units} units, "
        f"{report.items} cards ({report.words} different), {report.lessons} lessons."
    )
    for removed in report.removed:
        print(f"  removed {removed}")
    return 0


def prepare(content_dir: Path) -> int:
    """Get the database ready to serve the app: up to date, and with the courses."""
    migrate()
    with session_factory()() as session:
        if session.scalar(select(func.count()).select_from(Course)):
            return 0
    print("Loading the courses, only this first time...", flush=True)
    return cmd_seed(content_dir)


def cmd_reset(yes: bool) -> int:
    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        print("reset only supports SQLite databases", file=sys.stderr)
        return 1
    path = Path(url.removeprefix("sqlite:///"))
    if not yes:
        answer = input(f"Delete {path} and ALL progress? Type 'yes' to confirm: ")
        if answer.strip().lower() != "yes":
            print("Cancelled.")
            return 1
    for suffix in ("", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    print(f"Deleted {path}. Run 'seed' to start again.")
    return 0


def main(argv: list[str] | None = None) -> int:
    # A console, or a file the output goes to, that can't show a "✓" (as on Windows).
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    settings = get_settings()
    parser = argparse.ArgumentParser(prog="ptili", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the app, preparing its database if needed")
    serve.add_argument("--host", default=settings.host)
    serve.add_argument("--port", type=int, default=settings.port)
    serve.add_argument("--open", action="store_true", help="open ptili in the browser")
    sub.add_parser("migrate", help="create or upgrade the database schema")
    sub.add_parser("seed", help="migrate, then load the content files into the database")
    sub.add_parser("check-content", help="validate the content files without touching the DB")
    reset = sub.add_parser("reset", help="delete the database, including all progress")
    reset.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    args = parser.parse_args(argv)

    content_dir = settings.content_dir
    if args.command == "serve":
        return server.serve(args.host, args.port, lambda: prepare(content_dir), args.open)
    if args.command == "migrate":
        migrate()
        return 0
    if args.command == "seed":
        return cmd_seed(content_dir)
    if args.command == "check-content":
        return cmd_check(content_dir)
    return cmd_reset(args.yes)


if __name__ == "__main__":
    raise SystemExit(main())
