import shutil

import pytest
from sqlalchemy import func, select

from ptili.config import ROOT_DIR
from ptili.models import Card, Course, Item, Lesson, utcnow
from ptili.services import queue
from ptili.services.loader import ContentError, load_content, parse_all


def test_real_content_is_valid():
    _, courses = parse_all(ROOT_DIR / "content")
    assert {c.slug for c in courses} == {"en-es", "es-en", "it-en"}


def test_seeded_courses(session):
    courses = {c.slug: c for c in session.scalars(select(Course))}
    assert courses["it-en"].target_lang == "it"
    assert courses["en-es"].base_lang == "es"
    assert session.scalar(select(func.count()).select_from(Lesson)) == 9


def test_lesson_markdown_is_rendered_without_raw_html(session):
    lesson = session.scalar(select(Lesson).where(Lesson.key == "a1-01-essere-avere"))
    assert "<table>" in lesson.body_html
    assert "<script" not in lesson.body_html


@pytest.fixture
def content_copy(tmp_path):
    target = tmp_path / "content"
    shutil.copytree(ROOT_DIR / "content", target)
    return target


def test_reseeding_after_edit_keeps_progress(session, enroll, content_copy):
    enrollment = enroll("it-en")
    card = queue.next_card(session, enrollment, utcnow())
    session.commit()
    item_key = card.item.key

    unit_file = content_copy / "courses/it-en/units/a1-01-greetings.yaml"
    unit_file.write_text(
        unit_file.read_text(encoding="utf-8").replace(
            "translations: [hi, bye]", "translations: [hey]"
        ),
        encoding="utf-8",
    )
    load_content(session, content_copy)
    session.expire_all()

    item = session.scalar(select(Item).where(Item.key == item_key))
    assert item.translations == ["hey"]
    assert session.get(Card, card.id) is not None


def test_removed_items_are_deleted(session, content_copy):
    path = content_copy / "courses/it-en/units/a1-02-numbers.yaml"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if "term: zero" not in ln]
    path.write_text("\n".join(lines), encoding="utf-8")
    report = load_content(session, content_copy)
    assert "it-en item zero" in report.removed
    it_en = session.scalar(select(Course).where(Course.slug == "it-en"))
    assert (
        session.scalar(select(Item).where(Item.key == "zero", Item.course_id == it_en.id)) is None
    )


def test_invalid_content_is_rejected(content_copy):
    path = content_copy / "courses/it-en/units/a1-02-numbers.yaml"
    path.write_text("cefr: Z9\ntitle: x\nitems: []\n", encoding="utf-8")
    with pytest.raises(ContentError):
        parse_all(content_copy)


def test_cloze_needs_a_gap(content_copy):
    path = content_copy / "courses/it-en/units/a1-99-bad.yaml"
    path.write_text(
        "cefr: A1\ntitle: Bad\nitems:\n"
        "  - {kind: cloze, term: no gap, answer: x, translations: [y]}\n",
        encoding="utf-8",
    )
    with pytest.raises(ContentError, match="gap"):
        parse_all(content_copy)
