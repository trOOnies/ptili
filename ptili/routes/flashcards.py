"""The Flashcards tab: start a session in any language, turn cards over, add your own."""

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException
from sqlalchemy import select

from ptili.languages import base_language
from ptili.models import Course, Enrollment, Item, Unit, utcnow
from ptili.routes.pages import active_enrollments, clear_prefetched, redirect
from ptili.routes.study import CUSTOM_UNIT
from ptili.services import custom, progress
from ptili.services.deck import (
    Show,
    build_deck,
    count_custom,
    current_unit,
    latest_enrollment,
)
from ptili.services.queue import Scope, Side
from ptili.web import Ctx, CtxDep, get_course, get_enrollment, require_username

router = APIRouter(dependencies=[Depends(require_username)])

ALL_UNITS = "all"
# Languages whose learners need a pronunciation guide.
WITH_READING = {"zh", "ja", "ko"}


def _form(
    term: Annotated[str, Form()] = "",
    translation: Annotated[str, Form()] = "",
    reading: Annotated[str, Form()] = "",
    example: Annotated[str, Form()] = "",
    example_translation: Annotated[str, Form()] = "",
    notes: Annotated[str, Form()] = "",
) -> custom.CardForm:
    return custom.CardForm(term, translation, reading, example, example_translation, notes)


def _choose(ctx: Ctx, enrollments: list[Enrollment], slug: str | None) -> Enrollment:
    if not slug:
        return latest_enrollment(ctx.session, enrollments)
    enrollment = next((e for e in enrollments if e.course.slug == slug), None)
    if enrollment is None:
        raise HTTPException(404, ctx.t("error.not_enrolled"))
    return enrollment


@router.get("/flashcards")
def flashcards(
    ctx: CtxDep,
    course: str | None = None,
    unit: str | None = None,
    show: Show = Show.ALL,
    side: str = Side.TERM,
    page: int = 1,
    done: str = "",
):
    enrollments = active_enrollments(ctx)
    if not enrollments:
        return ctx.render("pages/flashcards.html", enrollments=[])
    enrollment = _choose(ctx, enrollments, course)

    chosen = None
    if unit and unit not in (ALL_UNITS, CUSTOM_UNIT):
        chosen = ctx.session.scalar(
            select(Unit).where(Unit.course_id == enrollment.course_id, Unit.key == unit)
        )
        if chosen is None:
            raise HTTPException(404, ctx.t("error.unit_not_found"))
    elif not unit:
        chosen = current_unit(ctx.session, enrollment)
    unit_key = chosen.key if chosen else unit
    front = Side(side) if side in list(Side) else Side.TERM
    scope = Scope(unit_id=chosen.id if chosen else None, custom=unit_key == CUSTOM_UNIT, side=front)
    query = {
        "course": enrollment.course.slug,
        "unit": unit_key,
        "show": str(show),
        "side": str(front),
    }
    return ctx.render(
        "pages/flashcards.html",
        enrollments=enrollments,
        course=enrollment.course,
        stats=progress.course_progress(ctx.session, enrollment, utcnow()),
        unit=chosen,
        unit_key=unit_key,
        custom_count=count_custom(ctx.session, enrollment),
        show=show,
        shows=list(Show),
        side=front,
        sides=list(Side),
        done=done if done in ("added", "saved", "deleted") else "",
        deck=build_deck(ctx.session, enrollment, scope, show, page),
        page_url=lambda n: f"/flashcards?{urlencode({**query, 'page': n})}",
    )


def _form_page(
    ctx: Ctx,
    course: Course,
    form: custom.CardForm,
    item: Item | None = None,
    checked: custom.Checked | None = None,
):  # noqa: ANN202
    return ctx.render(
        "pages/flashcard_form.html",
        status_code=422 if checked else 200,
        enrollments=active_enrollments(ctx),
        course=course,
        form=form,
        item=item,
        errors=checked.errors if checked else {},
        duplicate=checked.duplicate if checked else None,
        with_reading=base_language(course.target_lang) in WITH_READING,
        limits=custom,
    )


def _done(course: Course, what: str):  # noqa: ANN202
    query = urlencode({"course": course.slug, "unit": CUSTOM_UNIT, "done": what})
    return clear_prefetched(redirect(f"/flashcards?{query}"))


@router.get("/flashcards/new")
def new_card(ctx: CtxDep, course: str | None = None):
    enrollments = active_enrollments(ctx)
    if not enrollments:
        return redirect("/flashcards")
    return _form_page(ctx, _choose(ctx, enrollments, course).course, custom.CardForm())


@router.post("/flashcards/new")
def add_card(
    ctx: CtxDep, course: Annotated[str, Form()], form: Annotated[custom.CardForm, Depends(_form)]
):
    # A card needs a course for its languages.
    chosen = get_course(ctx, course)
    if get_enrollment(ctx, chosen) is None:
        raise HTTPException(409, ctx.t("error.not_enrolled"))
    checked = custom.check(ctx.session, chosen, form)
    if not checked.ok:
        return _form_page(ctx, chosen, form, checked=checked)
    custom.save(ctx.session, chosen, checked)
    ctx.session.commit()
    return _done(chosen, "added")


def _custom_item(ctx: Ctx, item_id: int) -> Item:
    item = ctx.session.get(Item, item_id)
    if item is None or not item.custom:
        raise HTTPException(404, ctx.t("error.card_not_found"))
    return item


@router.get("/flashcards/{item_id}/edit")
def edit_card(ctx: CtxDep, item_id: int):
    item = _custom_item(ctx, item_id)
    return _form_page(ctx, item.course, custom.CardForm.of(item), item)


@router.post("/flashcards/{item_id}/edit")
def save_card(ctx: CtxDep, item_id: int, form: Annotated[custom.CardForm, Depends(_form)]):
    item = _custom_item(ctx, item_id)
    checked = custom.check(ctx.session, item.course, form, item.word)
    if not checked.ok:
        return _form_page(ctx, item.course, form, item, checked)
    custom.save(ctx.session, item.course, checked, item.word)
    ctx.session.commit()
    return _done(item.course, "saved")


@router.post("/flashcards/{item_id}/delete")
def delete_card(ctx: CtxDep, item_id: int):
    item = _custom_item(ctx, item_id)
    course = item.course
    ctx.session.delete(item.word)  # with its place and progress in every course
    ctx.session.commit()
    return _done(course, "deleted")
