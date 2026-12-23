"""Browse a course's words as flashcards, without affecting the spaced repetition."""

import random
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from ptili.models import Card, Enrollment, Item, ReviewLog, Unit, Word
from ptili.services.queue import Scope, Side
from ptili.services.srs import MATURE_STABILITY_DAYS, State

PAGE_SIZE = 48
STAGES = ("new", "learning", "familiar", "mastered")


class Show(StrEnum):
    ALL = "all"
    STARTED = "started"
    WEAK = "weak"
    NEW = "new"


@dataclass(frozen=True)
class Flashcard:
    item: Item
    stage: str  # "new", or a stage of the dashboard's chart: learning, familiar, mastered
    front: Side  # term or meaning


@dataclass(frozen=True)
class Deck:
    cards: list[Flashcard]
    total: int
    page: int
    pages: int


def _query(enrollment: Enrollment, scope: Scope, show: Show) -> Select:
    """Items with their stage: how well the learner knows them, in their best direction."""
    review = Card.state == int(State.REVIEW)
    known = (
        select(
            Card.item_id,
            func.max(Card.reps).label("reps"),
            func.max(Card.lapses).label("lapses"),
            func.max(
                case(
                    # A card is created when a new word is shown: it counts once answered.
                    (Card.reps == 0, 0),
                    (review & (Card.stability >= MATURE_STABILITY_DAYS), 3),
                    (review, 2),
                    else_=1,
                )
            ).label("stage"),
        )
        .where(Card.enrollment_id == enrollment.id)
        .group_by(Card.item_id)
        .subquery()
    )
    query = (
        select(Item, func.coalesce(known.c.stage, 0))
        .join(Word, Item.word_id == Word.id)
        .outerjoin(Unit, Item.unit_id == Unit.id)
        .outerjoin(known, known.c.item_id == Item.id)
        .where(Item.course_id == enrollment.course_id)
        .order_by(Item.unit_id.is_not(None), Unit.position, Item.position)
    )
    if scope.custom:
        query = query.where(Word.source == Word.CUSTOM)
    if scope.unit_id is not None:
        query = query.where(Item.unit_id == scope.unit_id)
    if show == Show.STARTED:
        query = query.where(known.c.reps > 0)
    elif show == Show.NEW:
        query = query.where(func.coalesce(known.c.reps, 0) == 0)
    elif show == Show.WEAK:
        query = query.where(known.c.lapses > 0)
    return query


def build_deck(
    session: Session,
    enrollment: Enrollment,
    scope: Scope,
    show: Show = Show.ALL,
    page: int = 1,
) -> Deck:
    query = _query(enrollment, scope, show)
    total = session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(max(1, page), pages)
    rows = session.execute(query.limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE))
    cards = [
        Flashcard(
            item,
            STAGES[stage],
            random.choice((Side.TERM, Side.MEANING)) if scope.side == Side.MIXED else scope.side,
        )
        for item, stage in rows
    ]
    return Deck(cards, total, page, pages)


def count_custom(session: Session, enrollment: Enrollment) -> int:
    """How many of the learner's own cards are in the course."""
    query = (
        select(func.count())
        .select_from(Item)
        .join(Word, Item.word_id == Word.id)
        .where(Item.course_id == enrollment.course_id, Word.source == Word.CUSTOM)
    )
    return session.scalar(query) or 0


def latest_enrollment(session: Session, enrollments: list[Enrollment]) -> Enrollment:
    """The course studied last, or the first one."""
    last = session.scalar(
        select(ReviewLog.enrollment_id)
        .where(ReviewLog.enrollment_id.in_([e.id for e in enrollments]))
        .order_by(ReviewLog.reviewed_at.desc())
        .limit(1)
    )
    return next((e for e in enrollments if e.id == last), enrollments[0])


def current_unit(session: Session, enrollment: Enrollment) -> Unit:
    """The unit of the newest word started, or the first unit."""
    unit = session.scalar(
        select(Unit)
        .join(Item, Item.unit_id == Unit.id)
        .join(Card, Card.item_id == Item.id)
        .where(Card.enrollment_id == enrollment.id, Card.reps > 0)
        .order_by(Card.introduced_at.desc(), Unit.position.desc())
        .limit(1)
    )
    return unit or enrollment.course.units[0]
