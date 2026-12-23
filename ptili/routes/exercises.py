"""The Exercises tab: choose the languages, a topic and one of its exercises.

Like study sessions, everything works with plain forms and links; ``study.js`` shows the
feedback in place and ``match.js`` turns the matching exercise into tiles.
"""

import random
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from ptili.content.schema import ExerciseFile
from ptili.models import Course
from ptili.routes.pages import active_enrollments, clear_prefetched, redirect
from ptili.services import exercises
from ptili.services.deck import latest_enrollment
from ptili.services.exercises import Activity, Pair, Question
from ptili.services.grading import Verdict
from ptili.web import Ctx, CtxDep, require_username

router = APIRouter(dependencies=[Depends(require_username)])

MAX_SEED = 999_999

From = Annotated[str | None, Query(alias="from")]


def _courses(ctx: Ctx) -> list[Course]:
    return sorted(
        ctx.session.scalars(select(Course)),
        key=lambda course: ctx.t(f"lang.{course.target_lang}").casefold(),
    )


def _default_course(ctx: Ctx, courses: list[Course]) -> Course:
    """The languages used last, or those of the course studied last."""
    if (latest := exercises.latest_course(ctx.session)) is not None:
        return latest
    if enrollments := active_enrollments(ctx):
        return latest_enrollment(ctx.session, enrollments).course
    return next((c for c in courses if c.base_lang == ctx.locale), courses[0])


def _choose_pair(ctx: Ctx, courses: list[Course], base: str | None, target: str | None):  # noqa: ANN202
    """The pair to use, and whether it's the one asked for: only courses' pairs exist."""
    if not base and not target:
        return Pair(_default_course(ctx, courses)), True
    for course in courses:
        if (course.base_lang, course.target_lang) == (base, target):
            return Pair(course), True
    near = [c for c in courses if c.base_lang == base] or [
        c for c in courses if c.target_lang == target
    ]
    return Pair(near[0] if near else _default_course(ctx, courses)), False


@dataclass
class Round:
    """An exercise in progress, carried in the URL."""

    topic: str
    activity: Activity
    pair: Pair
    seed: int
    done: int = 0
    correct: int = 0

    def url(self, **changes: object) -> str:
        data = {
            "from": self.pair.base,
            "to": self.pair.target,
            "seed": self.seed,
            "done": self.done,
            "ok": self.correct,
            **changes,
        }
        query = urlencode({k: v for k, v in data.items() if v is not None})
        return f"/exercises/{self.topic}/{self.activity}?{query}"


def _exact_pair(ctx: Ctx, base: str | None, target: str | None) -> Pair:
    pair, exact = _choose_pair(ctx, _courses(ctx), base, target)
    if not exact:
        raise HTTPException(404, ctx.t("error.no_such_pair"))
    return pair


def _topic(ctx: Ctx, name: str) -> tuple[dict[str, ExerciseFile], ExerciseFile]:
    topics = exercises.load_topics(ctx.session)
    if name not in topics:
        raise HTTPException(404, ctx.t("error.topic_not_found"))
    return topics, topics[name]


def _activity(ctx: Ctx, topic: ExerciseFile, activity: Activity) -> None:
    if activity not in exercises.activities(topic):
        raise HTTPException(404, ctx.t("error.topic_not_found"))


@router.get("/exercises")
def exercises_page(ctx: CtxDep, from_: From = None, to: str | None = None):
    courses = _courses(ctx)
    if not courses:
        raise HTTPException(404, ctx.t("catalog.none"))
    pair, exact = _choose_pair(ctx, courses, from_, to)
    return ctx.render(
        "pages/exercises.html",
        pair=pair,
        exact=exact,
        bases=sorted({c.base_lang for c in courses}, key=lambda code: ctx.t(f"lang.{code}")),
        courses=courses,
        topics=exercises.load_topics(ctx.session),
        activities=exercises.activities,
        best=exercises.best_results(ctx.session, pair),
    )


@router.get("/exercises/{name}")
def topic_page(ctx: CtxDep, name: str, from_: From = None, to: str | None = None):
    pair = _exact_pair(ctx, from_, to)
    _topics, topic = _topic(ctx, name)
    return ctx.render(
        "pages/exercise_topic.html",
        pair=pair,
        name=name,
        topic=topic,
        activities=exercises.activities(topic),
        words=exercises.words(topic, pair),
        best=exercises.best_results(ctx.session, pair).get(name, {}),
    )


def _match_page(ctx: Ctx, round_: Round, common: dict, given: str | None):  # noqa: ANN202
    """All the pairs at once. ``given``: the words chosen, in the order of the questions."""
    questions = common["questions"]
    chosen = given.split(",") if given is not None else []
    if given is None:
        terms = exercises.shuffled_terms(questions, round_.seed)
        return ctx.render("pages/exercise_match.html", terms=terms, **common)
    chosen += [""] * (len(questions) - len(chosen))
    rows = [
        (question, key == question.answer.key)
        for question, key in zip(questions, chosen, strict=False)
    ]
    round_.done, round_.correct = len(rows), sum(right for _, right in rows)
    return ctx.render("pages/exercise_done.html", rows=rows, **common)


