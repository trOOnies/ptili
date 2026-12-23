"""The learner's own flashcards: words marked as custom, placed in every course they fit."""

import re
import unicodedata
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ptili.content.schema import CUSTOM_PREFIX
from ptili.languages import keys_for
from ptili.models import Course, Item, Word
from ptili.services.grading import normalize

MAX_TEXTS = 10  # accepted answers per side
MAX_TEXT = 200
MAX_READING = 200
MAX_LONG_TEXT = 500  # examples and notes


@dataclass
class CardForm:
    """What the learner writes, seen from one course. Sides have an accepted text per line."""

    term: str = ""
    translation: str = ""
    reading: str = ""
    example: str = ""
    example_translation: str = ""
    notes: str = ""

    @classmethod
    def of(cls, item: Item) -> "CardForm":
        return cls(
            term="\n".join(item.terms),
            translation="\n".join(item.translations),
            reading=item.reading,
            example=item.example,
            example_translation=item.example_translation,
            notes=item.notes,
        )


@dataclass
class Checked:
    """A form's clean values, with the errors ({field: message key}) and any duplicate."""

    terms: list[str]
    translations: list[str]
    extra: dict[str, str]
    errors: dict[str, str] = field(default_factory=dict)
    duplicate: Item | None = None

    @property
    def ok(self) -> bool:
        return not self.errors and self.duplicate is None


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def _lines(text: str) -> list[str]:
    return list(dict.fromkeys(line for raw in text.splitlines() if (line := _clean(raw))))


def _duplicate(
    session: Session, course: Course, terms: list[str], translations: list[str], word_id: int | None
) -> Item | None:
    """An item of the course that already asks for this pair of texts."""

    def forms(texts: list[str], lang: str) -> set[str]:
        return {normalize(text, lang) or text.casefold() for text in texts}

    term = forms(terms[:1], course.target_lang)
    translation = forms(translations[:1], course.base_lang)
    for item in session.scalars(select(Item).where(Item.course_id == course.id)):
        if (
            item.word_id != word_id
            and item.kind != "cloze"
            and term <= forms(item.terms, course.target_lang)
            and translation <= forms(item.translations, course.base_lang)
        ):
            return item
    return None


def check(session: Session, course: Course, form: CardForm, word: Word | None = None) -> Checked:
    checked = Checked(
        terms=_lines(form.term),
        translations=_lines(form.translation),
        extra={
            name: _clean(getattr(form, name))
            for name in ("reading", "example", "example_translation", "notes")
        },
    )
    for name, texts in (("term", checked.terms), ("translation", checked.translations)):
        if not texts:
            checked.errors[name] = "required"
        elif len(texts) > MAX_TEXTS:
            checked.errors[name] = "too_many"
        elif max(map(len, texts)) > MAX_TEXT:
            checked.errors[name] = "too_long"
    for name, text in checked.extra.items():
        if len(text) > (MAX_READING if name == "reading" else MAX_LONG_TEXT):
            checked.errors[name] = "too_long"
    if not checked.errors:
        checked.duplicate = _duplicate(
            session, course, checked.terms, checked.translations, word.id if word else None
        )
    return checked


def save(session: Session, course: Course, checked: Checked, word: Word | None = None) -> Word:
    """Create a custom word, or change one, from a course's point of view."""
    if word is None:
        word = Word(source=Word.CUSTOM, kind="word", texts={}, readings={}, examples={})
        session.add(word)

    def key(lang: str) -> str:
        # A word made in a Spanish (Spain) course may be edited from one that teaches in "es".
        return next(iter(keys_for(word.texts, lang)), lang)

    target, base = key(course.target_lang), key(course.base_lang)

    def by_lang(old: dict, new: dict[str, str]) -> dict[str, str]:
        return {lang: text for lang, text in {**old, **new}.items() if text}

    extra = checked.extra
    word.texts = {**word.texts, target: checked.terms, base: checked.translations}
    word.readings = by_lang(word.readings, {target: extra["reading"]})
    word.examples = by_lang(
        word.examples, {target: extra["example"], base: extra["example_translation"]}
    )
    word.notes = {"*": extra["notes"]} if extra["notes"] else {}
    session.flush()
    place_custom_words(session, [word])
    return word


def place_custom_words(session: Session, words: list[Word] | None = None) -> None:
    """Put custom words in every course for their languages, in either direction."""
    if words is None:
        words = list(session.scalars(select(Word).where(Word.source == Word.CUSTOM)))
    if not words:
        return
    placed = {tuple(row) for row in session.execute(select(Item.word_id, Item.course_id))}
    for course in session.scalars(select(Course)).all():
        for word in words:
            terms = keys_for(word.texts, course.target_lang)
            translations = keys_for(word.texts, course.base_lang)
            if (word.id, course.id) in placed or not terms or not translations:
                continue
            # The other direction may already have this card.
            if _duplicate(
                session, course, word.texts[terms[0]], word.texts[translations[0]], word.id
            ):
                continue
            session.add(
                Item(
                    course_id=course.id,
                    word_id=word.id,
                    key=f"{CUSTOM_PREFIX}{word.id}",
                    position=word.id,
                )
            )
    session.flush()
