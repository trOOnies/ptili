"""The placement test: find how much of a course the learner already knows.

The course is a line of units, and the learner's level is a point on it: how many units, from
the first one, they already know. The test keeps a probability for each level and updates it
with every answer (Bayes' rule). The next question comes from the unit whose answer is expected
to tell the most, so it moves up after right answers, down after wrong ones, and closes in on
the learner's level. It stops once the level is clear.
"""

import math
import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ptili.models import Enrollment, Item, Placement, Unit
from ptili.services import queue
from ptili.services.grading import Verdict, grade_typed
from ptili.services.study import Mode, Option, Question, make_question, primary_text

MIN_QUESTIONS = 25
MAX_QUESTIONS = 60
# The test ends when the level is this likely to be within a few units of the estimate...
CONFIDENCE = 0.95
# ...or, so beginners don't go through a long test, when they are this likely to be one.
BEGINNER_MIN_QUESTIONS = 10
BEGINNER_CONFIDENCE = 0.8
# How often a learner misses a word they should know (a slip, or a gap in their vocabulary).
SLIP = 0.1
# How often a wrong or unknown word is answered right by luck. There is an "I don't know"
# button, so it's less than one in four options.
GUESS = {Mode.CHOICE: 0.2, Mode.TYPED: 0.02}
# Units near the best one for the next question, to vary the topics.
NEARLY_BEST = 0.9

# What is asked, in turns: reading, writing, gaps (grammar), recalling.
FORMATS = (
    (queue.RECOGNIZE, Mode.CHOICE, "word"),
    (queue.PRODUCE, Mode.CHOICE, "word"),
    (queue.RECOGNIZE, Mode.CHOICE, "cloze"),
    (queue.PRODUCE, Mode.TYPED, "word"),
)


def margin(units: int) -> int:
    """How many units off the estimate may be: the test can't tell neighbours apart."""
    return max(1, round(units / 18))


def _spread(units: int) -> float:
    """How gradually knowledge fades around the learner's level, in units."""
    return max(0.6, units / 15)


def p_correct(level: int, unit: int, mode: Mode, units: int) -> float:
    """The chance that someone who knows the first ``level`` units answers about ``unit``."""
    knows = 1 / (1 + math.exp(-(level - unit - 0.5) / _spread(units)))
    guess = GUESS[mode]
    return guess + (1 - guess - SLIP) * knows


def beliefs(units: int, answers: Iterable[tuple[int, Mode, bool]]) -> list[float]:
    """The probability of each level, 0 (a beginner) to ``units`` (knows it all)."""
    weights = [1.0] * (units + 1)
    for unit, mode, right in answers:
        for level in range(units + 1):
            p = p_correct(level, unit, mode, units)
            weights[level] *= p if right else 1 - p
        total = sum(weights)
        weights = [w / total for w in weights]
    total = sum(weights)
    return [w / total for w in weights]


def estimate(belief: list[float]) -> int:
    """The level: the middle of the distribution."""
    total = 0.0
    for level, p in enumerate(belief):
        total += p
        if total >= 0.5:
            return level
    return len(belief) - 1


def confidence(belief: list[float]) -> float:
    level, off = estimate(belief), margin(len(belief) - 1)
    return sum(belief[max(0, level - off) : level + off + 1])


def is_done(belief: list[float], answered: int) -> bool:
    if answered >= MAX_QUESTIONS:
        return True
    if answered >= BEGINNER_MIN_QUESTIONS and (
        sum(belief[: margin(len(belief) - 1)]) >= BEGINNER_CONFIDENCE
    ):
        return True
    return answered >= MIN_QUESTIONS and confidence(belief) >= CONFIDENCE


def _entropy(p: float) -> float:
    return 0.0 if p in (0, 1) else -p * math.log(p) - (1 - p) * math.log(1 - p)


def information(belief: list[float], unit: int, mode: Mode) -> float:
    """How much an answer about ``unit`` is expected to tell about the level."""
    units = len(belief) - 1
    chances = [p_correct(level, unit, mode, units) for level in range(units + 1)]
    overall = sum(b * p for b, p in zip(belief, chances, strict=True))
    return _entropy(overall) - sum(b * _entropy(p) for b, p in zip(belief, chances, strict=True))


def choose_unit(belief: list[float], mode: Mode, asked: Counter[int], rng: random.Random) -> int:
    """The unit to ask about: of the most telling ones, one that was asked the least."""
    gains = {u: information(belief, u, mode) for u in range(len(belief) - 1)}
    best = max(gains.values())
    near = [u for u, gain in gains.items() if gain >= NEARLY_BEST * best]
    return min(near, key=lambda u: (asked[u], rng.random()))


# --- Taking the test -----------------------------------------------------------------------


@dataclass(frozen=True)
class LevelScore:
    cefr: str
    asked: int
    right: int


@dataclass(frozen=True)
class Missed:
    item: Item
    given: str


@dataclass(frozen=True)
class Result:
    level: int  # how many units, from the first one, are known
    asked: int
    right: int
    scores: list[LevelScore]
    missed: list[Missed]


def _units(enrollment: Enrollment) -> list[Unit]:
    return enrollment.course.units


def _belief(placement: Placement, units: list[Unit]) -> list[float]:
    # By key: the course's files may have changed since the test started.
    index = {unit.key: n for n, unit in enumerate(units)}
    return beliefs(
        len(units),
        [
            (index[a["unit"]], Mode(a["mode"]), a["right"])
            for a in placement.answers
            if a["unit"] in index
        ],
    )


