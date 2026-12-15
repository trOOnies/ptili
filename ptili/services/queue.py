"""Pick the next card to study for an enrollment.

Order: cards that are due now, then new items (up to the enrollment's daily limit), then
learning cards that will be due in the next few minutes ("learn ahead"), so a session doesn't
stall waiting for a one-minute learning step.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from ptili.models import Card, Enrollment, Item, Unit
from ptili.services.srs import State

LEARN_AHEAD = timedelta(minutes=20)

RECOGNIZE = "recognize"
PRODUCE = "produce"


@dataclass(frozen=True)
class Scope:
    """Optional restrictions on what a session studies."""

    unit_id: int | None = None
    # "weak": only cards that were forgotten at least once, most-forgotten first.
    focus: str | None = None
    # Session start; in "weak" focus, cards reviewed after it are skipped.
    since: datetime | None = None


def start_of_today(now: datetime) -> datetime:
    """Midnight of the learner's local day, as a UTC datetime."""
    local = now.astimezone()
    return datetime.combine(local.date(), time.min, tzinfo=local.tzinfo).astimezone(UTC)


def _cards(enrollment: Enrollment, scope: Scope) -> Select[tuple[Card]]:
    query = select(Card).where(Card.enrollment_id == enrollment.id)
    if scope.unit_id is not None:
        query = query.join(Item, Card.item_id == Item.id).where(Item.unit_id == scope.unit_id)
    return query


def introduced_today(session: Session, enrollment: Enrollment, now: datetime) -> int:
    return (
        session.scalar(
            select(func.count())
            .select_from(Card)
            .where(
                Card.enrollment_id == enrollment.id,
                Card.direction == RECOGNIZE,
                Card.introduced_at >= start_of_today(now),
            )
        )
        or 0
    )


def new_left_today(session: Session, enrollment: Enrollment, now: datetime) -> int:
    return max(0, enrollment.new_per_day - introduced_today(session, enrollment, now))


def next_new_item(session: Session, enrollment: Enrollment, scope: Scope) -> Item | None:
    """The first item, in course order, that has no card yet."""
    seen = select(Card.item_id).where(
        Card.enrollment_id == enrollment.id, Card.direction == RECOGNIZE
    )
    query = (
        select(Item)
        .join(Unit, Item.unit_id == Unit.id)
        .where(Item.course_id == enrollment.course_id, Item.id.not_in(seen))
        .order_by(Unit.position, Item.position)
        .limit(1)
    )
    if scope.unit_id is not None:
        query = query.where(Item.unit_id == scope.unit_id)
    return session.scalar(query)


def introduce(session: Session, enrollment: Enrollment, item: Item, now: datetime) -> Card:
    card = Card(
        enrollment_id=enrollment.id,
        item_id=item.id,
        direction=RECOGNIZE,
        state=int(State.LEARNING),
        step=0,
        due=now,
        introduced_at=now,
    )
    session.add(card)
    session.flush()
    return card


def next_card(
    session: Session, enrollment: Enrollment, now: datetime, scope: Scope = Scope()
) -> Card | None:
    """Return the next card to show, creating a card for a new item if needed."""
    if scope.focus == "weak":
        query = _cards(enrollment, scope).where(Card.lapses > 0)
        if scope.since is not None:
            query = query.where((Card.last_review.is_(None)) | (Card.last_review < scope.since))
        return session.scalar(query.order_by(Card.lapses.desc(), Card.last_review).limit(1))

    due = session.scalar(
        _cards(enrollment, scope).where(Card.due <= now).order_by(Card.due).limit(1)
    )
    if due is not None:
        return due

    if new_left_today(session, enrollment, now) > 0:
        item = next_new_item(session, enrollment, scope)
        if item is not None:
            return introduce(session, enrollment, item, now)

    return session.scalar(
        _cards(enrollment, scope)
        .where(Card.state != int(State.REVIEW), Card.due <= now + LEARN_AHEAD)
        .order_by(Card.due)
        .limit(1)
    )


def unlock_produce_card(session: Session, card: Card, now: datetime) -> None:
    """Once a word is recognized reliably, also start practising it the other way round."""
    if card.direction != RECOGNIZE or card.state != State.REVIEW or card.item.kind == "cloze":
        return
    exists = session.scalar(
        select(Card.id).where(
            Card.enrollment_id == card.enrollment_id,
            Card.item_id == card.item_id,
            Card.direction == PRODUCE,
        )
    )
    if exists is None:
        session.add(
            Card(
                enrollment_id=card.enrollment_id,
                item_id=card.item_id,
                direction=PRODUCE,
                state=int(State.LEARNING),
                step=0,
                due=now,
                introduced_at=now,
            )
        )
