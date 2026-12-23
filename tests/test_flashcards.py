import re

import pytest
from sqlalchemy import func, select

from ptili.models import Card, Item, ReviewLog, Unit, Word, utcnow
from ptili.services.deck import PAGE_SIZE, Show, build_deck
from ptili.services.queue import Scope, Side
from ptili.services.srs import State


def _unit(session, enrollment, key):
    return session.scalar(
        select(Unit).where(Unit.course_id == enrollment.course_id, Unit.key == key)
    )


def _start(session, enrollment, item, **values):
    data = {"reps": 1, "state": int(State.LEARNING), "direction": "recognize", **values}
    card = Card(enrollment_id=enrollment.id, item_id=item.id, **data)
    session.add(card)
    session.commit()
    return card


def test_deck_filters_and_stages(session, enroll):
    enrollment, other = enroll("it-en"), enroll("fr-en")
    unit = _unit(session, enrollment, "a1-02-numbers")
    items = unit.items
    _start(session, enrollment, items[0])
    _start(session, enrollment, items[1], state=int(State.REVIEW), stability=3.0)
    _start(session, enrollment, items[2], state=int(State.REVIEW), stability=50.0)
    _start(session, enrollment, items[3], reps=0)  # shown but never answered
    _start(session, enrollment, items[4], direction="produce", lapses=2)
    _start(session, other, _unit(session, other, "a1-02-numbers").items[0], lapses=1)

    deck = build_deck(session, enrollment, Scope(unit_id=unit.id), Show.ALL)
    assert [c.item.id for c in deck.cards] == [i.id for i in items]
    assert [c.stage for c in deck.cards[:4]] == ["learning", "familiar", "mastered", "new"]
    assert deck.cards[4].stage == "learning"  # only studied the other way round

    def shown(show):
        return [
            c.item.id for c in build_deck(session, enrollment, Scope(unit_id=unit.id), show).cards
        ]

    assert shown(Show.STARTED) == [i.id for i in (*items[:3], items[4])]
    assert shown(Show.WEAK) == [items[4].id]
    assert shown(Show.NEW) == [i.id for i in (items[3], *items[5:])]


def test_deck_pages(session, enroll):
    enrollment = enroll("it-en")
    total = session.scalar(
        select(func.count()).select_from(Item).where(Item.course_id == enrollment.course_id)
    )
    seen = []
    pages = build_deck(session, enrollment, Scope(), Show.ALL).pages
    for page in range(1, pages + 1):
        seen += [c.item.id for c in build_deck(session, enrollment, Scope(), Show.ALL, page).cards]
    assert len(seen) == len(set(seen)) == total
    assert pages == -(-total // PAGE_SIZE)
    assert build_deck(session, enrollment, Scope(), Show.ALL, 999).page == pages
    assert build_deck(session, enrollment, Scope(), Show.ALL, -5).page == 1


def test_flashcards_tab_without_courses(client):
    page = client.get("/flashcards").text
    assert 'href="/flashcards" aria-current="page"' in page
    assert "You need a course to have flashcards" in page and 'id="deck"' not in page


def test_flashcards_tab(client, session, enroll):
    italian, french = enroll("it-en"), enroll("fr-en")
    page = client.get("/flashcards").text
    assert 'action="/c/it-en/study"' in page  # the first course
    assert re.search(r'value="a1-01-greetings" lang="en" selected', page)
    assert page.count('class="flashcard"') == len(_unit(session, italian, "a1-01-greetings").items)

    # Then the course studied last, in the unit of its newest word.
    card = _start(session, french, _unit(session, french, "a1-03-food").items[0])
    session.add(
        ReviewLog(
            card_id=card.id,
            enrollment_id=french.id,
            mode="flip",
            rating=3,
            correct=True,
            reviewed_at=utcnow(),
        )
    )
    session.commit()
    page = client.get("/flashcards").text
    assert 'action="/c/fr-en/study"' in page
    assert re.search(r'value="a1-03-food" lang="en" selected', page)


def test_browsing_does_not_touch_progress(client, session, enroll):
    enroll("it-en")
    for query in ("", "?unit=all&page=3", "?show=new&side=meaning", "?show=weak"):
        assert client.get(f"/flashcards{query}").status_code == 200, query
    assert session.scalar(select(func.count()).select_from(Card)) == 0


def test_card_sides(client, enroll):
    enroll("it-en")

    def front(query):
        page = client.get(f"/flashcards?unit=a1-01-greetings{query}").text
        return re.search(
            r'flashcard-face front">.*?class="flashcard-text"[^>]*>([^<]+)', page, re.S
        )[1]

    assert front("") == front("&side=nonsense") == "ciao"
    assert front("&side=meaning").startswith("hi")


def test_mixed_sides_and_flags(client, session, enroll):
    enrollment = enroll("it-en")
    unit = _unit(session, enrollment, "a1-02-numbers")
    deck = build_deck(session, enrollment, Scope(unit_id=unit.id, side=Side.MIXED), Show.ALL)
    assert {c.front for c in deck.cards} == {Side.TERM, Side.MEANING}

    page = client.get("/flashcards?unit=a1-02-numbers&side=mixed").text
    faces = re.findall(
        r'flashcard-face (?:front|back)">(.*?)<span class="flashcard-text"', page, re.S
    )
    assert len(faces) == 2 * len(unit.items)
    assert all(re.search(r'flags/(it|en)\.svg[^>]*alt="(Italian|English)"', f) for f in faces)


def test_cloze_cards_show_the_gap_then_the_answer(client, session, enroll):
    enrollment = enroll("it-en")
    item = session.scalar(
        select(Item)
        .join(Word, Item.word_id == Word.id)
        .where(Item.course_id == enrollment.course_id, Word.kind == "cloze")
    )
    page = client.get(f"/flashcards?unit={item.unit.key}").text
    assert "___" in page and f"<mark>{item.answer}</mark>" in page


@pytest.mark.parametrize(
    ("query", "status"),
    [("course=fr-en", 404), ("course=nope", 404), ("unit=nope", 404), ("show=nope", 422)],
)
def test_bad_queries(client, enroll, query, status):
    enroll("it-en")
    assert client.get(f"/flashcards?{query}").status_code == status
