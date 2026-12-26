import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from ptili import db
from ptili.cli import migrate
from ptili.config import ROOT_DIR
from ptili.models import Course, Enrollment
from ptili.services.loader import load_content
from ptili.web import USERNAME_KEY, set_setting

CONTENT = ROOT_DIR / "content"


@pytest.fixture(scope="session")
def template_db(tmp_path_factory) -> Path:
    """A migrated and seeded database, built once and copied for each test."""
    path = tmp_path_factory.mktemp("db") / "template.db"
    url = f"sqlite:///{path}"
    migrate(url)
    db.configure(url)
    with db.session_factory()() as session:
        load_content(session, CONTENT)
        set_setting(session, USERNAME_KEY, "tester")
        session.commit()
    db.get_engine().dispose()
    return path


@pytest.fixture
def db_url(template_db, tmp_path) -> str:
    path = tmp_path / "test.db"
    shutil.copy(template_db, path)
    url = f"sqlite:///{path}"
    db.configure(url)
    return url


@pytest.fixture
def session(db_url):
    with db.session_factory()() as s:
        yield s


@pytest.fixture
def client(db_url):
    from ptili.main import create_app

    # Not the test client's own host name, which isn't one ptili answers to.
    local = "http://127.0.0.1"
    with TestClient(create_app(), base_url=local, headers={"Accept": "text/html"}) as c:
        yield c


@pytest.fixture
def new_client(client, session):
    """A client for an app that has no username yet (before the welcome page)."""
    set_setting(session, USERNAME_KEY, None)
    session.commit()
    return client


@pytest.fixture
def enroll(session):
    def _enroll(slug: str, new_per_day: int = 10) -> Enrollment:
        course = session.scalar(select(Course).where(Course.slug == slug))
        enrollment = Enrollment(course_id=course.id, new_per_day=new_per_day)
        session.add(enrollment)
        session.commit()
        return enrollment

    return _enroll
