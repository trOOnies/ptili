"""Study sessions: show the next card, take an answer, show feedback.

Everything works with plain forms and redirects. With JS, ``study.js`` posts answers with
``Accept: application/json`` and shows the feedback in place.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import select

from ptili.config import get_settings
from ptili.models import Course, ReviewLog, Unit, utcnow
from ptili.services import queue
from ptili.services.grading import Verdict, grade_typed
from ptili.services.study import (
    Feedback,
    Mode,
    StudyError,
    build_question,
    get_card,
    submit_answer,
)
from ptili.web import Ctx, CtxDep, get_course, get_enrollment, require_username

# The "unit" of the learner's own cards.
CUSTOM_UNIT = "custom"

router = APIRouter(dependencies=[Depends(require_username)])


@dataclass
class SessionParams:
    """Study session state, carried in the URL so every page is bookmark- and reload-safe."""

    mode: Mode
    unit: str | None
    focus: str | None
    started: int  # epoch seconds
    done: int
    correct: int
    side: queue.Side = queue.Side.MIXED

    def query(self, **changes: object) -> str:
        data = {
            "mode": str(self.mode),
            "unit": self.unit,
            "focus": self.focus,
            "side": str(self.side),
            "s": self.started,
            "done": self.done,
            "ok": self.correct,
        }
        data.update(changes)
        return urlencode({k: v for k, v in data.items() if v not in (None, "")})


def _params(
    mode: str | None,
    unit: str | None,
    focus: str | None,
    side: str,
    s: int | None,
    done: int,
    ok: int,
) -> SessionParams:
    try:
        parsed_mode = Mode(mode or (Mode.TYPED if focus == "weak" else Mode.FLIP))
    except ValueError:
        parsed_mode = Mode.FLIP
    return SessionParams(
        mode=parsed_mode,
        unit=unit or None,
        focus=focus if focus == "weak" else None,
        started=s if s else int(utcnow().timestamp()),
        done=max(0, done),
        correct=max(0, min(ok, done)),
        side=queue.Side(side) if side in list(queue.Side) else queue.Side.MIXED,
    )


def _scope(ctx: Ctx, course: Course, params: SessionParams) -> tuple[queue.Scope, Unit | None]:
    unit = None
    custom = params.unit == CUSTOM_UNIT
    if params.unit and not custom:
        unit = ctx.session.scalar(
            select(Unit).where(Unit.course_id == course.id, Unit.key == params.unit)
        )
        if unit is None:
            raise HTTPException(404, ctx.t("error.unit_not_found"))
    scope = queue.Scope(
        unit_id=unit.id if unit else None,
        custom=custom,
        side=params.side,
        focus=params.focus,
        since=datetime.fromtimestamp(params.started, UTC),
    )
    return scope, unit


def get_active(ctx: Ctx, slug: str):  # noqa: ANN202
    """The course and the learner's enrollment in it."""
    course = get_course(ctx, slug)
    enrollment = get_enrollment(ctx, course)
    if enrollment is None:
        raise HTTPException(409, ctx.t("error.not_enrolled"))
    return course, enrollment


@router.get("/c/{slug}/study")
def study(
    ctx: CtxDep,
    slug: str,
    mode: str | None = None,
    unit: str | None = None,
    focus: str | None = None,
    side: str = "mixed",
    s: int | None = None,
    done: Annotated[int, Query(ge=0)] = 0,
    ok: Annotated[int, Query(ge=0)] = 0,
):
    course, enrollment = get_active(ctx, slug)
    params = _params(mode, unit, focus, side, s, done, ok)
    scope, unit_row = _scope(ctx, course, params)
    session_size = get_settings().session_size
    common = {
        "course": course,
        "params": params,
        "unit": unit_row,
        "session_size": session_size,
    }

    if params.done >= session_size:
        return ctx.render("pages/study_done.html", finished=True, **common)
    card = queue.next_card(ctx.session, enrollment, utcnow(), scope)
    ctx.session.commit()
    if card is None:
        return ctx.render("pages/study_done.html", finished=False, **common)
    question = build_question(ctx.session, course, card, params.mode)
    return ctx.render("pages/study.html", question=question, **common)


