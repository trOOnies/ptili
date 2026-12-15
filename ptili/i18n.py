"""Interface strings (not course content) in English and Spanish."""

import json
from functools import cache

from ptili.config import PACKAGE_DIR

LOCALES = ("en", "es")
DEFAULT_LOCALE = "en"


@cache
def _catalog(locale: str) -> dict[str, str]:
    return json.loads((PACKAGE_DIR / "locales" / f"{locale}.json").read_text(encoding="utf-8"))


def translate(locale: str, key: str, **params: object) -> str:
    text = _catalog(locale).get(key) or _catalog(DEFAULT_LOCALE).get(key) or key
    return text.format(**params) if params else text


def negotiate(accept_language: str | None) -> str:
    """Pick a supported locale from an Accept-Language header."""
    if not accept_language:
        return DEFAULT_LOCALE
    ranked: list[tuple[float, str]] = []
    for part in accept_language.split(","):
        lang, _, q = part.strip().partition(";q=")
        try:
            weight = float(q) if q else 1.0
        except ValueError:
            weight = 0.0
        ranked.append((weight, lang.split("-")[0].lower()))
    for _, lang in sorted(ranked, reverse=True):
        if lang in LOCALES:
            return lang
    return DEFAULT_LOCALE
