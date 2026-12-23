"""Pydantic models describing the content files in ``content/``.

Layout::

    content/languages.yaml
    content/courses/<slug>/course.yaml
    content/courses/<slug>/units/<unit-key>.yaml      # sorted by file name
    content/courses/<slug>/lessons/<lesson-key>.md    # YAML front matter + Markdown
    content/shared/<name>/<unit-key>.yaml             # cards used by several courses
    content/exercises/<nn>-<topic>.yaml               # words and riddles, in every language
"""

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ptili.languages import CLUE_RE, base_language, keys_for, pick, pick_all
from ptili.services.drawings import DRAWINGS

KEY_RE = r"^[a-z0-9][a-z0-9-]*$"
# A language, optionally with a region (BCP 47): "es", "es-ES", "es-419".
LANG_RE = r"^[a-z]{2,3}(-([A-Z]{2}|[0-9]{3}))?$"
# The keys of the learner's own cards start with this.
CUSTOM_PREFIX = "custom-"
CEFR = Literal["A1", "A2", "B1", "B2", "C1", "C2"]


def slugify(text: str) -> str:
    """'Buongiorno!' -> 'buongiorno', 'il caffè' -> 'il-caffe'."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LanguageFile(_Strict):
    code: str = Field(pattern=LANG_RE)
    english_name: str
    native_name: str


class LanguagesFile(_Strict):
    languages: list[LanguageFile]


class CourseFile(_Strict):
    target: str = Field(description="Language being learned (code).")
    base: str = Field(description="Language the course is taught in (code).")
    title: str
    description: str = ""
    # Folder in content/shared with cards for this course's units, besides their own.
    shared: str | None = Field(default=None, pattern=KEY_RE)


def item_key(kind: str, term: str, reading: str, answer: str) -> str:
    """The key of an item that doesn't set one, or '' if it can't be made."""
    if kind == "cloze":
        slug = slugify(answer)
        return f"cloze-{slug}" if slug else ""
    # Terms in other scripts (你好) have no ASCII letters: use their reading (nǐ hǎo).
    return slugify(term) or slugify(reading)


class ItemFile(_Strict):
    key: str | None = Field(default=None, pattern=KEY_RE)
    kind: Literal["word", "phrase", "cloze"] = "word"
    term: str
    # How to read the term when its script isn't phonetic for learners: pinyin, kana and
    # romaji, romanized Korean. Shown with the term; not graded (use alternatives for that).
    reading: str = ""
    translations: list[str] = Field(min_length=1)
    alternatives: list[str] = []
    pos: str = ""
    gender: Literal["", "m", "f", "mf", "n"] = ""
    example: str = ""
    example_translation: str = ""
    notes: str = ""
    answer: str = ""

    @field_validator("translations", "alternatives")
    @classmethod
    def _no_blank(cls, values: list[str]) -> list[str]:
        values = [v.strip() for v in values]
        if any(not v for v in values):
            raise ValueError("entries must not be blank")
        return values

    @model_validator(mode="after")
    def _check_kind(self) -> "ItemFile":
        if self.kind == "cloze":
            if self.term.count("___") != 1:
                raise ValueError("a cloze term must contain exactly one '___' gap")
            if not self.answer:
                raise ValueError("a cloze item needs an 'answer'")
        elif self.answer:
            raise ValueError("'answer' is only used by cloze items")
        if not self.resolved_key:
            raise ValueError(f"can't make a key from {self.term!r}; set 'key' explicitly")
        return self

    @property
    def resolved_key(self) -> str:
        return self.key or item_key(self.kind, self.term, self.reading, self.answer)


class SharedCard(_Strict):
    """A card used in both directions: learning any of its languages from another one.

    In the file, each language is a field with its text, or a list of them with the main one
    first: ``{es: el jugo, en: juice}``.
    """

    kind: Literal["word", "cloze"] = "word"
    texts: dict[str, list[str]]
    answer: str = ""
    alternatives: list[str] = []
    pos: str = ""
    gender: Literal["", "m", "f", "mf", "n"] = ""
    readings: dict[str, str] = {}
    # A sentence in each language.
    example: dict[str, str] = {}
    # By the language being learned: they are written in the other one.
    notes: dict[str, str] = {}
    key: dict[str, str] = {}
    # The languages that can be learned with this card, if not all of them.
    learn: list[str] = []

    @model_validator(mode="before")
    @classmethod
    def _collect_texts(cls, data: object) -> object:
        if not isinstance(data, dict) or "texts" in data:
            return data
        rest, texts = {}, {}
        for name, value in data.items():
            if name not in cls.model_fields and re.match(LANG_RE, str(name)):
                texts[name] = value if isinstance(value, list) else [value]
            else:
                rest[name] = value
        return {**rest, "texts": texts}

    @model_validator(mode="after")
    def _check(self) -> "SharedCard":
        if len({base_language(code) for code in self.texts}) < 2:
            raise ValueError("a shared card needs at least two languages")
        if any(not values or not all(v.strip() for v in values) for values in self.texts.values()):
            raise ValueError("texts must not be blank")
        for field in ("readings", "example", "notes", "key", "learn"):
            for code in getattr(self, field):
                if not keys_for(self.texts, code) and not keys_for(self.texts, base_language(code)):
                    raise ValueError(f"{field}: the card has no text in {code!r}")
        gaps = [t for values in self.texts.values() for t in values if "___" in t]
        if self.kind == "cloze":
            if len(gaps) != 1 or gaps[0].count("___") != 1:
                raise ValueError("a cloze must have exactly one '___' gap, in one language")
            if not self.answer:
                raise ValueError("a cloze needs an 'answer'")
        elif self.answer or self.alternatives:
            raise ValueError("'answer' and 'alternatives' are only used by cloze cards")
        return self

    def teaches(self, target: str, base: str) -> bool:
        """Whether a course that teaches ``target`` in ``base`` uses this card."""
        if not (keys_for(self.texts, target) and keys_for(self.texts, base)):
            return False
        if self.kind == "cloze":  # only in the language with the gap
            return "___" in pick_all(self.texts, target)[0]
        return not self.learn or target in self.learn or base_language(target) in self.learn

    def key_for(self, target: str) -> str:
        term = CLUE_RE.sub("", pick_all(self.texts, target)[0])
        return pick(self.key, target) or item_key(
            self.kind, term, pick(self.readings, target), self.answer
        )


class SharedFile(_Strict):
    cards: list[SharedCard] = Field(min_length=1)


class UnitFile(_Strict):
    cefr: CEFR
    title: str
    description: str = ""
    # Besides the cards of the course's shared folder.
    items: list[ItemFile] = []

    @model_validator(mode="after")
    def _unique_keys(self) -> "UnitFile":
        seen: set[str] = set()
        for item in self.items:
            if item.resolved_key in seen:
                raise ValueError(f"duplicate item key {item.resolved_key!r}; set 'key' explicitly")
            seen.add(item.resolved_key)
        return self


class LessonFrontMatter(_Strict):
    title: str
    unit: str = Field(pattern=KEY_RE, description="Key of the unit the lesson belongs to.")
    summary: str = ""


def _split_reading(text: str) -> tuple[str, str]:
    """'苹果 / píngguǒ' -> ('苹果', 'píngguǒ')."""
    text, _, reading = text.partition(" / ")
    return text.strip(), reading.strip()


class ExerciseWord(_Strict):
    """A word with its picture and its text in every language that has a course.

    Each language is a field, like in shared cards. The main text may be followed by how to
    read it: ``{key: apple, pic: 🍎, en: apple, zh: 苹果 / píngguǒ, ...}``.
    """

    key: str = Field(pattern=KEY_RE)
    # An emoji or number, a "#rrggbb" color, "flag:<file>" or "drawing:<name>".
    pic: str = Field(min_length=1)
    texts: dict[str, list[str]]
    readings: dict[str, str] = {}

    @model_validator(mode="before")
    @classmethod
    def _collect_texts(cls, data: object) -> object:
        if not isinstance(data, dict) or "texts" in data:
            return data
        rest, texts, readings = {}, {}, {}
        for name, value in data.items():
            if name in cls.model_fields or not re.match(LANG_RE, str(name)):
                rest[name] = value
                continue
            values = value if isinstance(value, list) else [value]
            pairs = [_split_reading(str(v)) for v in values]
            texts[name] = [text for text, _ in pairs]
            if pairs and pairs[0][1]:
                readings[name] = pairs[0][1]
        return {**rest, "texts": texts, "readings": readings}

    @model_validator(mode="after")
    def _check(self) -> "ExerciseWord":
        if any(not values or not all(values) for values in self.texts.values()):
            raise ValueError("texts must not be blank")
        kind, _, name = self.pic.partition(":")
        if kind == "drawing" and name not in DRAWINGS:
            raise ValueError(f"unknown drawing {name!r}")
        return self


class ExerciseFile(_Strict):
    icon: str
    # In each interface language.
    title: dict[str, str]
    words: list[ExerciseWord] = Field(min_length=10)
    # Topics whose words could also belong here: not used as the odd one out.
    related: list[str] = []
    # One of these. Clues in emojis, by the word they lead to.
    riddles: dict[str, str] = {}
    # The two colors that make another one.
    mixes: dict[str, tuple[str, str]] = {}
    # Sums with the topic's words, which are numbers.
    sums: bool = False

    @model_validator(mode="after")
    def _check(self) -> "ExerciseFile":
        keys = [word.key for word in self.words]
        if len(set(keys)) != len(keys):
            raise ValueError("two words have the same key")
        used = {*self.riddles, *self.mixes, *(k for pair in self.mixes.values() for k in pair)}
        if unknown := sorted(used - set(keys)):
            raise ValueError(f"unknown words {unknown}")
        if [bool(self.riddles), bool(self.mixes), self.sums].count(True) != 1:
            raise ValueError("a topic needs riddles, mixes or sums")
        if self.sums and not all(word.pic.isdecimal() for word in self.words):
            raise ValueError("sums need a number as the picture of every word")
        return self
