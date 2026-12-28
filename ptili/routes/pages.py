"""Welcome, dashboard, course catalog, course and lesson pages, settings, exit."""

import multiprocessing
import os
import signal
import tempfile
from datetime import date
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy import func, select

from ptili.backup import BACKUPS_KEPT, backup, database_path
from ptili.i18n import DEFAULT_LOCALE, LOCALES
from ptili.models import Course, Enrollment, Lesson, LessonProgress, Unit, utcnow
from ptili.services import progress
from ptili.services.character import GROUPS, PARTS, Character, CharacterForm, shade
from ptili.services.overview import ACCURACY_DAYS, overview
from ptili.web import (
    THEMES,
    USERNAME_KEY,
    USERNAME_MAX_LENGTH,
    USERNAME_PATTERN,
    CtxDep,
    clean_username,
    get_course,
    get_enrollment,
    get_setting,
    require_username,
    set_setting,
)

# Pages that need a username; the welcome page and exit work without one.
router = APIRouter(dependencies=[Depends(require_username)])
setup_router = APIRouter()

CHARACTER_KEY = "character"
USERNAME_FIELD = {"max_length": USERNAME_MAX_LENGTH, "pattern": USERNAME_PATTERN}


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def clear_prefetched(response: Response) -> Response:
    """Drop the pages prefetched by the speculation rules: they show the old settings."""
    response.headers["Clear-Site-Data"] = '"prefetchCache", "prerenderCache"'
    return response


def active_enrollments(ctx) -> list[Enrollment]:  # noqa: ANN001
    return list(
        ctx.session.scalars(
            select(Enrollment)
            .join(Course)
            .where(Enrollment.archived_at.is_(None))
            .order_by(Enrollment.enrolled_at)
        )
    )


@setup_router.get("/welcome")
def welcome(ctx: CtxDep):
    if get_setting(ctx.session, USERNAME_KEY) is not None:
        return redirect("/")
    return ctx.render("pages/welcome.html", username="", username_field=USERNAME_FIELD)


@setup_router.post("/welcome")
def save_welcome(ctx: CtxDep, username: Annotated[str, Form()] = ""):
    if get_setting(ctx.session, USERNAME_KEY) is not None:
        return redirect("/")
    clean = clean_username(username)
    if clean is None:
        return ctx.render(
            "pages/welcome.html",
            status_code=422,
            username=username[:USERNAME_MAX_LENGTH],
            username_field=USERNAME_FIELD,
            username_error=True,
        )
    set_setting(ctx.session, USERNAME_KEY, clean)
    ctx.session.commit()
    return redirect("/")


def _back_url(ctx) -> str:  # noqa: ANN001
    """The page a form was sent from, if it is one of ours."""
    referrer = urlsplit(ctx.request.headers.get("referer", ""))
    if referrer.netloc != ctx.request.headers.get("host"):
        return "/"
    path = "/" + referrer.path.lstrip("/")
    return f"{path}?{referrer.query}" if referrer.query else path


@setup_router.post("/theme")
def save_theme(ctx: CtxDep, theme: Annotated[str, Form()]):
    """The header's theme button: theme.js sends it in the background, without JS it's a form."""
    if theme not in THEMES:
        raise HTTPException(422, ctx.t("error.invalid_setting"))
    set_setting(ctx.session, "theme", None if theme == "system" else theme)
    ctx.session.commit()
    if "text/html" in ctx.request.headers.get("accept", ""):
        return clear_prefetched(redirect(_back_url(ctx)))
    return clear_prefetched(Response(status_code=204))


@router.get("/")
def dashboard(ctx: CtxDep):
    now = utcnow()
    enrollments = active_enrollments(ctx)
    courses = [progress.course_progress(ctx.session, e, now) for e in enrollments]
    return ctx.render(
        "pages/dashboard.html",
        courses=courses,
        accuracy_days=ACCURACY_DAYS,
        overall=overview(ctx.session, courses, now) if courses else None,
        name=get_setting(ctx.session, USERNAME_KEY),
        character=Character.load(get_setting(ctx.session, CHARACTER_KEY)),
        streak=progress.streak(ctx.session, [e.id for e in enrollments], now),
    )


@router.get("/character")
def character_page(ctx: CtxDep, saved: bool = False):
    return ctx.render(
        "pages/character.html",
        character=Character.load(get_setting(ctx.session, CHARACTER_KEY)),
        parts=PARTS,
        groups=GROUPS,
        shade=shade,
        saved=saved,
    )


@router.post("/character")
def save_character(ctx: CtxDep, form: Annotated[CharacterForm, Form()]):
    set_setting(ctx.session, CHARACTER_KEY, Character(form.model_dump()).dump())
    ctx.session.commit()
    return clear_prefetched(redirect("/character?saved=1"))


