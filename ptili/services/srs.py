"""Spaced repetition: a thin wrapper around the FSRS scheduler (py-fsrs)."""

from datetime import datetime
from enum import IntEnum

import fsrs

from ptili.models import Card

# Stability (in days) above which a card counts as "mature".
MATURE_STABILITY_DAYS = 21.0

_scheduler = fsrs.Scheduler(desired_retention=0.9, enable_fuzzing=True)


class Rating(IntEnum):
    AGAIN = 1
    HARD = 2
    GOOD = 3
    EASY = 4


class State(IntEnum):
    LEARNING = 1
    REVIEW = 2
    RELEARNING = 3


def _to_fsrs(card: Card) -> fsrs.Card:
    return fsrs.Card(
        card_id=card.id,
        state=fsrs.State(card.state),
        step=card.step,
        stability=card.stability,
        difficulty=card.difficulty,
        due=card.due,
        last_review=card.last_review,
    )


def review(card: Card, rating: Rating, now: datetime, duration_ms: int | None = None) -> None:
    """Apply a rating to ``card`` in place: new due date, stability, difficulty, counters."""
    was_review = card.state == State.REVIEW
    updated, _log = _scheduler.review_card(
        _to_fsrs(card), fsrs.Rating(int(rating)), review_datetime=now, review_duration=duration_ms
    )
    card.state = int(updated.state)
    card.step = updated.step
    card.stability = updated.stability
    card.difficulty = updated.difficulty
    card.due = updated.due
    card.last_review = updated.last_review
    card.reps += 1
    if was_review and rating == Rating.AGAIN:
        card.lapses += 1


def is_mature(card: Card) -> bool:
    return card.state == State.REVIEW and (card.stability or 0) >= MATURE_STABILITY_DAYS
