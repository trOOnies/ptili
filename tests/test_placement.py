import random
import re
from collections import Counter

import pytest
from sqlalchemy import func, select

from ptili.models import (
    Card,
    Course,
    Enrollment,
    Item,
    LessonProgress,
    Placement,
    ReviewLog,
    utcnow,
)
from ptili.services import placement, queue
from ptili.services.study import Mode, build_options


def _take(session, enrollment, level, rng):
    """Take the test as someone who knows exactly the first ``level`` units."""
    now = utcnow()
    test = placement.begin(session, enrollment, now, rng)
    asked = []
    while test.finished_at is None:
        question = placement.current_question(session, enrollment, test)
        asked.append(question)
        reply = {}
        if question.item.unit.position < level:
            reply = (
                {"choice": question.item.id}
                if question.mode == Mode.CHOICE
                else {"typed": question.answer}
            )
        placement.answer(session, enrollment, test, now, **reply, rng=rng)
    return test, asked


@pytest.mark.parametrize("level", [0, 1, 8, 15, 21])
def test_finds_the_level(session, enroll, level):
    enrollment = enroll("fr-en")
    test, asked = _take(session, enrollment, level, random.Random(level))
    result = placement.result(session, enrollment, test)
    assert abs(result.level - level) <= 1
    assert result.asked == len(asked) <= placement.MAX_QUESTIONS
    assert result.right == sum(q.item.unit.position < level for q in asked)
    assert len({q.item.id for q in asked}) == len(asked)  # nothing is asked twice
    if level:
        assert len(asked) >= placement.MIN_QUESTIONS
    else:  # beginners don't go through the whole test
        assert len(asked) < placement.MIN_QUESTIONS


def test_adapts_to_long_courses_and_other_scripts(session, enroll):
    italian = enroll("it-en")
    test, asked = _take(session, italian, 30, random.Random(3))
    assert abs(placement.result(session, italian, test).level - 30) <= 3
    # Questions close in on the level: the last ones are nearer than the first ones.
    away = [abs(q.item.unit.position - 30) for q in asked]
    assert sum(away[-8:]) < sum(away[:8]) + 8
    assert {q.mode for q in asked} == {Mode.CHOICE, Mode.TYPED}

    japanese = enroll("ja-en")
    test, _ = _take(session, japanese, 10, random.Random(4))
    assert abs(placement.result(session, japanese, test).level - 10) <= 1


def test_right_answers_raise_the_level_and_wrong_ones_lower_it():
    start = placement.estimate(placement.beliefs(21, []))
    up = placement.estimate(placement.beliefs(21, [(10, Mode.CHOICE, True)] * 3))
    down = placement.estimate(placement.beliefs(21, [(10, Mode.CHOICE, False)] * 3))
    assert down < start < up
    # A lucky guess in a multiple choice proves less than a typed answer.
    guess = placement.beliefs(21, [(10, Mode.CHOICE, True)])
    typed = placement.beliefs(21, [(10, Mode.TYPED, True)])
    assert sum(guess[:5]) > sum(typed[:5])


def test_units_that_tell_the_same_take_turns():
    belief = placement.beliefs(21, [])
    rng, asked = random.Random(1), Counter()
    for _ in range(4):
        asked[placement.choose_unit(belief, Mode.CHOICE, asked, rng)] += 1
    assert max(asked.values()) == 1


def test_other_words_with_the_same_meaning_are_right(session, enroll):
    enrollment = enroll("ja-en")
    items = session.scalars(select(Item).where(Item.course_id == enrollment.course_id)).all()
    by_meaning: dict[str, list[Item]] = {}
    for item in items:
        if item.kind != "cloze":
            by_meaning.setdefault(item.translations[0], []).append(item)
    first, second = next(group for group in by_meaning.values() if len(group) > 1)[:2]
    question = {"item": first.id, "direction": queue.PRODUCE, "mode": "typed", "options": []}
    test = Placement(enrollment_id=enrollment.id, answers=[], question=question)
    session.add(test)
    placement.answer(session, enrollment, test, utcnow(), typed=second.term)
    assert test.answers[0]["right"]
    # Nor is one of them a wrong option in a multiple choice.
    for seed in range(5):
        options = build_options(session, first, queue.PRODUCE, random.Random(seed))
        assert second.id not in {option.item_id for option in options}


def test_survives_changes_in_the_course(session, enroll):
    enrollment = enroll("fr-en")
    test = placement.begin(session, enrollment, utcnow())
    test.question = {**test.question, "item": 999_999}
    test.answers = [
        {"item": 999_999, "unit": "gone", "direction": "recognize", "mode": "choice"}
        | {"right": False, "given": ""}
    ]
    question = placement.resume(session, enrollment, test, utcnow())
    assert question is not None and question.item.id != 999_999
    test.question = {**test.question, "mode": "choice", "options": [question.item.id, 999_999]}
    assert placement.current_question(session, enrollment, test) is None
    assert placement.result(session, enrollment, test).missed == []


# --- Pages ---------------------------------------------------------------------------------


def _number(page):
    return int(re.search(r'name="number" value="(\d+)"', page)[1])


def test_enrolling_asks_where_to_start(client, session):
    response = client.post("/courses/fr-en/enroll", follow_redirects=False)
    assert response.headers["location"] == "/c/fr-en/start"
    page = client.get("/c/fr-en/start").text
    assert 'action="/c/fr-en/placement"' in page and 'action="/c/fr-en/start"' in page
    # The test is optional: the course works without it.
    assert "Take a placement test or choose" in client.get("/c/fr-en").text
    assert client.get("/c/fr-en/placement", follow_redirects=False).status_code == 303
    assert session.scalar(select(func.count()).select_from(Card)) == 0


