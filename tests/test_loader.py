import re
import shutil

import pytest
from sqlalchemy import func, select

from ptili.config import ROOT_DIR
from ptili.models import Card, Course, Item, Lesson, Word, utcnow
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


SHARED = "shared/en-es"


def _items(session, slug):
    course = session.scalar(select(Course).where(Course.slug == slug))
    return {i.key: i for i in session.scalars(select(Item).where(Item.course_id == course.id))}


def test_a_card_is_stored_once_for_both_directions(session):
    english, spain, latin = (_items(session, s) for s in ("en-es", "es-es-en", "es-419-en"))
    father = english["father"]
    assert father.term == "father" and father.translations[0] == "el padre"
    assert spain["el-padre"].term == "el padre" and spain["el-padre"].translations[0] == "father"
    assert father.word_id == spain["el-padre"].word_id == latin["el-padre"].word_id

    # Regional words are sides of the same card, and English learners may use any of them.
    car = english["car"]
    assert car.word_id == spain["el-coche"].word_id == latin["el-carro"].word_id
    assert spain["el-coche"].terms == ["el coche"] and latin["el-carro"].term == "el carro"
    assert {"el coche", "el carro"} <= set(car.translations)
    assert "zumo" in latin["el-jugo"].notes and "jugo" in spain["el-zumo"].notes

    placed = sum(len(items) for items in (english, spain, latin))
    ids = {i.word_id for items in (english, spain, latin) for i in items.values()}
    assert len(ids) < placed / 2


def test_reversed_cards_make_sense(session):
    english, spain = _items(session, "en-es"), _items(session, "es-es-en")
    # Gaps are only filled in the language that has them.
    assert all("___" in i.term for items in (english, spain) for i in items.values() if i.answer)
    # Clues are for the speakers of the language, not for its learners.
    assert english["tall"].translations[0] == "alto (persona o edificio)"
    assert not [i.term for items in (english, spain) for i in items.values() if "(" in i.term]
    # "alto" is both "tall" and "high", so it isn't one card each way.
    assert spain["alto"].word_id != english["tall"].word_id
    assert "coger" not in _items(session, "es-419-en")["tomar"].terms


def test_loading_again_changes_nothing(session):
    def rows():
        items = select(Item.id, Item.word_id, Item.course_id, Item.unit_id, Item.position)
        return session.execute(items).all(), session.execute(select(Word.id, Word.key)).all()

    before = rows()
    report = load_content(session, ROOT_DIR / "content")
    assert rows() == before and report.removed == []
    assert report.words == len(before[1]) < report.items == len(before[0])


@pytest.mark.parametrize(
    ("card", "message"),
    [
        ("{en: father, es: papi}", "used in units"),
        ("{en: a father, es: el padre, key: {en: dad-2}}", "used in units"),
        ("{en: only}", "at least two languages"),
        ("{en: x, fr: y, it: z}", "unknown language"),
        ("{en: x, es: ' '}", "must not be blank"),
        ("{en: x, es: y, learn: [fr]}", "no text in 'fr'"),
        ("{en: x, es: y, color: red}", "Extra inputs"),
        ("{kind: cloze, en: x ___, es: y ___, answer: z}", "exactly one '___' gap"),
        ("{kind: cloze, en: x ___, es: y}", "needs an 'answer'"),
        ("{en: x, es: y, answer: z}", "only used by cloze"),
        ("{en: custom-1, es: y}", "reserved"),
        ("{en: Bread, es: El pan, key: {en: b, es: p}}", "duplicate card"),
    ],
)
def test_shared_card_errors(content_copy, card, message):
    languages = content_copy / "languages.yaml"
    if message == "unknown language":
        text = languages.read_text(encoding="utf-8")
        languages.write_text(text.replace("code: fr", "code: nl"), encoding="utf-8")
    path = content_copy / SHARED / "a1-16-describing.yaml"
    path.write_text(path.read_text(encoding="utf-8") + f"  - {card}\n", encoding="utf-8")
    with pytest.raises(ContentError, match=re.escape(message)):
        parse_all(content_copy)


def test_shared_folder_and_units_must_exist(content_copy):
    (content_copy / SHARED / "a1-99-nope.yaml").write_text("cards: [{en: x, es: y}]\n")
    with pytest.raises(ContentError, match="unknown unit 'a1-99-nope'"):
        parse_all(content_copy)
    shutil.rmtree(content_copy / "shared")
    with pytest.raises(ContentError, match="no cards in content/shared/en-es"):
        parse_all(content_copy)


def test_unit_without_items_is_rejected(content_copy):
    _write(content_copy, f"{IT}/units/a1-99-empty.yaml", "cefr: A1\ntitle: T\n")
    with pytest.raises(ContentError, match="'a1-99-empty' has no items"):
        parse_all(content_copy)


def test_the_same_card_in_two_directions_is_rejected(content_copy):
    _write(content_copy, "courses/en-it/course.yaml", "target: en\nbase: it\ntitle: T\n")
    unit = "cefr: A1\ntitle: T\nitems:\n  - {term: bread, translations: [il pane]}\n"
    _write(content_copy, "courses/en-it/units/a1-01-x.yaml", unit)
    with pytest.raises(ContentError, match=r"duplicate card.*write it once"):
        parse_all(content_copy)
