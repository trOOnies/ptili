"""Pick the next card to study for an enrollment.

A session shows the cards one way (the language being learned first, or the teaching language
first) or mixed. Mixed, the direction alternates when it can: a word starts with the language
being learned in front, and is also asked the other way round once it's known.

Order: cards that are due now, then new items (up to the enrollment's daily limit), then
learning cards that will be due in the next few minutes ("learn ahead"), so a session doesn't
stall waiting for a one-minute learning step.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from enum import StrEnum

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from ptili.models import Card, Enrollment, Item, Unit, Word
from ptili.services.srs import State

LEARN_AHEAD = timedelta(minutes=20)
# A word just answered one way doesn't come straight back the other way round.
OTHER_SIDE_DELAY = timedelta(minutes=10)

RECOGNIZE = "recognize"
PRODUCE = "produce"


class Side(StrEnum):
    """What is on the front of the cards."""

    TERM = "term"  # the language being learned
    MEANING = "meaning"  # the teaching language
    MIXED = "mixed"


@dataclass(frozen=True)
class Scope:
    """Optional restrictions on what a session studies."""

    unit_id: int | None = None
    # Only the learner's own cards.
    custom: bool = False
    # Gaps are filled in the language being learned, like the answers of "meaning" cards.
    side: Side = Side.MIXED
    # "weak": only cards that were forgotten at least once, most-forgotten first.
    focus: str | None = None
    # Session start; in "weak" focus, cards reviewed after it are skipped.
    since: datetime | None = None


def start_of_today(now: datetime) -> datetime:
    """Midnight of the learner's local day, as a UTC datetime."""
    local = now.astimezone()
    return datetime.combine(local.date(), time.min, tzinfo=local.tzinfo).astimezone(UTC)


def _cards(enrollment: Enrollment, scope: Scope) -> Select[tuple[Card]]:
    query = (
        select(Card)
        .join(Item, Card.item_id == Item.id)
        .join(Word, Item.word_id == Word.id)
        .where(Card.enrollment_id == enrollment.id)
    )
    if scope.side == Side.TERM:
        query = query.where(Card.direction == RECOGNIZE, Word.kind != "cloze")
    elif scope.side == Side.MEANING:
        query = query.where(or_(Card.direction == PRODUCE, Word.kind == "cloze"))
    return _in_scope(query, scope)


def _in_scope(query: Select, scope: Scope) -> Select:
    if scope.custom:
        query = query.where(Word.source == Word.CUSTOM)
    if scope.unit_id is not None:
        query = query.where(Item.unit_id == scope.unit_id)
    return query


def introduced_today(session: Session, enrollment: Enrollment, now: datetime) -> int:
    """Items seen for the first time today, in either direction. Words that were already
    known when the learner chose where to start don't use up the day's new words."""
    first = (
        select(func.min(Card.introduced_at).label("at"))
        .where(Card.enrollment_id == enrollment.id, Card.placed.is_(False))
        .group_by(Card.item_id)
        .subquery()
    )
    query = select(func.count()).where(first.c.at >= start_of_today(now))
    return session.scalar(query) or 0


def new_left_today(session: Session, enrollment: Enrollment, now: datetime) -> int:
    return max(0, enrollment.new_per_day - introduced_today(session, enrollment, now))


def next_new_item(session: Session, enrollment: Enrollment, scope: Scope) -> Item | None:
    """The first item that has no card yet: the learner's own, then in course order."""
    seen = select(Card.item_id).where(Card.enrollment_id == enrollment.id)
    query = (
        select(Item)
        .join(Word, Item.word_id == Word.id)
        .outerjoin(Unit, Item.unit_id == Unit.id)
        .where(Item.course_id == enrollment.course_id, Item.id.not_in(seen))
        .order_by(Item.unit_id.is_not(None), Unit.position, Item.position)
        .limit(1)
    )
    if scope.side == Side.TERM:
        query = query.where(Word.kind != "cloze")
    return session.scalar(_in_scope(query, scope))


def _other(direction: str) -> str:
    return PRODUCE if direction == RECOGNIZE else RECOGNIZE