def test_test_pages(client, session):
    client.post("/courses/fr-en/enroll")
    page = client.post("/c/fr-en/placement").text
    assert _number(page) == 1 and "I don&#39;t know" in page
    assert client.get("/c/fr-en/placement").text.count(re.search(r'id="prompt"[^>]*>', page)[0])

    choice = re.search(r'name="choice" value="(\d+)"', page)[1]
    page = client.post("/c/fr-en/placement/answer", data={"number": 1, "choice": choice}).text
    assert _number(page) == 2
    # Sent twice: it doesn't answer the second question.
    page = client.post("/c/fr-en/placement/answer", data={"number": 1, "choice": choice}).text
    assert _number(page) == 2
    assert "Continue the test (question 2)" in client.get("/c/fr-en/start").text

    for number in range(2, placement.MAX_QUESTIONS + 1):
        page = client.post("/c/fr-en/placement/answer", data={"number": number}).text
        if "Your result" in page:
            break
    assert "From the beginning" not in page and "Starting from the beginning will" in page
    assert re.search(r'value="a1-01-greetings" lang="en" selected', page)
    assert "See your result" in client.get("/c/fr-en/start").text
    # Nothing changes until the learner accepts the result.
    assert session.scalar(select(func.count()).select_from(Card)) == 0


def test_finish_early_and_accept(client, session):
    client.post("/courses/fr-en/enroll")
    client.post("/c/fr-en/placement")
    client.post("/c/fr-en/placement/answer", data={"number": 1})
    page = client.post("/c/fr-en/placement/finish").text
    assert "Your result" in page and "Answers to review (1)" in page
    missed = session.scalar(select(Placement)).answers[0]["item"]

    page = client.post("/c/fr-en/start", data={"unit": "all"}).text
    assert "the whole course is done" in page
    session.expire_all()
    assert session.scalar(select(Placement)) is None
    due = select(Card.item_id).order_by(Card.due, Card.stability).limit(1)
    assert session.scalar(due) == missed  # the words missed in the test come first


def test_finishing_without_answers_starts_from_the_beginning(client):
    client.post("/courses/fr-en/enroll")
    client.post("/c/fr-en/placement")
    page = client.post("/c/fr-en/placement/finish").text
    assert "Starting from the beginning will" in page


def test_choose_a_unit(client, session):
    client.post("/courses/de-en/enroll")
    page = client.post("/c/de-en/start", data={"unit": "a1-03-food"}).text
    assert "All set." in page and "Food and drink</strong>" in page
    enrollment = session.scalar(select(Enrollment))
    done = {
        card.item.unit.key
        for card in session.scalars(select(Card).where(Card.enrollment_id == enrollment.id))
    }
    assert done == {"a1-01-greetings", "a1-02-numbers"}
    assert session.scalar(select(func.count()).select_from(LessonProgress)) > 0
    # Studying goes on from the chosen unit, today.
    page = client.get("/c/de-en/study").text
    card = session.get(Card, int(re.search(r'name="card_id" value="(\d+)"', page)[1]))
    assert card.item.unit.key == "a1-03-food" and not card.placed

    page = client.post("/c/de-en/start", data={"unit": "a1-01-greetings"}).text
    assert "you start from the beginning" in page


def test_start_errors(client):
    for path in ("start", "placement"):
        assert client.get(f"/c/fr-en/{path}").status_code == 409  # not enrolled
    client.post("/courses/fr-en/enroll")
    assert client.post("/c/fr-en/start", data={"unit": "nope"}).status_code == 404
    # Without a test there is nothing to answer or finish.
    for path in ("answer", "finish"):
        response = client.post(f"/c/fr-en/placement/{path}", data={"number": 1})
        assert response.url.path == "/c/fr-en/start"


def test_reenrolling_goes_to_the_course(client):
    client.post("/courses/fr-en/enroll")
    client.post("/courses/fr-en/unenroll")
    response = client.post("/courses/fr-en/enroll", follow_redirects=False)
    assert response.headers["location"] == "/c/fr-en"


def test_restart(client, session):
    """Going back and restarting are only offered once there is something to lose."""
    client.post("/courses/fr-en/enroll")
    page = client.get("/c/fr-en/start").text
    assert "Go to the course" in page
    assert "Go back" not in page and "/c/fr-en/restart" not in page

    # Another course, to check that it isn't touched.
    client.post("/courses/de-en/enroll")
    for slug in ("fr-en", "de-en"):
        client.post(f"/c/{slug}/start", data={"unit": "a1-02-numbers"})
        page = client.get(f"/c/{slug}/study?mode=flip").text
        card = re.search(r'name="card_id" value="(\d+)"', page)[1]
        data = {"card_id": card, "mode": "flip", "s": 1, "rating": 3}
        assert client.post(f"/c/{slug}/study", data=data).status_code == 200
        client.post(f"/c/{slug}/placement")

    page = client.get("/c/fr-en/start").text
    assert "Go back" in page and "Go to the course" not in page
    assert 'action="/c/fr-en/restart"' in page and "undone" in page

    page = client.post("/c/fr-en/restart").text
    assert "you start from the beginning" in page
    session.expire_all()
    for model in (Card, ReviewLog, LessonProgress, Placement):
        left = set(session.scalars(select(model.enrollment_id)))
        kept = session.scalar(select(Enrollment.id).join(Course).where(Course.slug == "de-en"))
        assert left == {kept}, model
    # It's like a course that was never started.
    assert "Go back" not in client.get("/c/fr-en/start").text


def test_restart_needs_an_enrollment(client):
    assert client.post("/c/fr-en/restart").status_code == 409
