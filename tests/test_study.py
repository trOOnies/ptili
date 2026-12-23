import random
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import StatementError

from ptili.models import Card, ReviewLog, utcnow
from ptili.services import progress, queue, srs
from ptili.services.grading import Verdict
from ptili.services.srs import Rating, State
from ptili.services.study import Mode, build_question, submit_answer


def test_new_items_follow_course_order_and_daily_limit(session, enroll):
    enrollment = enroll("it-en", new_per_day=3)
    now = utcnow()
    first = queue.next_card(session, enrollment, now)
    assert first.item.key == "ciao"
    assert first.direction == queue.RECOGNIZE
    # The card is due now, so asking again returns the same card.
    assert queue.next_card(session, enrollment, now).id == first.id

    # Push the first card into the future: the next new item comes up.
    first.due = now + timedelta(days=1)
    second = queue.next_card(session, enrollment, now)
    assert second.item.key == "buongiorno"
    second.due = now + timedelta(days=1)
    third = queue.next_card(session, enrollment, now)
    third.due = now + timedelta(days=1)
    # Daily limit of 3 reached, nothing in the learn-ahead window.
    assert queue.next_card(session, enrollment, now) is None


def test_due_cards_come_before_new_ones(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    card = queue.next_card(session, enrollment, now)
    card.due = now + timedelta(days=1)
    other = queue.next_card(session, enrollment, now)
    other.due = now + timedelta(days=2)
    session.flush()
    # A day later the first card is due again and wins over a third new item.
    assert queue.next_card(session, enrollment, now + timedelta(days=1, minutes=1)).id == card.id


def test_unit_scope(session, enroll):
    enrollment = enroll("it-en")
    from ptili.models import Unit

    unit = session.scalar(
        select(Unit).where(Unit.key == "a1-03-food", Unit.course_id == enrollment.course_id)
    )
    card = queue.next_card(session, enrollment, utcnow(), queue.Scope(unit_id=unit.id))
    assert card.item.unit_id == unit.id
    assert card.item.key == "il-pane"


def test_flip_answer_reschedules_and_logs(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    card = queue.next_card(session, enrollment, now)
    feedback = submit_answer(session, enrollment, card, Mode.FLIP, now=now, rating=Rating.GOOD)
    assert feedback.verdict == Verdict.CORRECT
    assert card.reps == 1
    assert card.due > now
    log = session.get(ReviewLog, feedback.log_id)
    assert log.enrollment_id == enrollment.id and log.mode == "flip" and log.correct


def test_typed_answer_grading(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    card = queue.next_card(session, enrollment, now)  # ciao -> hi / bye
    feedback = submit_answer(session, enrollment, card, Mode.TYPED, now=now, typed="Bye!")
    assert feedback.verdict == Verdict.CORRECT
    card2 = queue.next_card(session, enrollment, now + timedelta(minutes=30))
    feedback2 = submit_answer(session, enrollment, card2, Mode.TYPED, now=now, typed="nope")
    assert feedback2.verdict == Verdict.WRONG
    assert feedback2.rating == Rating.AGAIN


def test_choice_question_has_four_distinct_options(session, enroll):
    enrollment = enroll("it-en")
    card = queue.next_card(session, enrollment, utcnow())
    q = build_question(session, enrollment.course, card, Mode.CHOICE, random.Random(1))
    texts = [o.text for o in q.options]
    assert len(texts) == 4 and len(set(texts)) == 4
    assert card.item_id in {o.item_id for o in q.options}

    wrong = next(o for o in q.options if o.item_id != card.item_id)
    feedback = submit_answer(
        session, enrollment, card, Mode.CHOICE, now=utcnow(), choice=wrong.item_id
    )
    assert feedback.verdict == Verdict.WRONG


def test_produce_card_unlocks_after_review_state(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    card = queue.next_card(session, enrollment, now)
    t = now
    while card.state != State.REVIEW:
        submit_answer(session, enrollment, card, Mode.FLIP, now=t, rating=Rating.GOOD)
        t = card.due
    produce = session.scalar(
        select(Card).where(Card.item_id == card.item_id, Card.direction == queue.PRODUCE)
    )
    assert produce is not None
    q = build_question(session, enrollment.course, produce, Mode.TYPED)
    assert q.prompt == "hi" and q.answer_lang == "it" and q.accepted[0] == "ciao"


def test_cloze_question(session, enroll):
    enrollment = enroll("it-en")
    from ptili.models import Item

    item = session.scalar(select(Item).where(Item.key == "cloze-io-sono"))
    card = queue.introduce(session, enrollment, item, utcnow())
    q = build_question(session, enrollment.course, card, Mode.TYPED)
    assert q.prompt == "Io ___ inglese." and q.accepted == ["sono"] and q.hint == "I am English."


def test_weak_focus_only_returns_lapsed_cards(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    assert queue.next_card(session, enrollment, now, queue.Scope(focus="weak")) is None
    card = queue.next_card(session, enrollment, now)
    card.lapses = 2
    card.last_review = now - timedelta(days=1)
    session.flush()
    scope = queue.Scope(focus="weak", since=now)
    assert queue.next_card(session, enrollment, now, scope).id == card.id
    card.last_review = now + timedelta(seconds=1)  # reviewed during this session
    assert queue.next_card(session, enrollment, now, scope) is None


def test_progress_is_separate_per_course(session, enroll):
    italian = enroll("it-en")
    spanish = enroll("es-es-en")
    now = utcnow()
    card = queue.next_card(session, italian, now)
    submit_answer(session, italian, card, Mode.FLIP, now=now, rating=Rating.EASY)

    it_stats = progress.course_progress(session, italian, now)
    es_stats = progress.course_progress(session, spanish, now)
    assert it_stats.seen == 1 and it_stats.reviews_today == 1 and it_stats.streak == 1
    assert es_stats.seen == 0 and es_stats.reviews_today == 0 and es_stats.streak == 0
    assert es_stats.new_today == 10
    assert (
        session.scalar(
            select(func.count()).select_from(Card).where(Card.enrollment_id == spanish.id)
        )
        == 0
    )


def test_srs_lapses_and_maturity(session, enroll):
    enrollment = enroll("it-en")
    card = queue.next_card(session, enrollment, utcnow())
    now = utcnow()
    srs.review(card, Rating.EASY, now)
    assert card.state == State.REVIEW and card.lapses == 0
    assert not srs.is_mature(card)
    card.stability = srs.MATURE_STABILITY_DAYS
    assert srs.is_mature(card)
    srs.review(card, Rating.AGAIN, card.due)
    assert card.lapses == 1 and card.state == State.RELEARNING
    assert not srs.is_mature(card)


def test_naive_datetimes_are_refused(session, enroll):
    enrollment = enroll("it-en")
    enrollment.enrolled_at = datetime(2026, 1, 1)
    with pytest.raises(StatementError, match="naive datetime"):
        session.commit()


def _know(session, enrollment, now, side=queue.Side.MIXED):
    """Study a new word until it's known; returns its card."""
    scope = queue.Scope(side=side)
    card = queue.next_card(session, enrollment, now, scope)
    submit_answer(session, enrollment, card, Mode.FLIP, now=now, rating=Rating.EASY, side=side)
    assert card.state == State.REVIEW
    return card


def _directions(session):
    return sorted(tuple(row) for row in session.execute(select(Card.item_id, Card.direction)))


def test_one_way_sessions(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    # Teaching language first: new words start that way, and only that way.
    card = _know(session, enrollment, now, queue.Side.MEANING)
    q = build_question(session, enrollment.course, card, Mode.FLIP)
    assert (q.prompt, q.prompt_lang, q.answer) == ("hi", "en", "ciao")
    assert _directions(session) == [(card.item_id, "produce")]
    stats = progress.course_progress(session, enrollment, now)
    assert (stats.seen, stats.known) == (1, 1)
    assert queue.introduced_today(session, enrollment, now) == 1

    # The other way round, that word isn't new: it doesn't use up the daily limit.
    enrollment.new_per_day = 1
    other = queue.next_card(session, enrollment, now, queue.Scope(side=queue.Side.TERM))
    assert (other.item_id, other.direction) == (card.item_id, "recognize")
    submit_answer(
        session, enrollment, other, Mode.FLIP, now=now, rating=Rating.EASY, side=queue.Side.TERM
    )
    assert queue.next_card(session, enrollment, now, queue.Scope(side=queue.Side.TERM)) is None
    assert progress.course_progress(session, enrollment, now).seen == 1


def test_one_way_sessions_only_ask_that_way(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    card = _know(session, enrollment, now)  # mixed: adds the other direction
    assert len(_directions(session)) == 2
    later = card.due + timedelta(days=1)
    for side, direction in ((queue.Side.TERM, "recognize"), (queue.Side.MEANING, "produce")):
        assert queue.next_card(session, enrollment, later, queue.Scope(side=side)).direction == (
            direction
        )


def test_mixed_sessions_add_the_other_side_of_any_card(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    card = _know(session, enrollment, now, queue.Side.MEANING)
    submit_answer(session, enrollment, card, Mode.FLIP, now=card.due, rating=Rating.GOOD)
    assert [d for _, d in _directions(session)] == ["produce", "recognize"]


def test_gaps_are_answered_in_the_language_being_learned(session, enroll):
    enrollment = enroll("it-en", new_per_day=100)
    now = utcnow()
    unit_id = enrollment.course.units[0].id
    kinds = {}
    for side in (queue.Side.TERM, queue.Side.MEANING):
        scope = queue.Scope(unit_id=unit_id, side=side)
        seen = set()
        while card := queue.next_card(session, enrollment, now, scope):
            seen.add((card.item.kind, card.direction))
            card.due, card.state = now + timedelta(days=9), int(State.REVIEW)
            session.flush()
        kinds[side] = seen
    assert kinds[queue.Side.TERM] == {("word", "recognize")}
    assert kinds[queue.Side.MEANING] == {("word", "produce"), ("cloze", "recognize")}


def test_options_leave_out_other_right_answers(session, enroll):
    enrollment = enroll("es-es-en")
    from ptili.models import Item

    item = session.scalar(
        select(Item).where(Item.course_id == enrollment.course_id, Item.key == "el-piso")
    )
    card = queue.introduce(session, enrollment, item, utcnow())
    for seed in range(20):
        q = build_question(session, enrollment.course, card, Mode.CHOICE, random.Random(seed))
        texts = [o.text for o in q.options]
        assert len(texts) == 4 and not set(texts) & set(item.translations[1:])


def test_mixed_sessions_alternate(session, enroll):
    enrollment = enroll("it-en", new_per_day=6)
    now = utcnow()
    # Words known one way only, all due again: the backlog doesn't make it a one-way session.
    known = [_know(session, enrollment, now, queue.Side.TERM) for _ in range(6)]
    now = max(card.due for card in known) + timedelta(days=1)
    asked = []
    # Six cards: later, the words left may all be waiting for OTHER_SIDE_DELAY.
    for second in range(6):
        t = now + timedelta(seconds=second)
        card = queue.next_card(session, enrollment, t)
        assert queue.next_card(session, enrollment, t).id == card.id  # reloading is safe
        asked.append((card.item_id, card.direction))
        submit_answer(session, enrollment, card, Mode.FLIP, now=t, rating=Rating.GOOD)
    assert [d for _, d in asked] == ["produce", "recognize"] * 3


def test_a_known_word_does_not_come_straight_back(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    card = _know(session, enrollment, now)
    assert queue.next_card(session, enrollment, now).item_id != card.item_id


def test_gaps_do_not_crowd_out_the_words(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    words = [i for i in enrollment.course.units[0].items if i.kind == "word"][:4]
    gaps = [i for i in enrollment.course.units[0].items if i.kind == "cloze"][:4]
    for item in words + gaps:  # all known, and only the gaps are due
        card = queue.introduce(session, enrollment, item, now)
        submit_answer(
            session, enrollment, card, Mode.FLIP, now=now, rating=Rating.EASY, side=queue.Side.TERM
        )
        card.due = now + timedelta(days=0 if item in gaps else 90)
    scope = queue.Scope(side=queue.Side.MEANING)
    asked = []
    for second in range(1, 9):
        t = now + timedelta(seconds=second)
        card = queue.next_card(session, enrollment, t, scope)
        asked.append(card.item.kind)
        submit_answer(
            session, enrollment, card, Mode.FLIP, now=t, rating=Rating.EASY, side=scope.side
        )
    assert asked == ["word", "cloze"] * 4
