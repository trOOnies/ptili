"""Where to start a course: from the beginning, from a chosen unit, or by a placement test.

The test works with plain forms: each answer is posted and redirects to the next question.
It doesn't say which answers were right until the end.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException

from ptili.models import Placement, utcnow
from ptili.routes.pages import clear_prefetched, redirect
from ptili.routes.study import get_active
from ptili.services import placement as test
from ptili.services import start
from ptili.web import Ctx, CtxDep, require_username

router = APIRouter(dependencies=[Depends(require_username)])

# Instead of a unit: the learner knows the whole course.
WHOLE_COURSE = "all"


def _open_test(ctx: Ctx, slug: str):  # noqa: ANN202
    course, enrollment = get_active(ctx, slug)
    return course, enrollment, ctx.session.get(Placement, enrollment.id)


@router.get("/c/{slug}/start")
def start_page(ctx: CtxDep, slug: str):
    course, enrollment, placement = _open_test(ctx, slug)
    return ctx.render(
        "pages/start.html",
        course=course,
        placement=placement,
        limits=test,
        level=0,
        in_progress=start.is_started(ctx.session, enrollment),
    )


@router.post("/c/{slug}/start")
def save_start(ctx: CtxDep, slug: str, unit: Annotated[str, Form()]):
    """Start at a unit: everything before it becomes done."""
    course, enrollment, placement = _open_test(ctx, slug)
    keys = [u.key for u in course.units]
    if unit != WHOLE_COURSE and unit not in keys:
        raise HTTPException(404, ctx.t("error.unit_not_found"))
    level = len(keys) if unit == WHOLE_COURSE else keys.index(unit)
    missed = set()
    if placement is not None:
        missed = {a["item"] for a in placement.answers if not a["right"]}
        ctx.session.delete(placement)
    start.start_at(ctx.session, enrollment, level, utcnow(), missed)
    ctx.session.commit()
    return clear_prefetched(redirect(f"/c/{slug}?started={level}"))


@router.post("/c/{slug}/restart")
def restart_course(ctx: CtxDep, slug: str):
    _course, enrollment = get_active(ctx, slug)
    start.restart(ctx.session, enrollment)
    ctx.session.commit()
    return clear_prefetched(redirect(f"/c/{slug}?started=0"))


@router.post("/c/{slug}/placement")
def begin_test(ctx: CtxDep, slug: str):
    _course, enrollment = get_active(ctx, slug)
    test.begin(ctx.session, enrollment, utcnow())
    ctx.session.commit()
    return redirect(f"/c/{slug}/placement")


@router.get("/c/{slug}/placement")
def show_test(ctx: CtxDep, slug: str):
    course, enrollment, placement = _open_test(ctx, slug)
    if placement is None:
        return redirect(f"/c/{slug}/start")
    question = test.resume(ctx.session, enrollment, placement, utcnow())
    ctx.session.commit()
    if question is None:
        return ctx.render(
            "pages/placement_result.html",
            course=course,
            result=test.result(ctx.session, enrollment, placement),
        )
    return ctx.render(
        "pages/placement.html",
        course=course,
        question=question,
        number=len(placement.answers) + 1,
        limits=test,
    )


@router.post("/c/{slug}/placement/answer")
def answer_test(
    ctx: CtxDep,
    slug: str,
    number: Annotated[int, Form()],
    typed: Annotated[str | None, Form()] = None,
    choice: Annotated[int | None, Form()] = None,
):
    _course, enrollment, placement = _open_test(ctx, slug)
    # A form sent twice, or from an old page, doesn't answer the question that came next.
    if (
        placement is not None
        and placement.finished_at is None
        and number == len(placement.answers) + 1
    ):
        test.answer(ctx.session, enrollment, placement, utcnow(), typed=typed, choice=choice)
        ctx.session.commit()
    return redirect(f"/c/{slug}/placement")


@router.post("/c/{slug}/placement/finish")
def finish_test(ctx: CtxDep, slug: str):
    _course, _enrollment, placement = _open_test(ctx, slug)
    if placement is not None and placement.finished_at is None:
        test.finish(placement, utcnow())
        ctx.session.commit()
    return redirect(f"/c/{slug}/placement")
