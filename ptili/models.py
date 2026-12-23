"""ORM models.

Content tables (languages, courses, units, words, items, lessons) are filled by the content
loader from the files in ``content``; words the learner adds are marked as custom. Learner
tables (enrollments, cards, review_log, lesson_progress, placements, settings) hold progress,
always scoped by enrollment, except for exercise_results, which are scoped by course.
"""

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ptili.db import Base
from ptili.languages import CLUE_RE, pick, pick_all


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Stores datetimes as naive UTC in SQLite and returns them timezone-aware."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):  # noqa: ANN001
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime given; use timezone-aware UTC datetimes")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect):  # noqa: ANN001
        return value.replace(tzinfo=UTC) if value is not None else None


# --- Content -------------------------------------------------------------------------------


class Language(Base):
    __tablename__ = "languages"

    code: Mapped[str] = mapped_column(String(8), primary_key=True)
    english_name: Mapped[str] = mapped_column(String(64))
    native_name: Mapped[str] = mapped_column(String(64))


class Course(Base):
    __tablename__ = "courses"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(32), unique=True)
    target_lang: Mapped[str] = mapped_column(ForeignKey("languages.code"))
    base_lang: Mapped[str] = mapped_column(ForeignKey("languages.code"))
    title: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")

    units: Mapped[list["Unit"]] = relationship(
        back_populates="course", order_by="Unit.position", cascade="all, delete-orphan"
    )


