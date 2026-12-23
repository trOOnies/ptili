"""Shared web helpers: templates, per-request context and rendering."""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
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
from ptili.services.drawings import DRAWINGS

THEMES = ("system", "light", "dark")

USERNAME_KEY = "username"
USERNAME_MAX_LENGTH = 32
# A letter, then letters, digits, "." "-" or "_" (any script: "José" and "Ана" are fine).
USERNAME_RE = re.compile(r"[^\W\d_][\w.\-]{1,31}")
# The same rule for the HTML pattern attribute (a JavaScript regex with the v flag).
USERNAME_PATTERN = r"\p{L}[\p{L}\p{N}_.\-]{1,31}"

templates = Jinja2Templates(directory=PACKAGE_DIR / "templates")


@cache
def static_url(path: str) -> str:
    """URL of a static file with a content hash, so it can be cached for a long time."""
    data = (PACKAGE_DIR / "static" / path).read_bytes()
    return f"/static/{path}?v={hashlib.sha256(data).hexdigest()[:10]}"


templates.env.globals["static_url"] = static_url
templates.env.globals["drawings"] = DRAWINGS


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


def clean_username(value: str) -> str | None:
    """The username to store, or None if ``value`` doesn't follow the rules."""
    value = unicodedata.normalize("NFC", value.strip())
    return value if USERNAME_RE.fullmatch(value) else None


class SetupRequired(Exception):
    """Raised before the app has a username: the welcome page asks for one."""


def require_username(session: Annotated[Session, Depends(get_session)]) -> None:
    if get_setting(session, USERNAME_KEY) is None:
        raise SetupRequired


@dataclass
class Ctx:
    request: Request
    session: Session
    locale: str
    theme: str

    def t(self, key: str, **params: object) -> str:
        return translate(self.locale, key, **params)

    def num(self, value: int) -> str:
        """1284 -> "1,284", with the locale's separator."""
        return f"{value:,}".replace(",", self.t("format.thousands"))

    def count(self, key: str, n: int, **params: object) -> str:
        """A string with a number in it (``{n}``), in singular (``<key>_one``) or plural."""
        return self.t(f"{key}_one" if n == 1 else key, n=self.num(n), **params)

    def fdate(self, day: date) -> str:
        return self.t("format.date", day=day.day, month=self.t(f"month.{day.month}"), year=day.year)

    def duration(self, seconds: int) -> str:
        """45 min, 3.5 h, 120 h."""
        minutes = round(seconds / 60)
        if minutes < 60:
            return f"{minutes} min"
        hours = minutes / 60
        if hours >= 10:
            return f"{self.num(round(hours))} h"
        return f"{hours:.1f} h".replace(".", self.t("format.decimal"))

    def render(self, template: str, status_code: int = 200, **context: object) -> HTMLResponse:
        languages = {lang.code: lang for lang in self.session.scalars(select(Language))}
        return templates.TemplateResponse(
            self.request,
            template,
            {
                "t": self.t,
                "num": self.num,
                "count": self.count,
                "fdate": self.fdate,
                "duration": self.duration,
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
