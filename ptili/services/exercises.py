"""The Exercises tab: short games about a topic (colors, fruits, sports...).

They don't belong to a course and don't change its progress. Each topic is written once, in
every language (``content/exercises``), so an exercise is the same for any pair of languages
that has a course: only the words change.

A round is made from a seed, carried in the URL: the same seed always gives the same questions,
so pages can be reloaded and nothing needs to be stored until the round ends.
"""

import random
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ptili.config import get_settings
from ptili.content.schema import ExerciseFile, ExerciseWord
from ptili.languages import pick, pick_all
from ptili.models import Course, ExerciseResult, utcnow
from ptili.services.grading import Grade, Verdict, grade_typed
from ptili.services.loader import parse_exercises
from ptili.services.srs import Rating

ROUND_SIZE = 10
MATCH_SIZE = 8
OPTIONS = 4


class Activity(StrEnum):
    READ = "read"  # a word: choose its picture
    PICTURES = "pictures"  # a picture: choose its word
    MATCH = "match"  # pair words with their translations
    ODD = "odd"  # which word is about something else?
    # Each topic has one of these.
    RIDDLES = "riddles"  # emoji clues
    MIX = "mix"  # which color do these two make?
    SUMS = "sums"
    WRITE = "write"  # a picture: write its word


@dataclass(frozen=True)
class Pair:
    """The languages of an exercise, which are those of a course."""

    course: Course

    @property
    def target(self) -> str:
        return self.course.target_lang

    @property
    def base(self) -> str:
        return self.course.base_lang


@dataclass(frozen=True)
class Word:
    """A word of a topic, seen from a pair of languages."""

    key: str
    pic: str
    term: str
    reading: str
    meaning: str
    accepted: list[str]


@dataclass(frozen=True)
class Question:
    activity: Activity
    answer: Word
    # What is asked about: pictures or text, depending on the activity.
    clue: list[str] = field(default_factory=list)
    clue_label: str = ""  # the clue in words, for screen readers
    options: list[Word] = field(default_factory=list)  # none: the answer is typed


@cache
def _load(content_dir: Path, pairs: frozenset[tuple[str, str]]) -> dict[str, ExerciseFile]:
    return parse_exercises(content_dir, set(pairs))


def load_topics(session: Session) -> dict[str, ExerciseFile]:
    rows = session.execute(select(Course.target_lang, Course.base_lang))
    return _load(get_settings().content_dir, frozenset((target, base) for target, base in rows))


def activities(topic: ExerciseFile) -> list[Activity]:
    """The exercises of a topic, from easier to harder."""
    special = Activity.MIX if topic.mixes else Activity.SUMS if topic.sums else Activity.RIDDLES
    return [
        Activity.READ,
        Activity.PICTURES,
        Activity.MATCH,
        Activity.ODD,
        special,
        Activity.WRITE,
    ]


def _word(word: ExerciseWord, pair: Pair) -> Word:
    terms = pick_all(word.texts, pair.target)
    reading = pick(word.readings, pair.target)
    # "あか (aka)": both the kana and the romaji are right answers.
    spoken = [part.strip() for part in reading.replace(")", "").split("(") if part.strip()]
    return Word(
        key=word.key,
        pic=word.pic,
        term=terms[0],
        reading=reading,
        meaning=pick_all(word.texts, pair.base)[0],
        accepted=[*terms, *spoken],
    )


def words(topic: ExerciseFile, pair: Pair) -> list[Word]:
    return [_word(word, pair) for word in topic.words]


def _with_options(answer: Word, others: list[Word], rng: random.Random) -> list[Word]:
    options = [answer, *rng.sample(others, min(OPTIONS - 1, len(others)))]
    rng.shuffle(options)
    return options


def _outsiders(topics: dict[str, ExerciseFile], name: str, pair: Pair) -> list[Word]:
    """Words of the topics that have nothing to do with this one."""
    related = {name, *topics[name].related}
    related |= {other for other, topic in topics.items() if name in topic.related}
    own = {text.casefold() for word in words(topics[name], pair) for text in word.accepted}
    return [
        word
        for other, topic in topics.items()
        if other not in related
        for word in words(topic, pair)
        if not own & {text.casefold() for text in word.accepted}
    ]


