import re
import shutil

import pytest
from sqlalchemy import func, select

from ptili.config import ROOT_DIR
from ptili.models import Card, Course, Item, Lesson, utcnow
from ptili.services import queue
from ptili.services.loader import ContentError, load_content, parse_all


def test_real_content_is_valid():
    _, courses = parse_all(ROOT_DIR / "content")
    taught_in_english = {
        "it-en",
        "es-es-en",
        "es-419-en",
        "fr-en",
        "de-en",
        "pt-en",
        "zh-en",
        "ja-en",
        "ko-en",
    }
    assert {c.slug for c in courses} == taught_in_english | {"en-es"}


def test_every_language_has_a_flag():
    languages, _ = parse_all(ROOT_DIR / "content")
    for lang in languages.languages:
        assert (ROOT_DIR / "ptili/static/flags" / f"{lang.code}.svg").is_file(), lang.code


def test_seeded_courses(session):
    courses = {c.slug: c for c in session.scalars(select(Course))}
    assert courses["it-en"].target_lang == "it"
    assert courses["en-es"].base_lang == "es"
    assert session.scalar(select(func.count()).select_from(Lesson)) == 125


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


IT = "courses/it-en"
LESSON = f"{IT}/lessons/a1-01-essere-avere.md"
GREETINGS = f"{IT}/units/a1-01-greetings.yaml"


def _write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _remove(root, rel):
    path = root / rel
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def _unit(term="ciao"):
    return f"cefr: A1\ntitle: T\nitems:\n  - {{term: {term}, translations: [x]}}\n"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda r: _write(r, GREETINGS, "items: ["), "invalid YAML"),
        (lambda r: (r / IT).rename(r / "courses/IT_EN"), "invalid course folder name"),
        (
            lambda r: _write(r, f"{IT}/course.yaml", "target: xx\nbase: en\ntitle: T\n"),
            "unknown language 'xx'",
        ),
        (lambda r: _remove(r, f"{IT}/units"), "course has no units"),
        (lambda r: _write(r, f"{IT}/units/Bad Name.yaml", _unit()), "lowercase key"),
        (lambda r: _write(r, f"{IT}/units/a1-99-dup.yaml", _unit()), "used in units"),
        (lambda r: _write(r, f"{IT}/lessons/Bad.md", "---\n"), "lowercase key"),
        (lambda r: _write(r, LESSON, "# no front matter\n"), "must start with a '---'"),
        (lambda r: _write(r, LESSON, "---\ntitle: x\n"), "unterminated front matter"),
        (lambda r: _write(r, LESSON, "---\ntitle: [x\n---\nbody\n"), "invalid YAML"),
        (lambda r: _write(r, LESSON, "---\ntitle: x\nunit: a1-99-nope\n---\n"), "unknown unit"),
        (lambda r: _write(r, LESSON, "---\ntitle: x\nunit: Bad Key\n---\n"), "pattern"),
        (lambda r: _remove(r, "courses"), "no courses found"),
        (
            lambda r: _write(
                r, GREETINGS, "cefr: A1\ntitle: T\nitems:\n  - {term: a, translations: [' ']}\n"
            ),
            "must not be blank",
        ),
        (
            lambda r: _write(
                r,
                GREETINGS,
                "cefr: A1\ntitle: T\nitems:\n  - {term: a, answer: b, translations: [x]}\n",
            ),
            "only used by cloze",
        ),
        (
            lambda r: _write(
                r,
                GREETINGS,
                "cefr: A1\ntitle: T\nitems:\n  - {kind: cloze, term: a ___ c, translations: [x]}\n",
            ),
            "needs an 'answer'",
        ),
        (
            lambda r: _write(
                r,
                GREETINGS,
                "cefr: A1\ntitle: T\nitems:\n"
                "  - {term: ciao, translations: [x]}\n  - {term: Ciao, translations: [y]}\n",
            ),
            "duplicate item key",
        ),
    ],
)
def test_content_errors(content_copy, change, message):
    change(content_copy)
    if not (content_copy / "courses").exists():
        (content_copy / "courses").mkdir()
    with pytest.raises(ContentError, match=re.escape(message)):
        parse_all(content_copy)


def test_keys_of_other_scripts_come_from_the_reading(session):
    zh = session.scalar(select(Course).where(Course.slug == "zh-en"))
    item = session.scalar(select(Item).where(Item.course_id == zh.id, Item.key == "ni-hao"))
    assert item.term == "你好" and item.reading == "nǐ hǎo"


def test_item_without_a_usable_key_is_rejected(content_copy):
    path = content_copy / "courses/it-en/units/a1-99-bad.yaml"
    path.write_text(
        "cefr: A1\ntitle: Bad\nitems:\n  - {term: 你好, translations: [hello]}\n",
        encoding="utf-8",
    )
    with pytest.raises(ContentError, match="set 'key' explicitly"):
        parse_all(content_copy)
