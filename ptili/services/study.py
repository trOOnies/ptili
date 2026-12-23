"""Turn cards into questions, and answers into reviews."""

import random
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from ptili.models import Card, Course, Enrollment, Item, ReviewLog
from ptili.services import queue, srs
from ptili.services.grading import Grade, Verdict, grade_typed
from ptili.services.srs import Rating


class Mode(StrEnum):
    FLIP = "flip"
    TYPED = "typed"
    CHOICE = "choice"


@dataclass(frozen=True)
class Option:
    item_id: int
    text: str


@dataclass
class Question:
    card: Card
    item: Item
    mode: Mode
    prompt: str
    prompt_lang: str
    # Language the learner answers in.
    answer_lang: str
    # Accepted answers, first one is the main answer shown on reveal.
    accepted: list[str]
    hint: str = ""
    options: list[Option] = field(default_factory=list)
    is_new: bool = False

    @property
    def answer(self) -> str:
        return self.accepted[0]


@dataclass
class Feedback:
    question: Question
    verdict: Verdict
    rating: Rating
    given: str
    expected: str
    log_id: int | None = None


class StudyError(ValueError):
    pass


def _primary(item: Item, direction: str) -> str:
    """The main answer text of an item, as shown in multiple-choice options."""
    if item.kind == "cloze":
        return item.answer
    return item.translations[0] if direction == queue.RECOGNIZE else item.term


def build_question(
    session: Session, course: Course, card: Card, mode: Mode, rng: random.Random | None = None
) -> Question:
    item = card.item
    target, base = course.target_lang, course.base_lang
    is_new = card.reps == 0
    if item.kind == "cloze":
        q = Question(
            card=card,
            item=item,
            mode=mode,
            prompt=item.term,
            prompt_lang=target,
            answer_lang=target,
            accepted=[item.answer, *item.alternatives],
            hint=item.translations[0],
            is_new=is_new,
        )
    elif card.direction == queue.RECOGNIZE:
        q = Question(
            card=card,
            item=item,
            mode=mode,
            prompt=item.term,
            prompt_lang=target,
            answer_lang=base,
            accepted=list(item.translations),
            is_new=is_new,
        )
    else:
        q = Question(
            card=card,
            item=item,
            mode=mode,
            prompt=item.translations[0],
            prompt_lang=base,
            answer_lang=target,
            accepted=[item.term, *item.alternatives],
            hint=item.pos,
            is_new=is_new,
        )
    if mode == Mode.CHOICE:
        q.options = build_options(session, item, card.direction, rng or random.Random())
    return q


def build_options(
    session: Session, item: Item, direction: str, rng: random.Random, count: int = 4
) -> list[Option]:
    """The right answer plus distractors, preferring the same unit and part of speech."""
    correct = _primary(item, direction)
    accepted = item.translations if direction == queue.RECOGNIZE else item.terms
    pool = session.scalars(
        select(Item).where(Item.course_id == item.course_id, Item.id != item.id)
    ).all()
    if item.kind == "cloze":
        pool = [p for p in pool if p.kind == "cloze"] or [p for p in pool if p.kind == "word"]
    else:
        pool = [p for p in pool if p.kind != "cloze"]

    def closeness(other: Item) -> tuple[int, float]:
        same_unit = other.unit_id == item.unit_id
        same_pos = bool(item.pos) and other.pos == item.pos
        return (-(2 * same_pos + same_unit), rng.random())

    options = [Option(item.id, correct)]
    # Other right answers would be unfair distractors.
    taken = {text.casefold() for text in (correct, *(accepted if item.kind != "cloze" else ()))}
    for other in sorted(pool, key=closeness):
        text = _primary(other, direction)
        if text.casefold() not in taken:
            options.append(Option(other.id, text))
            taken.add(text.casefold())
        if len(options) == count:
            break
    rng.shuffle(options)
    return options


def get_card(session: Session, enrollment: Enrollment, card_id: int) -> Card:
    card = session.get(Card, card_id)
    if card is None or card.enrollment_id != enrollment.id:
        raise StudyError("unknown card")
    return card


def submit_answer(
    session: Session,
    enrollment: Enrollment,
    card: Card,
    mode: Mode,
    *,
    now: datetime,
    rating: int | None = None,
    typed: str | None = None,
    choice: int | None = None,
    duration_ms: int | None = None,
    side: queue.Side = queue.Side.MIXED,
) -> Feedback:
    """Grade an answer, reschedule the card and log the review."""
    question = build_question(session, enrollment.course, card, mode)
    given = ""
    if mode == Mode.FLIP:
        if rating not in (1, 2, 3, 4):
            raise StudyError("rating must be 1-4")
        grade = Grade(
            Verdict.WRONG if rating == Rating.AGAIN else Verdict.CORRECT,
            Rating(rating),
            question.answer,
        )
    elif mode == Mode.TYPED:
        given = (typed or "").strip()[:256]
        grade = grade_typed(given, question.accepted, question.answer_lang)
    else:
        if choice is None:
            raise StudyError("choose an option")
        chosen = session.get(Item, choice)
        given = _primary(chosen, card.direction) if chosen is not None else ""
        right = choice == card.item_id
        grade = Grade(
            Verdict.CORRECT if right else Verdict.WRONG,
            Rating.GOOD if right else Rating.AGAIN,
            question.answer,
        )

    srs.review(card, grade.rating, now, duration_ms)
    if side == queue.Side.MIXED:
        queue.unlock_other_side(session, card, now)
    log = ReviewLog(
        card_id=card.id,
        enrollment_id=enrollment.id,
        mode=str(mode),
        rating=int(grade.rating),
        answer=given,
        correct=grade.verdict != Verdict.WRONG,
        reviewed_at=now,
        duration_ms=duration_ms,
    )
    session.add(log)
    session.commit()
    return Feedback(question, grade.verdict, grade.rating, given, grade.expected, log.id)