def next_known_item(
    session: Session, enrollment: Enrollment, scope: Scope, direction: str
) -> Item | None:
    """An item known in the other direction that hasn't been asked in ``direction`` yet.

    Mixed sessions add that card as soon as a word is known; one-way sessions don't, so it
    may be missing when the learner changes direction.
    """
    asked = select(Card.item_id).where(
        Card.enrollment_id == enrollment.id, Card.direction == direction
    )
    query = (
        select(Item)
        .join(Word, Item.word_id == Word.id)
        .join(Card, Card.item_id == Item.id)
        .where(
            Card.enrollment_id == enrollment.id,
            Card.direction == _other(direction),
            Card.state == int(State.REVIEW),
            Word.kind != "cloze",
            Item.id.not_in(asked),
        )
        .order_by(Card.introduced_at, Card.id)
        .limit(1)
    )
    return session.scalar(_in_scope(query, scope))


def introduce(
    session: Session,
    enrollment: Enrollment,
    item: Item,
    now: datetime,
    direction: str = RECOGNIZE,
) -> Card:
    card = Card(
        enrollment_id=enrollment.id,
        item_id=item.id,
        direction=direction if item.kind != "cloze" else RECOGNIZE,
        state=int(State.LEARNING),
        step=0,
        due=now,
        introduced_at=now,
    )
    session.add(card)
    session.flush()
    return card


def _last_direction(session: Session, enrollment: Enrollment) -> str | None:
    return session.scalar(
        select(Card.direction)
        .where(Card.enrollment_id == enrollment.id, Card.last_review.is_not(None))
        .order_by(Card.last_review.desc())
        .limit(1)
    )


def next_card(
    session: Session, enrollment: Enrollment, now: datetime, scope: Scope = Scope()
) -> Card | None:
    """Return the next card to show, creating a card for a new item if needed."""
    if scope.focus == "weak":
        query = _cards(enrollment, scope).where(Card.lapses > 0)
        if scope.since is not None:
            query = query.where((Card.last_review.is_(None)) | (Card.last_review < scope.since))
        return session.scalar(query.order_by(Card.lapses.desc(), Card.last_review).limit(1))

    # The direction to ask next: the session's, or in a mixed one, not the last one asked.
    # Gaps count as "recognize": in a "meaning" session, they alternate with the words.
    last = _last_direction(session, enrollment) if scope.side != Side.TERM else None
    wanted = PRODUCE if scope.side == Side.MEANING or last == RECOGNIZE else RECOGNIZE

    query = _cards(enrollment, scope).where(Card.due <= now)
    if last is not None:
        query = query.order_by(Card.direction == last)
    due = session.scalar(query.order_by(Card.due).limit(1))
    if due is not None and (due.direction != last or due.direction == wanted):
        return due
    item = next_known_item(session, enrollment, scope, wanted)
    if item is not None:
        return introduce(session, enrollment, item, now, wanted)
    if due is not None:
        return due

    if new_left_today(session, enrollment, now) > 0:
        item = next_new_item(session, enrollment, scope)
        if item is not None:
            start = PRODUCE if scope.side == Side.MEANING else RECOGNIZE
            return introduce(session, enrollment, item, now, start)

    return session.scalar(
        _cards(enrollment, scope)
        .where(Card.state != int(State.REVIEW), Card.due <= now + LEARN_AHEAD)
        .order_by(Card.due)
        .limit(1)
    )


def unlock_other_side(session: Session, card: Card, now: datetime) -> None:
    """Once a word is known one way, also start practising it the other way round."""
    if card.state != State.REVIEW or card.item.kind == "cloze":
        return
    other = _other(card.direction)
    exists = session.scalar(
        select(Card.id).where(
            Card.enrollment_id == card.enrollment_id,
            Card.item_id == card.item_id,
            Card.direction == other,
        )
    )
    if exists is None:
        session.add(
            Card(
                enrollment_id=card.enrollment_id,
                item_id=card.item_id,
                direction=other,
                state=int(State.LEARNING),
                step=0,
                due=now + OTHER_SIDE_DELAY,
                introduced_at=now,
            )
        )