@router.get("/courses")
def catalog(ctx: CtxDep):
    # Only the courses taught in the interface language, by the name shown on each tile.
    courses = sorted(
        ctx.session.scalars(select(Course).where(Course.base_lang == ctx.locale)),
        key=lambda course: ctx.t(f"lang.{course.target_lang}").casefold(),
    )
    enrolled = {e.course_id for e in ctx.session.scalars(select(Enrollment)) if e.active}
    # CEFR levels sort alphabetically: A1 < A2 < B1...
    levels = select(Unit.course_id, func.max(Unit.cefr)).group_by(Unit.course_id)
    max_levels = {course_id: level for course_id, level in ctx.session.execute(levels)}
    return ctx.render(
        "pages/catalog.html", courses=courses, enrolled=enrolled, max_levels=max_levels
    )


@router.post("/courses/{slug}/enroll")
def enroll(ctx: CtxDep, slug: str):
    course = get_course(ctx, slug)
    enrollment = get_enrollment(ctx, course, active=False)
    if enrollment is None:
        ctx.session.add(Enrollment(course_id=course.id))
        ctx.session.commit()
        return redirect(f"/c/{slug}/start")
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
def course_page(ctx: CtxDep, slug: str, started: int | None = None):
    """``started``: the learner just chose to start after that many units."""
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
        started=started,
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


def _settings(ctx, *, saved: bool = False, username: str | None = None, status_code: int = 200):  # noqa: ANN001, ANN202
    """The settings page; ``username`` is a rejected value to show with an error."""
    stored = get_setting(ctx.session, USERNAME_KEY) or ""
    return ctx.render(
        "pages/settings.html",
        status_code=status_code,
        enrollments=active_enrollments(ctx),
        other_locales=[code for code in LOCALES if code != DEFAULT_LOCALE],
        default_locale=DEFAULT_LOCALE,
        stored_locale=get_setting(ctx.session, "ui_locale"),
        username=stored if username is None else username,
        saved_username=stored,
        username_field=USERNAME_FIELD,
        username_error=username is not None,
        saved=saved,
        backups_kept=BACKUPS_KEPT,
    )


@router.get("/settings")
def settings_page(ctx: CtxDep, saved: bool = False):
    return _settings(ctx, saved=saved)


@router.post("/settings")
def save_settings(
    ctx: CtxDep,
    ui_locale: Annotated[str, Form()],
    username: Annotated[str, Form()] = "",
    ui_locale_other: Annotated[str, Form()] = "",
):
    # "other" means the language picked in the dropdown.
    if ui_locale == "other":
        ui_locale = ui_locale_other
    if ui_locale not in (*LOCALES, "auto"):
        raise HTTPException(422, ctx.t("error.invalid_setting"))
    clean = clean_username(username)
    if clean is None:
        return _settings(ctx, username=username[:USERNAME_MAX_LENGTH], status_code=422)
    set_setting(ctx.session, "ui_locale", None if ui_locale == "auto" else ui_locale)
    set_setting(ctx.session, USERNAME_KEY, clean)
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


@router.get("/settings/backup")
def download_backup(background: BackgroundTasks) -> FileResponse:
    """The whole database in one file, a consistent copy taken right now. To go back to it:
    close ptili and put it in place of data/ptili.db."""
    path = database_path()
    if path is None:
        raise HTTPException(404, "There is no database file to back up")
    fd, name = tempfile.mkstemp(prefix="ptili-backup-", suffix=".db")
    os.close(fd)
    try:
        backup(path, Path(name))
    except BaseException:
        os.unlink(name)
        raise
    background.add_task(os.unlink, name)  # once it has been sent
    return FileResponse(
        name,
        media_type="application/vnd.sqlite3",
        filename=f"ptili-{date.today().isoformat()}.db",
        headers={"Cache-Control": "no-store"},
    )


def shutdown_server() -> None:
    """Stop the uvicorn server this app runs in.

    With ``--reload`` the app runs in a child process of the reloader, so the reloader is
    the one to stop; otherwise uvicorn handles SIGINT in this process. ``ptili serve`` sets
    ``app.state.stop`` to use instead of this signal.
    """
    parent = multiprocessing.parent_process()
    os.kill(parent.pid if parent is not None else os.getpid(), signal.SIGINT)


@setup_router.post("/exit")
def exit_app(ctx: CtxDep, background: BackgroundTasks):
    # Runs after the goodbye page has been sent.
    background.add_task(getattr(ctx.request.app.state, "stop", None) or shutdown_server)
    return ctx.render("pages/exit.html")
