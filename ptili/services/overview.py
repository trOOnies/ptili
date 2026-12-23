"""Overall progress: statistics and chart data across all of the learner's active courses."""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ptili.models import Card, ReviewLog
from ptili.services.progress import CourseProgress

HEATMAP_WEEKS = 53
ACCURACY_WEEKS = 12
ACCURACY_DAYS = 30
WORDS_MIN_DAYS = 30
WORDS_MAX_DAYS = 365
# Answers in a day from which each step of the heatmap's color scale starts.
ACTIVITY_LEVELS = (1, 20, 40, 80)
# An answer that took longer than this doesn't add more study time (the learner left).
MAX_ANSWER_MS = 60_000


@dataclass
class Day:
    day: date
    answers: int = 0
    correct: int = 0

    @property
    def level(self) -> int:
        return sum(self.answers >= start for start in ACTIVITY_LEVELS)


@dataclass
class HeatmapWeek:
    days: list[Day]  # Monday first; the current week stops at today
    month: int | None = None  # set where a month label goes


@dataclass
class AccuracyWeek:
    start: date
    answers: int
    correct: int

    @property
    def percent(self) -> int | None:
        return round(100 * self.correct / self.answers) if self.answers else None


@dataclass
class WordsDay:
    day: date
    new: int
    total: int


@dataclass
class Overview:
    items: int
    started: int
    known: int
    mature: int
    lessons: int
    lessons_done: int
    answers: int
    answers_today: int
    accuracy: int | None  # over the last ACCURACY_DAYS days
    study_seconds: int
    days_studied: int
    longest_streak: int
    heatmap: list[HeatmapWeek] = field(default_factory=list)
    accuracy_weeks: list[AccuracyWeek] = field(default_factory=list)
    words: list[WordsDay] = field(default_factory=list)

    @property
    def percent(self) -> int:
        total = self.items + self.lessons
        return round(100 * (self.known + self.lessons_done) / total) if total else 0

    @property
    def stages(self) -> list[tuple[str, int, int]]:
        """Words started, split by how well they are known: (name, count, share in %)."""
        counts = {
            "learning": self.started - self.known,
            "familiar": self.known - self.mature,
            "mastered": self.mature,
        }
        return [
            (name, count, round(100 * count / self.started) if self.started else 0)
            for name, count in counts.items()
        ]

    @property
    def words_axis_max(self) -> int:
        return axis_max(self.words[-1].total if self.words else 0)


def axis_max(value: int) -> int:
    """The smallest round even number that fits ``value``, so half of it is a clean tick."""
    scale = 1
    while True:
        for step in (2, 4, 6, 8, 10):
            if step * scale >= value:
                return step * scale
        scale *= 10


def longest_streak(days: set[date]) -> int:
    best = 0
    for day in days:
        if day - timedelta(days=1) in days:
            continue  # not the first day of its run
        length = 1
        while day + timedelta(days=length) in days:
            length += 1
        best = max(best, length)
    return best


def _heatmap(days: dict[date, Day], today: date) -> list[HeatmapWeek]:
    monday = today - timedelta(days=today.weekday())
    first = monday - timedelta(weeks=HEATMAP_WEEKS - 1)
    weeks = []
    for index in range(HEATMAP_WEEKS):
        dates = [first + timedelta(weeks=index, days=n) for n in range(7)]
        month = next((d.month for d in dates if d.day == 1), None)
        weeks.append(HeatmapWeek([days.get(d, Day(d)) for d in dates if d <= today], month))
    return weeks


def _accuracy_weeks(days: dict[date, Day], today: date) -> list[AccuracyWeek]:
    monday = today - timedelta(days=today.weekday())
    weeks = []
    for back in reversed(range(ACCURACY_WEEKS)):
        start = monday - timedelta(weeks=back)
        week = [days[d] for n in range(7) if (d := start + timedelta(days=n)) in days]
        weeks.append(
            AccuracyWeek(start, sum(d.answers for d in week), sum(d.correct for d in week))
        )
    return weeks


def _words(new_by_day: dict[date, int], today: date) -> list[WordsDay]:
    """Running total of words started, from the first one (at most a year ago)."""
    if not new_by_day:
        return []
    start = min(min(new_by_day), today - timedelta(days=WORDS_MIN_DAYS - 1))
    start = max(start, today - timedelta(days=WORDS_MAX_DAYS - 1))
    total = sum(count for day, count in new_by_day.items() if day < start)
    points = []
    for n in range((today - start).days + 1):
        day = start + timedelta(days=n)
        new = new_by_day.get(day, 0)
        total += new
        points.append(WordsDay(day, new, total))
    return points


def overview(session: Session, courses: list[CourseProgress], now: datetime) -> Overview:
    ids = [p.enrollment.id for p in courses]
    today = now.astimezone().date()

    # Times are stored as UTC; SQLite's 'localtime' turns them into local dates.
    review_day = func.date(ReviewLog.reviewed_at, "localtime")
    seconds = func.sum(func.min(ReviewLog.duration_ms, MAX_ANSWER_MS)) / 1000
    days: dict[date, Day] = {}
    study_seconds = 0.0
    for day, answers, correct, spent in session.execute(
        select(review_day, func.count(), func.count().filter(ReviewLog.correct), seconds)
        .where(ReviewLog.enrollment_id.in_(ids))
        .group_by(review_day)
    ):
        key = date.fromisoformat(day)
        days[key] = Day(key, answers, correct)
        study_seconds += float(spent or 0)

    # A card is created when a new word is shown: only count it once it has been answered.
    # A word may have two cards, one per direction: it started with the first one.
    first = (
        select(func.min(Card.introduced_at).label("at"))
        .where(Card.enrollment_id.in_(ids), Card.reps > 0)
        .group_by(Card.item_id)
        .subquery()
    )
    start_day = func.date(first.c.at, "localtime")
    new_by_day = {
        date.fromisoformat(day): count
        for day, count in session.execute(select(start_day, func.count()).group_by(start_day))
    }

    recent = [d for d in days.values() if (today - d.day).days < ACCURACY_DAYS]
    recent_answers = sum(d.answers for d in recent)
    return Overview(
        items=sum(p.items for p in courses),
        started=sum(new_by_day.values()),
        known=sum(p.known for p in courses),
        mature=sum(p.mature for p in courses),
        lessons=sum(p.lessons for p in courses),
        lessons_done=sum(p.lessons_done for p in courses),
        answers=sum(d.answers for d in days.values()),
        answers_today=days[today].answers if today in days else 0,
        accuracy=(
            round(100 * sum(d.correct for d in recent) / recent_answers) if recent_answers else None
        ),
        study_seconds=round(study_seconds),
        days_studied=len(days),
        longest_streak=longest_streak(set(days)),
        heatmap=_heatmap(days, today),
        accuracy_weeks=_accuracy_weeks(days, today),
        words=_words(new_by_day, today),
    )
