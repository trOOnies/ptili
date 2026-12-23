"""Answer checking for typed answers, and option building for multiple choice."""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

from ptili.services.srs import Rating

# Leading words that may be left out of an answer (articles, the English "to" of infinitives).
OPTIONAL_LEADING_WORDS: dict[str, tuple[str, ...]] = {
    "en": ("the", "a", "an", "to"),
    "es": ("el", "la", "los", "las", "un", "una", "unos", "unas"),
    "it": ("il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "l'", "un'"),
    "fr": ("le", "la", "les", "un", "une", "des", "l'"),
    "de": ("der", "die", "das", "ein", "eine"),
    "pt": ("o", "a", "os", "as", "um", "uma"),
}

# Written without spaces: spacing in answers (and their romanizations) is ignored.
NO_SPACES = frozenset({"zh", "ja"})

_PARENS = re.compile(r"\s*\([^)]*\)")
_PUNCT = re.compile(r"[^\w\s']", re.UNICODE)
_SPACES = re.compile(r"\s+")


class Verdict(StrEnum):
    CORRECT = "correct"
    CLOSE = "close"  # right word, wrong or missing accent, or a one-letter typo
    WRONG = "wrong"


@dataclass(frozen=True)
class Grade:
    verdict: Verdict
    rating: Rating
    # The accepted answer closest to what was typed (shown as the correction).
    expected: str


def base_language(code: str) -> str:
    """'es-419' -> 'es': regional variants share their language's rules."""
    return code.split("-", 1)[0]


def normalize(text: str, lang: str) -> str:
    """Lowercase, drop parentheses, punctuation and an optional leading article."""
    lang = base_language(lang)
    text = unicodedata.normalize("NFKC", text).casefold()
    text = text.replace("’", "'").replace("`", "'")
    text = _PARENS.sub("", text)
    text = _PUNCT.sub(" ", text)
    text = _SPACES.sub(" ", text).strip()
    for word in OPTIONAL_LEADING_WORDS.get(lang, ()):
        if word.endswith("'"):
            if text.startswith(word) and len(text) > len(word):
                text = text[len(word) :].lstrip()
                break
        elif text.startswith(word + " ") and len(text) > len(word) + 1:
            text = text[len(word) + 1 :]
            break
    if lang in NO_SPACES:
        text = text.replace(" ", "").replace("'", "")
    return text.strip("' ")


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize(
        "NFC", "".join(c for c in decomposed if not unicodedata.combining(c))
    )


def levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def grade_typed(answer: str, accepted: list[str], lang: str) -> Grade:
    """Compare a typed answer with the accepted answers (in language ``lang``)."""
    if not accepted:
        raise ValueError("no accepted answers")
    given = normalize(answer, lang)
    if not given:
        return Grade(Verdict.WRONG, Rating.AGAIN, accepted[0])

    for option in accepted:
        if given == normalize(option, lang):
            return Grade(Verdict.CORRECT, Rating.GOOD, option)

    given_plain = strip_accents(given)
    for option in accepted:
        if given_plain == strip_accents(normalize(option, lang)):
            return Grade(Verdict.CLOSE, Rating.HARD, option)

    for option in accepted:
        target = normalize(option, lang)
        # Allow one typo only in longer answers, where it can't turn into a different word.
        if len(target) >= 4 and levenshtein(given_plain, strip_accents(target)) == 1:
            return Grade(Verdict.CLOSE, Rating.HARD, option)

    return Grade(Verdict.WRONG, Rating.AGAIN, accepted[0])
