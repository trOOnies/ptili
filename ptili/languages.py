"""Language codes, and values stored per language.

A code may name a regional variant ("es-419"). A value stored for "es" is good for every
variant; one stored for "es-419" is only for that variant, or for plain "es" (a course that
teaches Spanish speakers accepts the words of any region).
"""

import re
from collections.abc import Iterable, Mapping

# A clue for the speakers of a language: "alto (persona o edificio)".
CLUE_RE = re.compile(r"\s*\([^)]*\)")


def base_language(code: str) -> str:
    """'es-419' -> 'es': regional variants share their language's rules."""
    return code.split("-", 1)[0]


def keys_for(codes: Iterable[str], lang: str) -> list[str]:
    """The stored codes that serve ``lang``: itself, its base language, or its variants."""
    codes = list(codes)
    for code in (lang, base_language(lang)):
        if code in codes:
            return [code]
    return [code for code in codes if base_language(code) == lang]


def pick(values: Mapping[str, str], lang: str) -> str:
    """The text for ``lang``, or ''. A text stored for "*" is for any language."""
    keys = keys_for(values, lang)
    return values[keys[0]] if keys else values.get("*", "")


def pick_all(values: Mapping[str, list[str]], lang: str) -> list[str]:
    """Every text for ``lang``, without repeats; the first one is the main one."""
    return list(dict.fromkeys(text for key in keys_for(values, lang) for text in values[key]))