def _pick_item(
    items: list[Item], asked: set[int], kind: str, mode: Mode, rng: random.Random
) -> Item | None:
    """An item of the unit that hasn't been asked, of ``kind`` if there is one left."""

    def order(item: Item) -> tuple[bool, bool, float]:
        # Long phrases have too many right translations to be typed.
        long = mode == Mode.TYPED and len(item.term.split()) > 2
        return (item.kind != kind, long, rng.random())

    return min((i for i in items if i.id not in asked), key=order, default=None)


def _next_question(
    session: Session, enrollment: Enrollment, placement: Placement, rng: random.Random
) -> dict | None:
    """Choose the next question, or None when the test is over."""
    units = _units(enrollment)
    belief = _belief(placement, units)
    answered = len(placement.answers)
    if is_done(belief, answered):
        return None
    direction, mode, kind = FORMATS[answered % len(FORMATS)]
    asked = {a["item"] for a in placement.answers}
    index = {unit.key: n for n, unit in enumerate(units)}
    counts = Counter(index[a["unit"]] for a in placement.answers if a["unit"] in index)
    unit = units[choose_unit(belief, mode, counts, rng)]
    item = _pick_item(unit.items, asked, kind, mode, rng)
    if item is None:  # every item of the unit was asked
        left = [i for u in units for i in u.items]
        item = _pick_item(left, asked, kind, mode, rng)
        if item is None:
            return None
    if item.kind == "cloze":
        direction = queue.RECOGNIZE
    question = make_question(session, enrollment.course, item, direction, mode, rng)
    return {
        "item": item.id,
        "direction": direction,
        "mode": str(mode),
        "options": [option.item_id for option in question.options],
    }


def _advance(
    session: Session, enrollment: Enrollment, placement: Placement, now: datetime, rng=None
) -> None:  # noqa: ANN001
    placement.question = _next_question(session, enrollment, placement, rng or random.Random())
    if placement.question is None:
        placement.finished_at = now


def begin(
    session: Session, enrollment: Enrollment, now: datetime, rng: random.Random | None = None
) -> Placement:
    """Start a test, replacing the previous one."""
    old = session.get(Placement, enrollment.id)
    if old is not None:
        session.delete(old)
        session.flush()
    placement = Placement(enrollment_id=enrollment.id, started_at=now, answers=[])
    session.add(placement)
    _advance(session, enrollment, placement, now, rng)
    return placement


def _same_meaning(session: Session, item: Item, text: str) -> list[str]:
    """Terms of the course's other words that also translate ``text``."""
    others = session.scalars(
        select(Item).where(Item.course_id == item.course_id, Item.id != item.id)
    )
    wanted = text.casefold()
    return [
        term
        for other in others
        if other.kind != "cloze" and wanted in {t.casefold() for t in other.translations}
        for term in other.terms
    ]


def current_question(
    session: Session, enrollment: Enrollment, placement: Placement
) -> Question | None:
    """The question on screen, or None if its words are no longer in the course."""
    data = placement.question
    if data is None:
        return None
    item = session.get(Item, data["item"])
    if item is None:
        return None
    mode = Mode(data["mode"])
    question = make_question(session, enrollment.course, item, data["direction"], Mode.TYPED)
    question.mode = mode
    if mode == Mode.CHOICE:
        options = [session.get(Item, option) for option in data["options"]]
        if None in options:
            return None
        question.options = [
            Option(option.id, primary_text(option, data["direction"])) for option in options
        ]
    elif item.kind != "cloze" and data["direction"] == queue.PRODUCE:
        question.accepted += _same_meaning(session, item, question.prompt)
    return question


def resume(
    session: Session, enrollment: Enrollment, placement: Placement, now: datetime
) -> Question | None:
    """The question to show, choosing another one if it's gone. None: the test is over."""
    question = current_question(session, enrollment, placement)
    if question is None and placement.finished_at is None:
        _advance(session, enrollment, placement, now)
        question = current_question(session, enrollment, placement)
    return question


def answer(
    session: Session,
    enrollment: Enrollment,
    placement: Placement,
    now: datetime,
    *,
    typed: str | None = None,
    choice: int | None = None,
    rng: random.Random | None = None,
) -> None:
    """Grade the question on screen and choose the next one. No answer: "I don't know"."""
    question = current_question(session, enrollment, placement)
    if question is not None:
        right, given = False, ""
        if question.mode == Mode.TYPED:
            given = (typed or "").strip()[:256]
            grade = grade_typed(given, question.accepted, question.answer_lang)
            right = grade.verdict != Verdict.WRONG
        elif choice is not None:
            given = next((o.text for o in question.options if o.item_id == choice), "")
            right = choice == question.item.id
        placement.answers = [
            *placement.answers,
            {
                "item": question.item.id,
                "unit": question.item.unit.key,
                "direction": placement.question["direction"],
                "mode": str(question.mode),
                "right": right,
                "given": given,
            },
        ]
    _advance(session, enrollment, placement, now, rng)


def finish(placement: Placement, now: datetime) -> None:
    """Stop early, with what is known so far."""
    placement.question = None
    placement.finished_at = now


def result(session: Session, enrollment: Enrollment, placement: Placement) -> Result:
    units = _units(enrollment)
    cefr = {unit.key: unit.cefr for unit in units}
    asked: Counter[str] = Counter()
    right: Counter[str] = Counter()
    missed = []
    for a in placement.answers:
        if a["unit"] not in cefr:
            continue
        asked[cefr[a["unit"]]] += 1
        if a["right"]:
            right[cefr[a["unit"]]] += 1
        elif (item := session.get(Item, a["item"])) is not None:
            missed.append(Missed(item, a["given"]))
    return Result(
        # Without answers there is nothing to go on: start from the beginning.
        level=estimate(_belief(placement, units)) if asked else 0,
        asked=asked.total(),
        right=right.total(),
        scores=[LevelScore(level, asked[level], right[level]) for level in sorted(asked)],
        missed=missed,
    )
