import re

import pytest
from sqlalchemy import func, select

from ptili.config import ROOT_DIR
from ptili.models import Card, Course, Item, ReviewLog, Word, utcnow
from ptili.services import queue
from ptili.services.loader import load_content
from ptili.services.study import Mode, submit_answer


def _add(client, course="it-en", term="il gufo", translation="owl", **extra):
    data = {"course": course, "term": term, "translation": translation, **extra}
    return client.post("/flashcards/new", data=data, follow_redirects=False)


def _placed(session) -> dict[str, Item]:
    rows = session.execute(
        select(Course.slug, Item)
        .join(Item, Item.course_id == Course.id)
        .join(Word, Item.word_id == Word.id)
        .where(Word.source == "custom")
    )
    return {slug: item for slug, item in rows}


def test_custom_cards_are_marked_and_studied(client, session, enroll):
    enrollment = enroll("it-en")
    response = _add(client, term="il gufo\nla civetta", translation="owl", notes="A bird.")
    assert response.headers["location"] == "/flashcards?course=it-en&unit=custom&done=added"
    word = session.scalar(select(Word).where(Word.source == "custom"))
    assert word.key is None and word.texts == {"it": ["il gufo", "la civetta"], "en": ["owl"]}
    assert session.scalar(select(func.count()).where(Word.source != "custom")) > 4000

    page = client.get(response.headers["location"]).text
    assert "Card added." in page and "il gufo" in page and "· Yours" in page
    assert page.count('class="flashcard"') == 1 and "Your cards (1)" in page

    # It comes before ptili's new words, and has its own practice.
    item = _placed(session)["it-en"]
    assert queue.next_new_item(session, enrollment, queue.Scope()).id == item.id
    page = client.get("/c/it-en/study?unit=custom&side=meaning").text
    assert re.search(r'id="prompt" lang="en">owl<', page) and "Your cards" in page


def test_custom_cards_work_in_both_directions(client, session, enroll):
    enroll("en-es")
    _add(client, "en-es", "owl", "el búho")
    placed = _placed(session)
    # Added learning English, also there for both courses that teach Spanish.
    assert set(placed) == {"en-es", "es-es-en", "es-419-en"}
    assert len({item.word_id for item in placed.values()}) == 1
    assert placed["es-es-en"].term == "el búho" and placed["es-es-en"].translations == ["owl"]


def test_regional_custom_cards(client, session, enroll):
    enroll("es-419-en")
    _add(client, "es-419-en", "el tecolote", "owl")
    assert set(_placed(session)) == {"es-419-en", "en-es"}


def test_a_card_needs_its_course(client, session, enroll):
    assert _add(client, "xx-en").status_code == 404
    assert _add(client, "it-en").status_code == 409  # not enrolled
    assert session.scalar(select(func.count()).where(Word.source == "custom")) == 0
    enroll("fr-en")
    assert client.get("/flashcards/new?course=it-en").status_code == 404
    assert "Add a flashcard" in client.get("/flashcards/new").text


@pytest.mark.parametrize(
    ("term", "translation", "message"),
    [
        (" \n ", "owl", "Write something here."),
        ("gufo", "", "Write something here."),
        ("x" * 201, "owl", "This text is too long."),
        ("\n".join(f"w{n}" for n in range(11)), "owl", "Use at most 10 lines."),
        ("Pane", "bread", "This card already exists:"),  # il pane
    ],
)
def test_bad_cards(client, session, enroll, term, translation, message):
    enroll("it-en")
    response = _add(client, term=term, translation=translation, notes="keep me")
    assert response.status_code == 422
    assert message in response.text and 'value="keep me"' in response.text
    assert session.scalar(select(func.count()).where(Word.source == "custom")) == 0


def test_custom_cards_are_not_duplicated(client, session, enroll):
    enroll("it-en")
    assert _add(client).status_code == 303
    assert _add(client, term="Gufo").status_code == 422
    # The same word with another meaning is another card.
    assert _add(client, translation="night owl").status_code == 303


def test_edit_and_delete(client, session, enroll):
    enrollment = enroll("it-en")
    _add(client, term="il guffo")
    item = _placed(session)["it-en"]
    card = queue.introduce(session, enrollment, item, utcnow())
    submit_answer(session, enrollment, card, Mode.FLIP, now=utcnow(), rating=3)

    page = client.get(f"/flashcards/{item.id}/edit").text
    assert ">il guffo</textarea>" in page
    data = {"term": "il gufo", "translation": "owl", "example": "Un gufo.", "notes": "<b>!"}
    response = client.post(f"/flashcards/{item.id}/edit", data=data)
    assert "Card saved." in response.text and "&lt;b&gt;!" in response.text
    session.expire_all()
    assert item.term == "il gufo" and item.example == "Un gufo."
    assert session.get(Card, card.id).reps == 1  # progress is kept

    response = client.post(f"/flashcards/{item.id}/delete")
    assert "Card deleted." in response.text and "added any cards" in response.text
    session.expire_all()
    for model in (Card, ReviewLog):
        assert session.scalar(select(func.count()).select_from(model)) == 0
    assert _placed(session) == {}


def test_only_custom_cards_can_be_changed(client, session, enroll):
    enroll("it-en")
    ciao = session.scalar(select(Item).where(Item.key == "ciao"))
    for item_id in (ciao.id, 10**6):
        assert client.get(f"/flashcards/{item_id}/edit").status_code == 404
        assert client.post(f"/flashcards/{item_id}/delete").status_code == 404
    assert session.get(Item, ciao.id) is not None


def test_loading_the_content_keeps_custom_cards(client, session, enroll):
    enroll("it-en")
    _add(client)
    before = {slug: item.id for slug, item in _placed(session).items()}
    report = load_content(session, ROOT_DIR / "content")
    assert report.removed == []
    assert {slug: item.id for slug, item in _placed(session).items()} == before


def test_reading_field_only_where_it_helps(client, session, enroll):
    enroll("it-en"), enroll("ja-en")
    assert 'name="reading"' not in client.get("/flashcards/new?course=it-en").text
    assert 'name="reading"' in client.get("/flashcards/new?course=ja-en").text
    _add(client, "ja-en", "梟", "owl", reading="fukurō")
    assert _placed(session)["ja-en"].reading == "fukurō"