@router.get("/exercises/{name}/{activity}")
def exercise_page(
    ctx: CtxDep,
    name: str,
    activity: Activity,
    from_: From = None,
    to: str | None = None,
    seed: Annotated[int | None, Query(ge=0, le=MAX_SEED)] = None,
    done: Annotated[int, Query(ge=0)] = 0,
    ok: Annotated[int, Query(ge=0)] = 0,
    given: str | None = None,
):
    """A question, its feedback without JS (``given`` is the answer), or the final score."""
    pair = _exact_pair(ctx, from_, to)
    topics, topic = _topic(ctx, name)
    _activity(ctx, topic, activity)
    if seed is None:
        return redirect(Round(name, activity, pair, random.randint(0, MAX_SEED)).url())
    questions = exercises.make_round(topics, name, activity, pair, seed)
    done = min(done, len(questions))
    round_ = Round(name, activity, pair, seed, done, min(ok, done))
    order = exercises.activities(topic)
    following = order.index(activity) + 1
    common = {
        "pair": pair,
        "name": name,
        "topic": topic,
        "activity": activity,
        "round": round_,
        "questions": questions,
        "next_activity": order[following] if following < len(order) else None,
    }
    if activity == Activity.MATCH:
        return _match_page(ctx, round_, common, given)
    if done >= len(questions):
        return ctx.render("pages/exercise_done.html", rows=[], **common)
    question = questions[done]
    if given is None:
        return ctx.render("pages/exercise.html", question=question, feedback=None, **common)
    graded = exercises.grade(question, given, pair)
    feedback = {
        "verdict": graded.verdict,
        "given": _shown(question, given),
        "expected": _expected(question, graded.expected),
        "next_url": _next(round_, graded.verdict).url(),
    }
    return ctx.render("pages/exercise.html", question=question, feedback=feedback, **common)


def _next(round_: Round, verdict: Verdict) -> Round:
    return Round(
        round_.topic,
        round_.activity,
        round_.pair,
        round_.seed,
        round_.done + 1,
        round_.correct + (verdict != Verdict.WRONG),
    )


def _shown(question: Question, given: str) -> str:
    """What the learner answered, as text."""
    if not question.options:
        return given
    word = next((w for w in question.options if w.key == given), None)
    if word is None:
        return ""
    return word.meaning if question.activity == Activity.READ else word.term


def _expected(question: Question, term: str) -> str:
    return question.answer.meaning if question.activity == Activity.READ else term


@router.post("/exercises/{name}/{activity}")
def answer_exercise(
    request: Request,
    ctx: CtxDep,
    name: str,
    activity: Activity,
    base: Annotated[str, Form(alias="from")],
    to: Annotated[str, Form()],
    seed: Annotated[int, Form(ge=0, le=MAX_SEED)],
    done: Annotated[int, Form(ge=0)] = 0,
    ok: Annotated[int, Form(ge=0)] = 0,
    typed: Annotated[str, Form(max_length=256)] = "",
    choice: Annotated[str, Form(max_length=64)] = "",
    pairs: Annotated[list[str] | None, Form()] = None,
):
    pair = _exact_pair(ctx, base, to)
    topics, topic = _topic(ctx, name)
    _activity(ctx, topic, activity)
    questions = exercises.make_round(topics, name, activity, pair, seed)
    round_ = Round(name, activity, pair, seed, done, min(ok, done))

    if activity == Activity.MATCH:
        chosen = (pairs or [])[: len(questions)]
        right = sum(
            key == question.answer.key for question, key in zip(questions, chosen, strict=False)
        )
        exercises.save_result(ctx.session, pair, name, activity, right, len(questions))
        ctx.session.commit()
        return clear_prefetched(redirect(round_.url(given=",".join(chosen))))

    if done >= len(questions):
        return redirect(round_.url())
    question = questions[done]
    given = typed if not question.options else choice
    graded = exercises.grade(question, given, pair)
    following = _next(round_, graded.verdict)
    if following.done == len(questions):
        exercises.save_result(ctx.session, pair, name, activity, following.correct, len(questions))
        ctx.session.commit()
    if "application/json" not in request.headers.get("accept", ""):
        return redirect(round_.url(given=given))
    return JSONResponse(
        {
            "verdict": str(graded.verdict),
            "verdict_label": ctx.t(f"study.verdict.{graded.verdict}"),
            "given": _shown(question, given),
            "expected": _expected(question, graded.expected),
            "next_url": following.url(),
        }
    )
