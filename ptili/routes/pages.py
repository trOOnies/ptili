"""Dashboard, course catalog, course and lesson pages, settings, exit."""

import multiprocessing
import os
import signal
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Form, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from ptili.i18n import DEFAULT_LOCALE, LOCALES
from ptili.models import Course, Enrollment, Lesson, LessonProgress, utcnow
from ptili.services import progress
from ptili.web import THEMES, CtxDep, get_course, get_enrollment, get_setting, set_setting

router = APIRouter()

NAME_MAX_LENGTH = 64


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _active_enrollments(ctx) -> list[Enrollment]:  # noqa: ANN001
    return list(
        ctx.session.scalars(
            select(Enrollment)
            .join(Course)
            .where(Enrollment.archived_at.is_(None))
            .order_by(Enrollment.enrolled_at)
        )
    )


@router.get("/")
def dashboard(ctx: CtxDep):
    now = utcnow()
    enrollments = _active_enrollments(ctx)
    courses = [progress.course_progress(ctx.session, e, now) for e in enrollments]
    return ctx.render(
        "pages/dashboard.html",
        courses=courses,
        name=get_setting(ctx.session, "name"),
        streak=progress.streak(ctx.session, [e.id for e in enrollments], now),
    )


@router.get("/courses")
def catalog(ctx: CtxDep):
    # Only the courses taught in the interface language.
    courses = ctx.session.scalars(
        select(Course).where(Course.base_lang == ctx.locale).order_by(Course.title)
    ).all()
    enrolled = {e.course_id for e in ctx.session.scalars(select(Enrollment)) if e.active}
    return ctx.render("pages/catalog.html", courses=courses, enrolled=enrolled)


@router.post("/courses/{slug}/enroll")
def enroll(ctx: CtxDep, slug: str):
    course = get_course(ctx, slug)
    enrollment = get_enrollment(ctx, course, active=False)
    if enrollment is None:
        ctx.session.add(Enrollment(course_id=course.id))
    else:
        enrollment.archived_at = None
    ctx.session.commit()
    return redirect(f"/c/{slug}")


@router.post("/courses/{slug}/unenroll")
def unenroll(ctx: CtxDep, slug: str):
    course = get_course(ctx, slug)
    enrollment = get_enrollment(ctx, course)
    if enrollment is not None:
        enrollment.archived_at = utcnow()
        ctx.session.commit()
    return redirect("/")


@router.get("/c/{slug}")
def course_page(ctx: CtxDep, slug: str):
    course = get_course(ctx, slug)
    enrollment = get_enrollment(ctx, course)
    if enrollment is None:
        return ctx.render("pages/course_preview.html", course=course)
    stats = progress.course_progress(ctx.session, enrollment, utcnow(), with_units=True)
    return ctx.render(
        "pages/course.html",
        course=course,
        stats=stats,
        done_lessons=progress.completed_lesson_ids(ctx.session, enrollment),
    )


def _lesson(ctx, course: Course, key: str) -> Lesson:  # noqa: ANN001
    lesson = ctx.session.scalar(
        select(Lesson).where(Lesson.course_id == course.id, Lesson.key == key)
    )
    if lesson is None:
        raise HTTPException(404, ctx.t("error.lesson_not_found"))
    return lesson


@router.get("/c/{slug}/lessons/{key}")
def lesson_page(ctx: CtxDep, slug: str, key: str):
    course = get_course(ctx, slug)
    lesson = _lesson(ctx, course, key)
    enrollment = get_enrollment(ctx, course)
    done = (
        enrollment is not None
        and ctx.session.get(LessonProgress, (enrollment.id, lesson.id)) is not None
    )
    lessons = ctx.session.scalars(
        select(Lesson)
        .where(Lesson.course_id == course.id)
        .order_by(Lesson.unit_id, Lesson.position)
    ).all()
    ordered = sorted(lessons, key=lambda les: (les.unit.position, les.position))
    index = ordered.index(lesson)
    return ctx.render(
        "pages/lesson.html",
        course=course,
        lesson=lesson,
        enrolled=enrollment is not None,
        done=done,
        previous=ordered[index - 1] if index > 0 else None,
        next=ordered[index + 1] if index + 1 < len(ordered) else None,
    )


@router.post("/c/{slug}/lessons/{key}/complete")
def complete_lesson(ctx: CtxDep, slug: str, key: str, done: Annotated[bool, Form()] = True):
    course = get_course(ctx, slug)
    lesson = _lesson(ctx, course, key)
    enrollment = get_enrollment(ctx, course)
    if enrollment is None:
        raise HTTPException(409, ctx.t("error.not_enrolled"))
    row = ctx.session.get(LessonProgress, (enrollment.id, lesson.id))
    if done and row is None:
        ctx.session.add(LessonProgress(enrollment_id=enrollment.id, lesson_id=lesson.id))
    elif not done and row is not None:
        ctx.session.delete(row)
    ctx.session.commit()
    return redirect(f"/c/{slug}/lessons/{key}")


@router.get("/settings")
def settings_page(ctx: CtxDep, saved: bool = False):
    return ctx.render(
        "pages/settings.html",
        enrollments=_active_enrollments(ctx),
        other_locales=[code for code in LOCALES if code != DEFAULT_LOCALE],
        default_locale=DEFAULT_LOCALE,
        themes=THEMES,
        stored_locale=get_setting(ctx.session, "ui_locale"),
        name=get_setting(ctx.session, "name") or "",
        name_max_length=NAME_MAX_LENGTH,
        saved=saved,
    )


@router.post("/settings")
def save_settings(
    ctx: CtxDep,
    ui_locale: Annotated[str, Form()],
    theme: Annotated[str, Form()],
    name: Annotated[str, Form(max_length=NAME_MAX_LENGTH)] = "",
    ui_locale_other: Annotated[str, Form()] = "",
):
    # "other" means the language picked in the dropdown.
    if ui_locale == "other":
        ui_locale = ui_locale_other
    if ui_locale not in (*LOCALES, "auto") or theme not in THEMES:
        raise HTTPException(422, ctx.t("error.invalid_setting"))
    set_setting(ctx.session, "ui_locale", None if ui_locale == "auto" else ui_locale)
    set_setting(ctx.session, "theme", None if theme == "system" else theme)
    set_setting(ctx.session, "name", name.strip() or None)
    ctx.session.commit()
    return redirect("/settings?saved=1")


@router.post("/settings/courses/{slug}")
def save_course_settings(ctx: CtxDep, slug: str, new_per_day: Annotated[int, Form(ge=0, le=100)]):
    course = get_course(ctx, slug)
    enrollment = get_enrollment(ctx, course)
    if enrollment is None:
        raise HTTPException(409, ctx.t("error.not_enrolled"))
    enrollment.new_per_day = new_per_day
    ctx.session.commit()
    return redirect("/settings?saved=1")


def shutdown_server() -> None:
    """Stop the uvicorn server this app runs in.

    With ``--reload`` the app runs in a child process of the reloader, so the reloader is
    the one to stop; otherwise uvicorn handles SIGINT in this process.
    """
    parent = multiprocessing.parent_process()
    os.kill(parent.pid if parent is not None else os.getpid(), signal.SIGINT)


@router.post("/exit")
def exit_app(ctx: CtxDep, background: BackgroundTasks):
    # Runs after the goodbye page has been sent.
    background.add_task(shutdown_server)
    return ctx.render("pages/exit.html")