def _sums(numbers: list[Word], rng: random.Random) -> list[Question]:
    by_value = {int(word.pic): word for word in numbers}
    top = max(by_value)
    questions = []
    for value in rng.sample([v for v in by_value if v >= 2], ROUND_SIZE):
        answer = by_value[value]
        if rng.random() < 0.5:
            first = rng.randint(1, value - 1)
            clue = f"{first} + {value - first}"
        else:
            taken = rng.randint(1, max(1, top - value))
            clue = f"{value + taken} − {taken}"
        near = [w for v, w in by_value.items() if v != value and abs(v - value) <= 5]
        options = _with_options(answer, near, rng)
        questions.append(Question(Activity.SUMS, answer, [clue], clue, options))
    return questions


def make_round(
    topics: dict[str, ExerciseFile], name: str, activity: Activity, pair: Pair, seed: int
) -> list[Question]:
    """The questions of a round; for ``match``, a pair of words each."""
    topic = topics[name]
    rng = random.Random(f"{name}/{activity}/{seed}")
    pool = words(topic, pair)
    by_key = {word.key: word for word in pool}

    if activity == Activity.SUMS:
        return _sums(pool, rng)
    if activity == Activity.ODD:
        questions = []
        for odd in rng.sample(_outsiders(topics, name, pair), ROUND_SIZE):
            questions.append(Question(activity, odd, options=_with_options(odd, pool, rng)))
        return questions
    if activity in (Activity.RIDDLES, Activity.MIX):
        clues = topic.mixes or {key: (clue,) for key, clue in topic.riddles.items()}
        questions = []
        for key in rng.sample(list(clues), min(ROUND_SIZE, len(clues))):
            clue, label, used = list(clues[key]), "", {key}
            if activity == Activity.MIX:
                used |= set(clue)
                label = " + ".join(by_key[k].meaning for k in clue)
                clue = [by_key[k].pic for k in clue]
            others = [word for word in pool if word.key not in used]
            options = _with_options(by_key[key], others, rng)
            questions.append(Question(activity, by_key[key], clue, label, options))
        return questions

    size = MATCH_SIZE if activity == Activity.MATCH else ROUND_SIZE
    questions = []
    for answer in rng.sample(pool, min(size, len(pool))):
        options = []
        if activity in (Activity.READ, Activity.PICTURES):
            options = _with_options(answer, [w for w in pool if w is not answer], rng)
        questions.append(Question(activity, answer, [answer.pic], answer.meaning, options))
    return questions


def shuffled_terms(questions: list[Question], seed: int) -> list[Word]:
    """The words of a ``match`` round, in another order."""
    terms = [question.answer for question in questions]
    random.Random(f"match/{seed}").shuffle(terms)
    return terms


def grade(question: Question, given: str, pair: Pair) -> Grade:
    """``given`` is the text typed, or the key of the option chosen."""
    if not question.options:
        return grade_typed(given, question.answer.accepted, pair.target)
    right = given == question.answer.key
    return Grade(
        Verdict.CORRECT if right else Verdict.WRONG,
        Rating.GOOD if right else Rating.AGAIN,
        question.answer.term,
    )


def save_result(
    session: Session, pair: Pair, name: str, activity: Activity, right: int, total: int
) -> None:
    percent = round(100 * min(right, total) / total)
    row = session.get(ExerciseResult, (pair.course.id, name, str(activity)))
    if row is None:
        row = ExerciseResult(
            course_id=pair.course.id, topic=name, activity=str(activity), best=0, rounds=0
        )
        session.add(row)
    row.best = max(row.best, percent)
    row.rounds += 1
    row.played_at = utcnow()


def best_results(session: Session, pair: Pair) -> dict[str, dict[str, int]]:
    """The best percentage by topic and activity."""
    best: dict[str, dict[str, int]] = {}
    for row in session.scalars(
        select(ExerciseResult).where(ExerciseResult.course_id == pair.course.id)
    ):
        best.setdefault(row.topic, {})[row.activity] = row.best
    return best


def latest_course(session: Session) -> Course | None:
    """The course whose languages were used last."""
    return session.scalar(
        select(Course)
        .join(ExerciseResult, ExerciseResult.course_id == Course.id)
        .order_by(ExerciseResult.played_at.desc())
        .limit(1)
    )
