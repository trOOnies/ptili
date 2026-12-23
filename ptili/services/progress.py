"""Progress statistics for one enrollment (course) at a time; see overview.py for all of them."""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ptili.models import Card, Enrollment, Item, Lesson, LessonProgress, ReviewLog, Unit
from ptili.services import queue
from ptili.services.srs import MATURE_STABILITY_DAYS, State


@dataclass
class UnitProgress:
    unit: Unit
    items: int
    known: int
    lessons: int
    lessons_done: int

    @property
    def percent(self) -> int:
        total = self.items + self.lessons
        return round(100 * (self.known + self.lessons_done) / total) if total else 0


@dataclass
class CourseProgress:
    enrollment: Enrollment
    items: int
    seen: int
    known: int  # recognized reliably (recognize card in Review state)
    mature: int
    lessons: int
    lessons_done: int
    due_now: int
    new_today: int
    streak: int
    reviews_today: int
    accuracy_7d: int | None
    units: list[UnitProgress] = field(default_factory=list)

    @property
    def percent(self) -> int:
        total = self.items + self.lessons
        return round(100 * (self.known + self.lessons_done) / total) if total else 0

    @property
    def to_study(self) -> int:
        return self.due_now + self.new_today


def _local_review_days(session: Session, enrollment_ids: list[int]) -> set[date]:
    # Review times are stored as UTC; SQLite's 'localtime' turns them into local dates.
    rows = session.scalars(
        select(func.date(ReviewLog.reviewed_at, "localtime"))
        .where(ReviewLog.enrollment_id.in_(enrollment_ids))
        .distinct()
    )
    return {date.fromisoformat(d) for d in rows}


def streak(session: Session, enrollment_ids: list[int], now: datetime) -> int:
    """Consecutive days with at least one review, ending today (or yesterday)."""
    if not enrollment_ids:
        return 0
    days = _local_review_days(session, enrollment_ids)
    day = now.astimezone().date()
    if day not in days:
        day -= timedelta(days=1)
    count = 0
    while day in days:
        count += 1
        day -= timedelta(days=1)
    return count


def course_progress(
    session: Session, enrollment: Enrollment, now: datetime, with_units: bool = False
) -> CourseProgress:
    eid, cid = enrollment.id, enrollment.course_id

    items = session.scalar(select(func.count()).where(Item.course_id == cid)) or 0
    lessons = session.scalar(select(func.count()).where(Lesson.course_id == cid)) or 0
    recognize = (Card.enrollment_id == eid) & (Card.direction == queue.RECOGNIZE)
    seen = session.scalar(select(func.count()).select_from(Card).where(recognize)) or 0
    known = (
        session.scalar(
            select(func.count()).select_from(Card).where(recognize, Card.state == int(State.REVIEW))
        )
        or 0
    )
    mature = (
        session.scalar(
            select(func.count())
            .select_from(Card)
            .where(
                recognize,
                Card.state == int(State.REVIEW),
                Card.stability >= MATURE_STABILITY_DAYS,
            )
        )
        or 0
    )
    lessons_done = (
        session.scalar(
            select(func.count())
            .select_from(LessonProgress)
            .where(LessonProgress.enrollment_id == eid)
        )
        or 0
    )
    due_now = (
        session.scalar(
            select(func.count()).select_from(Card).where(Card.enrollment_id == eid, Card.due <= now)
        )
        or 0
    )
    new_today = min(queue.new_left_today(session, enrollment, now), items - seen)

    today = queue.start_of_today(now)
    reviews_today = (
        session.scalar(
            select(func.count())
            .select_from(ReviewLog)
            .where(ReviewLog.enrollment_id == eid, ReviewLog.reviewed_at >= today)
        )
        or 0
    )
    week = session.execute(
        select(func.count(), func.count().filter(ReviewLog.correct)).where(
            ReviewLog.enrollment_id == eid, ReviewLog.reviewed_at >= now - timedelta(days=7)
        )
    ).one()
    accuracy = round(100 * week[1] / week[0]) if week[0] else None

    progress = CourseProgress(
        enrollment=enrollment,
        items=items,
        seen=seen,
        known=known,
        mature=mature,
        lessons=lessons,
        lessons_done=lessons_done,
        due_now=due_now,
        new_today=new_today,
        streak=streak(session, [eid], now),
        reviews_today=reviews_today,
        accuracy_7d=accuracy,
    )
    if with_units:
        progress.units = unit_progress(session, enrollment)
    return progress


def unit_progress(session: Session, enrollment: Enrollment) -> list[UnitProgress]:
    eid, cid = enrollment.id, enrollment.course_id
    units = session.scalars(select(Unit).where(Unit.course_id == cid).order_by(Unit.position)).all()

    def per_unit(query) -> dict[int, int]:  # noqa: ANN001
        return {key: count for key, count in session.execute(query).all()}

    items = per_unit(
        select(Item.unit_id, func.count()).where(Item.course_id == cid).group_by(Item.unit_id)
    )
    known = per_unit(
        select(Item.unit_id, func.count())
        .join(Card, Card.item_id == Item.id)
        .where(
            Card.enrollment_id == eid,
            Card.direction == queue.RECOGNIZE,
            Card.state == int(State.REVIEW),
        )
        .group_by(Item.unit_id)
    )
    lessons = per_unit(
        select(Lesson.unit_id, func.count()).where(Lesson.course_id == cid).group_by(Lesson.unit_id)
    )
    lessons_done = per_unit(
        select(Lesson.unit_id, func.count())
        .join(LessonProgress, LessonProgress.lesson_id == Lesson.id)
        .where(LessonProgress.enrollment_id == eid)
        .group_by(Lesson.unit_id)
    )
    return [
        UnitProgress(
            unit=u,
            items=items.get(u.id, 0),
            known=known.get(u.id, 0),
            lessons=lessons.get(u.id, 0),
            lessons_done=lessons_done.get(u.id, 0),
        )
        for u in units
    ]


def completed_lesson_ids(session: Session, enrollment: Enrollment) -> set[int]:
    return set(
        session.scalars(
            select(LessonProgress.lesson_id).where(LessonProgress.enrollment_id == enrollment.id)
        )
    )
