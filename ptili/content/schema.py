"""Pydantic models describing the content files in ``content/``.

Layout::

    content/languages.yaml
    content/courses/<slug>/course.yaml
    content/courses/<slug>/units/<unit-key>.yaml      # sorted by file name
    content/courses/<slug>/lessons/<lesson-key>.md    # YAML front matter + Markdown
"""

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

KEY_RE = r"^[a-z0-9][a-z0-9-]*$"
CEFR = Literal["A1", "A2", "B1", "B2", "C1", "C2"]


def slugify(text: str) -> str:
    """'Buongiorno!' -> 'buongiorno', 'il caffè' -> 'il-caffe'."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LanguageFile(_Strict):
    # A language, optionally with a region (BCP 47): "es", "es-ES", "es-419".
    code: str = Field(pattern=r"^[a-z]{2,3}(-([A-Z]{2}|[0-9]{3}))?$")
    english_name: str
    native_name: str


class LanguagesFile(_Strict):
    languages: list[LanguageFile]


class CourseFile(_Strict):
    target: str = Field(description="Language being learned (code).")
    base: str = Field(description="Language the course is taught in (code).")
    title: str
    description: str = ""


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
        if self.key:
            return self.key
        if self.kind == "cloze":
            slug = slugify(self.answer)
            return f"cloze-{slug}" if slug else ""
        # Terms in other scripts (你好) have no ASCII letters: use their reading (nǐ hǎo).
        return slugify(self.term) or slugify(self.reading)


class UnitFile(_Strict):
    cefr: CEFR
    title: str
    description: str = ""
    items: list[ItemFile] = Field(min_length=1)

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
