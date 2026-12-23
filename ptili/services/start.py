"""Start a course part of the way through: what comes before counts as done.

Lessons are marked as completed, and every word gets its cards, as if it had been learned some
time ago: known, but far from mastered. Their reviews are spread over the following days, so
the learner goes through all of them without a pile-up on the first one.
"""

import random
from collections.abc import Collection
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, exists, or_, select
from sqlalchemy.orm import Session

from ptili.models import Card, Enrollment, Item, Lesson, LessonProgress, Placement, Unit
from ptili.services.queue import PRODUCE, RECOGNIZE, start_of_today
from ptili.services.srs import State

REVIEWS_PER_DAY = 30
# Long courses get more reviews per day instead of taking longer than this.
MAX_DAYS = 45
# FSRS stability, in days: always under srs.MATURE_STABILITY_DAYS ("mastered").
MIN_STABILITY, MAX_STABILITY = 3.0, 14.0
MISSED_STABILITY = 1.0
DIFFICULTY, MISSED_DIFFICULTY = 5.0, 7.0


def is_started(session: Session, enrollment: Enrollment) -> bool:
    """Whether there is any progress in the course that restarting it would erase."""
    return bool(
        session.scalar(
            select(
                or_(
                    exists().where(Card.enrollment_id == enrollment.id),
                    exists().where(LessonProgress.enrollment_id == enrollment.id),
                )
            )
        )
    )


def restart(session: Session, enrollment: Enrollment) -> None:
    """Erase all the progress in the course, as if the learner had just enrolled.

    Deleting the cards also deletes their reviews. The learner's own cards are part of the
    course, not progress: they stay, as new words.
    """
    for model in (Card, LessonProgress, Placement):
        session.execute(
            delete(model)
            .where(model.enrollment_id == enrollment.id)
            .execution_options(synchronize_session="fetch")
        )


def _forget_previous(session: Session, enrollment: Enrollment, done_units: list[int]) -> None:
    """Undo an earlier start, except for the words reviewed since then."""
    in_done_units = Card.item_id.in_(select(Item.id).where(Item.unit_id.in_(done_units)))
    session.execute(
        delete(Card)
        .where(
            Card.enrollment_id == enrollment.id,
            or_(
                and_(Card.placed.is_(True), Card.reps == 1),
                and_(Card.reps == 0, in_done_units),  # shown, but never answered
            ),
        )
        .execution_options(synchronize_session="fetch")
    )
    session.execute(
        delete(LessonProgress)
        .where(LessonProgress.enrollment_id == enrollment.id, LessonProgress.placed.is_(True))
        .execution_options(synchronize_session="fetch")
    )


def start_at(
    session: Session,
    enrollment: Enrollment,
    level: int,
    now: datetime,
    missed: Collection[int] = (),
    rng: random.Random | None = None,
) -> int:
    """Start after the first ``level`` units of the course; returns how many words that adds.

    Words the learner already studied keep their progress. ``missed`` are the ids of the items
    they got wrong in the placement test: those are reviewed first.
    """
    rng = rng or random.Random()
    units = session.scalars(
        select(Unit.id)
        .where(Unit.course_id == enrollment.course_id)
        .order_by(Unit.position)
        .limit(level)
    ).all()
    _forget_previous(session, enrollment, list(units))

    completed = set(
        session.scalars(
            select(LessonProgress.lesson_id).where(LessonProgress.enrollment_id == enrollment.id)
        )
    )
    for lesson_id in session.scalars(select(Lesson.id).where(Lesson.unit_id.in_(units))):
        if lesson_id not in completed:
            session.add(
                LessonProgress(
                    enrollment_id=enrollment.id, lesson_id=lesson_id, completed_at=now, placed=True
                )
            )

    items = list(session.scalars(select(Item).where(Item.unit_id.in_(units))))
    rng.shuffle(items)
    items.sort(key=lambda item: item.id not in missed)  # stable: missed ones first
    existing = {
        (item_id, direction)
        for item_id, direction in session.execute(
            select(Card.item_id, Card.direction).where(Card.enrollment_id == enrollment.id)
        )
    }
    # Alternate the directions, with both sides of a word far apart.
    half = len(items) // 2
    pairs = [
        (item, direction)
        for front, back in zip(items, items[half:] + items[:half], strict=True)
        for item, direction in ((front, RECOGNIZE), (back, PRODUCE))
        if (item.id, direction) not in existing
        and not (item.kind == "cloze" and direction == PRODUCE)
    ]
    per_day = max(REVIEWS_PER_DAY, -(-len(pairs) // MAX_DAYS))
    today = start_of_today(now)
    for index, (item, direction) in enumerate(pairs):
        days = 1 + index // per_day
        wrong = item.id in missed
        session.add(
            Card(
                enrollment_id=enrollment.id,
                item_id=item.id,
                direction=direction,
                state=int(State.REVIEW),
                step=None,
                stability=(
                    MISSED_STABILITY if wrong else min(max(days, MIN_STABILITY), MAX_STABILITY)
                ),
                difficulty=MISSED_DIFFICULTY if wrong else DIFFICULTY,
                due=today + timedelta(days=days),
                last_review=now,
                reps=1,
                introduced_at=now,
                placed=True,
            )
        )
    session.flush()
    return len({item.id for item, _ in pairs})