class Unit(Base):
    __tablename__ = "units"
    __table_args__ = (UniqueConstraint("course_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(64))
    cefr: Mapped[str] = mapped_column(String(2))
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")

    course: Mapped[Course] = relationship(back_populates="units")
    items: Mapped[list["Item"]] = relationship(
        back_populates="unit", order_by="Item.position", cascade="all, delete-orphan"
    )
    lessons: Mapped[list["Lesson"]] = relationship(
        back_populates="unit", order_by="Lesson.position", cascade="all, delete-orphan"
    )


class Word(Base):
    """The text of a flashcard, stored once whatever the courses that use it.

    It has a side per language, so the same word serves the courses that teach English to
    Spanish speakers and Spanish to English speakers. Values by language are read with
    ``ptili.languages``, which also handles regional variants.
    """

    __tablename__ = "words"

    PTILI = "ptili"
    CUSTOM = "custom"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Set for ptili's words: identifies them in the content files.
    key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    # "ptili": loaded from the content files. "custom": added by the learner.
    source: Mapped[str] = mapped_column(String(8), index=True)
    # "word", or "cloze" (a fill-in-the-blank sentence).
    kind: Mapped[str] = mapped_column(String(8), default="word")
    # {language: [main text, other accepted texts...]}. The gap of a cloze is "___".
    texts: Mapped[dict[str, list[str]]] = mapped_column(JSON)
    # Pronunciation guides by language (pinyin, kana/romaji...).
    readings: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    pos: Mapped[str] = mapped_column(String(16), default="")
    gender: Mapped[str] = mapped_column(String(4), default="")
    # An example sentence by language.
    examples: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    # Notes by the language being learned ("*": any), written in the other one.
    notes: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    # Cloze only: the word that fills the gap, then other accepted spellings.
    answers: Mapped[list[str]] = mapped_column(JSON, default=list)


class Item(Base):
    """A word placed in a course: one thing to learn. The text is the word's, seen from the
    course's languages."""

    __tablename__ = "items"
    __table_args__ = (UniqueConstraint("course_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    # Custom words don't belong to a unit.
    unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("units.id", ondelete="CASCADE"), nullable=True
    )
    word_id: Mapped[int] = mapped_column(ForeignKey("words.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(64))
    position: Mapped[int] = mapped_column(Integer)

    course: Mapped[Course] = relationship()
    unit: Mapped[Unit | None] = relationship(back_populates="items")
    word: Mapped[Word] = relationship(lazy="joined", innerjoin=True)

    @property
    def kind(self) -> str:
        return self.word.kind

    @property
    def custom(self) -> bool:
        return self.word.source == Word.CUSTOM

    @property
    def terms(self) -> list[str]:
        """The accepted texts in the language being learned."""
        texts = pick_all(self.word.texts, self.course.target_lang)
        if self.custom:
            return texts
        # Clues are for the speakers of the language, not for its learners.
        return list(dict.fromkeys(CLUE_RE.sub("", text) or text for text in texts))

    @property
    def term(self) -> str:
        return self.terms[0]

    @property
    def translations(self) -> list[str]:
        """The accepted texts in the teaching language; the first is the main answer."""
        return pick_all(self.word.texts, self.course.base_lang)

    @property
    def alternatives(self) -> list[str]:
        """Other accepted spellings of the term, or of a cloze's answer."""
        return self.word.answers[1:] if self.kind == "cloze" else self.terms[1:]

    @property
    def answer(self) -> str:
        return self.word.answers[0] if self.word.answers else ""

    @property
    def reading(self) -> str:
        return pick(self.word.readings, self.course.target_lang)

    @property
    def pos(self) -> str:
        return self.word.pos

    @property
    def example(self) -> str:
        return pick(self.word.examples, self.course.target_lang)

    @property
    def example_translation(self) -> str:
        return pick(self.word.examples, self.course.base_lang)

    @property
    def notes(self) -> str:
        return pick(self.word.notes, self.course.target_lang)


class Lesson(Base):
    __tablename__ = "lessons"
    __table_args__ = (UniqueConstraint("course_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(64))
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(128))
    summary: Mapped[str] = mapped_column(Text, default="")
    body_html: Mapped[str] = mapped_column(Text)

    unit: Mapped[Unit] = relationship(back_populates="lessons")


# --- Learner -------------------------------------------------------------------------------


class Enrollment(Base):
    __tablename__ = "enrollments"

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), unique=True
    )
    enrolled_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # Set when the learner unenrolls; progress is kept so re-enrolling restores it.
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    new_per_day: Mapped[int] = mapped_column(Integer, default=10)

    course: Mapped[Course] = relationship()

    @property
    def active(self) -> bool:
        return self.archived_at is None


class Card(Base):
    """Spaced-repetition state of one item, in one direction, for one enrollment."""

    __tablename__ = "cards"
    __table_args__ = (UniqueConstraint("enrollment_id", "item_id", "direction"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("enrollments.id", ondelete="CASCADE"))
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"))
    # "recognize": target -> base. "produce": base -> target.
    direction: Mapped[str] = mapped_column(String(10))
    # FSRS state: 1 Learning, 2 Review, 3 Relearning.
    state: Mapped[int] = mapped_column(Integer, default=1)
    step: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    stability: Mapped[float | None] = mapped_column(Float, nullable=True)
    difficulty: Mapped[float | None] = mapped_column(Float, nullable=True)
    due: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    last_review: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    reps: Mapped[int] = mapped_column(Integer, default=0)
    lapses: Mapped[int] = mapped_column(Integer, default=0)
    introduced_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # Added as already known when the learner chose where to start, not by studying it.
    placed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())

    item: Mapped[Item] = relationship()


class ReviewLog(Base):
    __tablename__ = "review_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    card_id: Mapped[int] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"), index=True)
    # Denormalized so per-course stats don't need a join through cards.
    enrollment_id: Mapped[int] = mapped_column(
        ForeignKey("enrollments.id", ondelete="CASCADE"), index=True
    )
    mode: Mapped[str] = mapped_column(String(8))
    rating: Mapped[int] = mapped_column(Integer)
    answer: Mapped[str] = mapped_column(String(256), default="")
    correct: Mapped[bool]
    reviewed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class LessonProgress(Base):
    __tablename__ = "lesson_progress"

    enrollment_id: Mapped[int] = mapped_column(
        ForeignKey("enrollments.id", ondelete="CASCADE"), primary_key=True
    )
    lesson_id: Mapped[int] = mapped_column(
        ForeignKey("lessons.id", ondelete="CASCADE"), primary_key=True
    )
    completed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # Completed by choosing where to start (see Card.placed).
    placed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class Placement(Base):
    """A placement test, being taken or waiting for the learner to accept its result."""

    __tablename__ = "placements"

    enrollment_id: Mapped[int] = mapped_column(
        ForeignKey("enrollments.id", ondelete="CASCADE"), primary_key=True
    )
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # [{item, unit (key), direction, mode, right, given}], in the order they were asked.
    answers: Mapped[list[dict]] = mapped_column(JSON, default=list)
    # The question on screen: {item, direction, mode, options}. Reloading doesn't change it.
    question: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class ExerciseResult(Base):
    """The learner's best round of an exercise, for a pair of languages."""

    __tablename__ = "exercise_results"

    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )
    topic: Mapped[str] = mapped_column(String(32), primary_key=True)
    activity: Mapped[str] = mapped_column(String(16), primary_key=True)
    best: Mapped[int] = mapped_column(Integer)  # percentage of right answers
    rounds: Mapped[int] = mapped_column(Integer, default=0)
    played_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[str] = mapped_column(String(256))
