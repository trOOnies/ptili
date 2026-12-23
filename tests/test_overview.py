from datetime import timedelta

import pytest
from sqlalchemy import select

from ptili.config import ROOT_DIR
from ptili.models import Card, Item, LessonProgress, ReviewLog, utcnow
from ptili.services.loader import parse_all
from ptili.services.overview import HEATMAP_WEEKS, axis_max, longest_streak, overview
from ptili.services.progress import course_progress
from ptili.services.srs import State


def _overview(session, enrollments, now):
    return overview(session, [course_progress(session, e, now) for e in enrollments], now)


def _card(session, enrollment, index, when, *, state=State.LEARNING, stability=1.0, reps=1):
    item = session.scalars(
        select(Item).where(Item.course_id == enrollment.course_id).order_by(Item.id)
    ).all()[index]
    card = Card(
        enrollment_id=enrollment.id,
        item_id=item.id,
        direction="recognize",
        state=int(state),
        stability=stability,
        reps=reps,
        due=when,
        introduced_at=when,
    )
    session.add(card)
    session.flush()
    return card


def _answer(session, card, when, correct=True, duration_ms=None):
    session.add(
        ReviewLog(
            card_id=card.id,
            enrollment_id=card.enrollment_id,
            mode="flip",
            rating=3 if correct else 1,
            correct=correct,
            reviewed_at=when,
            duration_ms=duration_ms,
        )
    )
    session.flush()


def test_overview_adds_up_every_course(session, enroll):
    now = utcnow()
    italian, french = enroll("it-en"), enroll("fr-en")
    old = now - timedelta(days=40)
    a = _card(session, italian, 0, old, state=State.REVIEW, stability=30.0)
    b = _card(session, french, 0, old, state=State.REVIEW, stability=5.0)
    c = _card(session, french, 1, now)
    _card(session, french, 2, now, reps=0)  # shown but never answered: not started
    _answer(session, a, old, correct=False, duration_ms=5_000)
    _answer(session, b, now - timedelta(days=1), duration_ms=10_000)
    _answer(session, b, now, correct=False, duration_ms=3_000_000)  # counted as one minute
    _answer(session, c, now)
    lesson = italian.course.units[0].lessons[0]
    session.add(LessonProgress(enrollment_id=italian.id, lesson_id=lesson.id))
    session.flush()

    data = _overview(session, [italian, french], now)
    assert (data.started, data.known, data.mature, data.lessons_done) == (3, 2, 1, 1)
    assert data.items == sum(len(u.items) for e in (italian, french) for u in e.course.units)
    assert (data.answers, data.answers_today) == (4, 2)
    assert data.accuracy == 67  # the wrong answer 40 days ago is out of the 30-day window
    assert data.study_seconds == 75
    assert (data.days_studied, data.longest_streak) == (3, 2)
    assert data.stages == [("learning", 1, 33), ("familiar", 1, 33), ("mastered", 1, 33)]

    assert len(data.heatmap) == HEATMAP_WEEKS
    today = data.heatmap[-1].days[-1]
    assert today.day == now.astimezone().date() and (today.answers, today.level) == (2, 1)
    assert all(week.days[0].day.weekday() == 0 for week in data.heatmap)
    assert sum(d.answers for week in data.heatmap for d in week.days) == 4
    assert sum(w.answers for w in data.accuracy_weeks) == 4
    assert [w.percent for w in data.accuracy_weeks if not w.answers] == [None] * sum(
        not w.answers for w in data.accuracy_weeks
    )
    assert data.words[0].total == 2 and data.words[-1].total == 3
    assert len(data.words) == 41

    only_italian = _overview(session, [italian], now)
    assert (only_italian.started, only_italian.answers) == (1, 1)


def test_accuracy_counts_every_right_answer(session, enroll):
    now = utcnow()
    enrollment = enroll("it-en")
    card = _card(session, enrollment, 0, now)
    for n in range(10):
        _answer(session, card, now, correct=n < 8)
    data = _overview(session, [enrollment], now)
    assert data.accuracy == data.accuracy_weeks[-1].percent == 80
    assert course_progress(session, enrollment, now).accuracy_7d == 80


def test_overview_without_answers(session, enroll):
    data = _overview(session, [enroll("it-en")], utcnow())
    assert (data.answers, data.accuracy, data.longest_streak, data.words) == (0, None, 0, [])
    assert data.percent == 0


def test_words_from_over_a_year_ago_are_in_the_total(session, enroll):
    now = utcnow()
    enrollment = enroll("it-en")
    _card(session, enrollment, 0, now - timedelta(days=500))
    _card(session, enrollment, 1, now)
    words = _overview(session, [enrollment], now).words
    assert len(words) == 365
    assert (words[0].total, words[-1].total) == (1, 2)


@pytest.mark.parametrize(
    ("value", "expected"), [(0, 2), (2, 2), (3, 4), (11, 20), (70, 80), (81, 100), (1200, 2000)]
)
def test_axis_max(value, expected):
    assert axis_max(value) == expected


def test_longest_streak():
    today = utcnow().date()
    assert longest_streak(set()) == 0
    assert longest_streak({today - timedelta(days=n) for n in (0, 1, 5, 6, 7, 20)}) == 3


def test_every_title_starts_with_its_own_emoji():
    _, courses = parse_all(ROOT_DIR / "content")
    for course in courses:
        titles = [u.title for u in course.units.values()] + [x.meta.title for x in course.lessons]
        emojis = [title.split(" ")[0] for title in titles]
        for title, emoji in zip(titles, emojis, strict=True):
            assert not any(ch.isalnum() for ch in emoji) and ord(emoji[0]) > 0x2000, title
        assert len(set(emojis)) == len(emojis), course.slug
