"""Shared web helpers: templates, per-request context and rendering."""

import hashlib
from dataclasses import dataclass
from functools import cache
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from ptili.config import PACKAGE_DIR
from ptili.db import get_session
from ptili.i18n import LOCALES, negotiate, translate
from ptili.models import Course, Enrollment, Language, Setting

THEMES = ("system", "light", "dark")

templates = Jinja2Templates(directory=PACKAGE_DIR / "templates")


@cache
def static_url(path: str) -> str:
    """URL of a static file with a content hash, so it can be cached for a long time."""
    data = (PACKAGE_DIR / "static" / path).read_bytes()
    return f"/static/{path}?v={hashlib.sha256(data).hexdigest()[:10]}"


templates.env.globals["static_url"] = static_url


def get_setting(session: Session, key: str) -> str | None:
    row = session.get(Setting, key)
    return row.value if row else None


def set_setting(session: Session, key: str, value: str | None) -> None:
    row = session.get(Setting, key)
    if value is None:
        if row is not None:
            session.delete(row)
    elif row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value


@dataclass
class Ctx:
    request: Request
    session: Session
    locale: str
    theme: str

    def t(self, key: str, **params: object) -> str:
        return translate(self.locale, key, **params)

    def render(self, template: str, status_code: int = 200, **context: object) -> HTMLResponse:
        languages = {lang.code: lang for lang in self.session.scalars(select(Language))}
        return templates.TemplateResponse(
            self.request,
            template,
            {
                "t": self.t,
                "locale": self.locale,
                "theme": self.theme,
                "nonce": getattr(self.request.state, "csp_nonce", ""),
                "languages": languages,
                **context,
            },
            status_code=status_code,
        )


def get_ctx(request: Request, session: Annotated[Session, Depends(get_session)]) -> Ctx:
    locale = get_setting(session, "ui_locale")
    if locale not in LOCALES:
        locale = negotiate(request.headers.get("accept-language"))
    theme = get_setting(session, "theme")
    if theme not in THEMES:
        theme = "system"
    return Ctx(request=request, session=session, locale=locale, theme=theme)


CtxDep = Annotated[Ctx, Depends(get_ctx)]


def get_course(ctx: Ctx, slug: str) -> Course:
    course = ctx.session.scalar(select(Course).where(Course.slug == slug))
    if course is None:
        raise HTTPException(404, ctx.t("error.course_not_found"))
    return course


def get_enrollment(ctx: Ctx, course: Course, *, active: bool = True) -> Enrollment | None:
    enrollment = ctx.session.scalar(select(Enrollment).where(Enrollment.course_id == course.id))
    if enrollment is not None and active and not enrollment.active:
        return None
    return enrollment
