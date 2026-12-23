import random
from collections import Counter
from datetime import timedelta

from sqlalchemy import func, select

from ptili.models import Card, Item, Lesson, LessonProgress, Unit, utcnow
from ptili.services import progress, queue, srs
from ptili.services.deck import Show, build_deck
from ptili.services.srs import Rating, State
from ptili.services.start import MAX_DAYS, REVIEWS_PER_DAY, start_at


def _cards(session, enrollment):
    query = select(Card).where(Card.enrollment_id == enrollment.id)
    return session.scalars(query.execution_options(populate_existing=True)).all()


def _items(session, enrollment, level):
    return session.scalars(
        select(Item)
        .join(Unit)
        .where(Unit.course_id == enrollment.course_id, Unit.position < level)
        .order_by(Unit.position, Item.position)
    ).all()


def test_units_before_the_start_are_done(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    added = start_at(session, enrollment, 5, now)
    items = _items(session, enrollment, 5)
    assert added == len(items)
    units = progress.unit_progress(session, enrollment)
    assert all(u.percent == 100 for u in units[:5])
    assert all(u.percent == 0 for u in units[5:])

    # Both sides of every word, and only one of the gaps.
    sides = Counter(card.item_id for card in _cards(session, enrollment))
    assert all(sides[item.id] == (1 if item.kind == "cloze" else 2) for item in items)


def test_words_are_familiar_not_mastered(session, enroll):
    enrollment = enroll("it-en")
    start_at(session, enrollment, 24, utcnow())
    cards = _cards(session, enrollment)
    assert all(c.state == State.REVIEW and not srs.is_mature(c) for c in cards)
    deck = build_deck(session, enrollment, queue.Scope(), Show.STARTED)
    assert {card.stage for card in deck.cards} == {"familiar"}
    stats = progress.course_progress(session, enrollment, utcnow())
    assert stats.mature == 0 and stats.known == stats.seen > 0


def test_reviews_are_spread_over_the_following_days(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    for level in (2, 10, 52):
        start_at(session, enrollment, level, now)
        cards = _cards(session, enrollment)
        assert min(c.due for c in cards) > now
        days = Counter(c.due.astimezone().date() for c in cards)
        assert len(days) <= MAX_DAYS + 1
        assert max(days.values()) <= max(REVIEWS_PER_DAY, -(-len(cards) // MAX_DAYS))
        tomorrow = [c for c in cards if c.due <= now + timedelta(days=1)]
        assert tomorrow and {c.direction for c in tomorrow} == {"recognize", "produce"}


def test_new_words_continue_from_the_start(session, enroll):
    enrollment = enroll("it-en", new_per_day=10)
    now = utcnow()
    start_at(session, enrollment, 5, now)
    # Placed words don't use up today's new words.
    assert queue.new_left_today(session, enrollment, now) == 10
    card = queue.next_card(session, enrollment, now)
    assert card.item.unit.position == 5 and card.reps == 0


def test_missed_words_come_first(session, enroll):
    enrollment = enroll("it-en")
    missed = {item.id for item in _items(session, enrollment, 5)[10:14]}
    start_at(session, enrollment, 5, utcnow(), missed, random.Random(1))
    cards = _cards(session, enrollment)
    first = min(c.due for c in cards)
    recognize = [c for c in cards if c.item_id in missed and c.direction == "recognize"]
    assert len(recognize) == 4 and all(c.due == first for c in recognize)
    known = [c.stability for c in cards if c.item_id not in missed]
    assert max(c.stability for c in recognize) < min(known)


def test_changing_the_start_keeps_what_was_studied(session, enroll):
    enrollment = enroll("it-en")
    now = utcnow()
    studied = queue.next_card(session, enrollment, now)  # in the first unit
    srs.review(studied, Rating.GOOD, now)
    shown = queue.next_new_item(session, enrollment, queue.Scope())
    queue.introduce(session, enrollment, shown, now)  # shown, but never answered
    lesson = session.scalar(
        select(Lesson).join(Unit).where(Lesson.course_id == enrollment.course_id, Unit.position > 3)
    )
    session.add(LessonProgress(enrollment_id=enrollment.id, lesson_id=lesson.id))
    session.commit()

    start_at(session, enrollment, 10, now)
    cards = _cards(session, enrollment)
    kept = next(c for c in cards if c.id == studied.id)
    assert kept.state == State.LEARNING and not kept.placed
    assert all(c.reps for c in cards)  # the word that was only shown is now known
    reviewed = next(c for c in cards if c.placed and c.item.unit.position == 8)
    srs.review(reviewed, Rating.GOOD, now + timedelta(days=9))
    session.commit()
    ids = {studied.id, reviewed.id}

    # Moving back: untouched words become new again; reviewed ones and lessons stay.
    start_at(session, enrollment, 1, now)
    cards = _cards(session, enrollment)
    assert ids <= {c.id for c in cards}
    assert {c.id for c in cards if c.item.unit.position >= 1} == {reviewed.id}
    done = select(LessonProgress.lesson_id).where(LessonProgress.placed.is_(False))
    assert session.scalars(done).all() == [lesson.id]

    # From the beginning: only what was studied is left.
    start_at(session, enrollment, 0, now)
    assert {c.id for c in _cards(session, enrollment)} == ids
    assert session.scalar(select(func.count()).select_from(LessonProgress)) == 1