def _feedback_json(ctx: Ctx, feedback: Feedback, next_url: str) -> JSONResponse:
    item = feedback.question.item
    return JSONResponse(
        {
            "verdict": str(feedback.verdict),
            "verdict_label": ctx.t(f"study.verdict.{feedback.verdict}"),
            "given": feedback.given,
            "expected": feedback.expected,
            "answer": feedback.question.answer,
            "answer_lang": feedback.question.answer_lang,
            "example": item.example,
            "example_translation": item.example_translation,
            "notes": item.notes,
            "next_url": next_url,
        }
    )


@router.post("/c/{slug}/study")
def answer(
    request: Request,
    ctx: CtxDep,
    slug: str,
    card_id: Annotated[int, Form()],
    mode: Annotated[str, Form()],
    s: Annotated[int, Form()],
    done: Annotated[int, Form(ge=0)] = 0,
    ok: Annotated[int, Form(ge=0)] = 0,
    unit: Annotated[str | None, Form()] = None,
    focus: Annotated[str | None, Form()] = None,
    side: Annotated[str, Form()] = "mixed",
    rating: Annotated[int | None, Form()] = None,
    typed: Annotated[str | None, Form()] = None,
    choice: Annotated[int | None, Form()] = None,
    duration_ms: Annotated[int | None, Form(ge=0)] = None,
):
    course, enrollment = get_active(ctx, slug)
    params = _params(mode, unit, focus, side, s, done, ok)
    try:
        card = get_card(ctx.session, enrollment, card_id)
        feedback = submit_answer(
            ctx.session,
            enrollment,
            card,
            params.mode,
            now=utcnow(),
            rating=rating,
            typed=typed,
            choice=choice,
            duration_ms=min(duration_ms, 3_600_000) if duration_ms else None,
            side=params.side,
        )
    except StudyError as exc:
        raise HTTPException(422, str(exc)) from exc

    params.done += 1
    params.correct += feedback.verdict != Verdict.WRONG
    next_url = f"/c/{slug}/study?{params.query()}"

    if "application/json" in request.headers.get("accept", ""):
        return _feedback_json(ctx, feedback, next_url)
    if params.mode == Mode.FLIP:
        return RedirectResponse(next_url, status_code=303)
    return RedirectResponse(
        f"/c/{slug}/study/review/{feedback.log_id}?{params.query()}", status_code=303
    )


@router.get("/c/{slug}/study/review/{log_id}")
def review_feedback(
    ctx: CtxDep,
    slug: str,
    log_id: int,
    mode: str = "flip",
    unit: str | None = None,
    focus: str | None = None,
    side: str = "mixed",
    s: int | None = None,
    done: Annotated[int, Query(ge=0)] = 0,
    ok: Annotated[int, Query(ge=0)] = 0,
):
    """Feedback page for an answered question (the no-JS path)."""
    course, enrollment = get_active(ctx, slug)
    log = ctx.session.get(ReviewLog, log_id)
    if log is None or log.enrollment_id != enrollment.id:
        raise HTTPException(404)
    params = _params(mode, unit, focus, side, s, done, ok)
    card = get_card(ctx.session, enrollment, log.card_id)
    question = build_question(ctx.session, course, card, Mode(log.mode))
    if log.mode == Mode.TYPED:
        grade = grade_typed(log.answer, question.accepted, question.answer_lang)
        verdict, expected = grade.verdict, grade.expected
    else:
        verdict = Verdict.CORRECT if log.correct else Verdict.WRONG
        expected = question.answer
    return ctx.render(
        "pages/study_feedback.html",
        course=course,
        params=params,
        question=question,
        verdict=verdict,
        given=log.answer,
        expected=expected,
        next_url=f"/c/{slug}/study?{params.query()}",
        session_size=get_settings().session_size,
    )
