"""Load content files into the database.

Loading is idempotent: rows are matched by their stable ``key`` and updated in place, so
learner progress (cards, lesson completion) survives edits to the content. Units, items and
lessons whose files or entries were removed are deleted, together with their progress.

The text of a card is stored once, as a word, even when several courses use it. The words
the learner added are left alone.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from markdown_it import MarkdownIt
from sqlalchemy import select
from sqlalchemy.orm import Session

from ptili.content.schema import (
    CUSTOM_PREFIX,
    KEY_RE,
    CourseFile,
    ExerciseFile,
    ItemFile,
    LanguagesFile,
    LessonFrontMatter,
    SharedCard,
    SharedFile,
    UnitFile,
)
from ptili.i18n import LOCALES
from ptili.languages import base_language, keys_for, pick_all
from ptili.models import Course, Item, Language, Lesson, Unit, Word
from ptili.services.custom import place_custom_words

# The C parser is about ten times faster; PyYAML may be built without it.
_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

# Raw HTML in lessons is disabled: lesson Markdown can't inject markup or scripts.
_md = MarkdownIt("commonmark", {"html": False, "typographer": True}).enable(
    ["table", "strikethrough"]
)


class ContentError(Exception):
    pass


@dataclass
class ParsedLesson:
    key: str
    meta: LessonFrontMatter
    body_html: str


@dataclass
class ParsedWord:
    """The columns of a Word. Courses that share a card share this object."""

    data: dict
    key: str = ""  # set by the first course that uses it


@dataclass
class ParsedItem:
    unit: str
    word: ParsedWord


@dataclass
class ParsedCourse:
    slug: str
    course: CourseFile
    units: dict[str, UnitFile] = field(default_factory=dict)  # file order
    items: dict[str, ParsedItem] = field(default_factory=dict)  # by key, in course order
    lessons: list[ParsedLesson] = field(default_factory=list)


@dataclass
class LoadReport:
    courses: int = 0
    units: int = 0
    items: int = 0
    words: int = 0
    lessons: int = 0
    removed: list[str] = field(default_factory=list)


def _read_yaml(path: Path) -> object:
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)
    except yaml.YAMLError as exc:
        raise ContentError(f"{path}: invalid YAML: {exc}") from exc


def _validate(model, data: object, path: Path):  # noqa: ANN001, ANN202
    try:
        return model.model_validate(data)
    except Exception as exc:  # pydantic.ValidationError
        raise ContentError(f"{path}: {exc}") from exc


def _split_front_matter(text: str, path: Path) -> tuple[object, str]:
    if not text.startswith("---\n"):
        raise ContentError(f"{path}: lesson must start with a '---' YAML front matter block")
    try:
        _, front, body = text.split("---\n", 2)
    except ValueError as exc:
        raise ContentError(f"{path}: unterminated front matter") from exc
    try:
        return yaml.load(front, Loader=_Loader), body
    except yaml.YAMLError as exc:
        raise ContentError(f"{path}: invalid YAML in front matter: {exc}") from exc


def parse_languages(content_root: Path) -> LanguagesFile:
    path = content_root / "languages.yaml"
    return _validate(LanguagesFile, _read_yaml(path), path)


def _course_word(item: ItemFile, course: CourseFile) -> ParsedWord:
    """A card written in a unit file, for one course."""
    cloze = item.kind == "cloze"

    def by_lang(target: str, base: str = "") -> dict[str, str]:
        return {k: v for k, v in ((course.target, target), (course.base, base)) if v}

    return ParsedWord(
        {
            "kind": "cloze" if cloze else "word",
            "texts": {
                course.target: [item.term] if cloze else [item.term, *item.alternatives],
                course.base: item.translations,
            },
            "readings": by_lang(item.reading),
            "pos": item.pos,
            "gender": item.gender,
            "examples": by_lang(item.example, item.example_translation),
            "notes": by_lang(item.notes),
            "answers": [item.answer, *item.alternatives] if cloze else [],
        }
    )


def _shared_word(card: SharedCard) -> ParsedWord:
    return ParsedWord(
        {
            "kind": card.kind,
            "texts": card.texts,
            "readings": card.readings,
            "pos": card.pos,
            "gender": card.gender,
            "examples": card.example,
            "notes": card.notes,
            "answers": [card.answer, *card.alternatives] if card.kind == "cloze" else [],
        }
    )


SharedCards = dict[str, dict[str, list[tuple[SharedCard, ParsedWord]]]]  # folder, unit


def parse_shared(content_root: Path, language_codes: set[str]) -> SharedCards:
    shared: SharedCards = {}
    for path in sorted((content_root / "shared").glob("*/*.yaml")):
        cards = _validate(SharedFile, _read_yaml(path), path).cards
        for card in cards:
            for code in card.texts:
                if not any(keys_for([code], lang) for lang in language_codes):
                    raise ContentError(f"{path}: unknown language {code!r}")
        units = shared.setdefault(path.parent.name, {})
        units[path.stem] = [(card, _shared_word(card)) for card in cards]
    return shared


def _add_items(parsed: ParsedCourse, shared: SharedCards, course_dir: Path) -> None:
    """Fill the course's items: each unit's shared cards, then its own."""
    course = parsed.course
    folder: dict = {}
    if course.shared:
        if course.shared not in shared:
            raise ContentError(f"{course_dir}: no cards in content/shared/{course.shared}")
        folder = shared[course.shared]

    def add(key: str, unit_key: str, word: ParsedWord) -> None:
        if not key:
            texts = next(iter(word.data["texts"].values()))
            raise ContentError(f"{course_dir}: can't make a key from {texts[0]!r}; set 'key'")
        if key.startswith(CUSTOM_PREFIX):
            raise ContentError(f"{course_dir}: item key {key!r} is reserved for custom cards")
        if key in parsed.items:
            raise ContentError(
                f"{course_dir}: item key {key!r} used in units "
                f"{parsed.items[key].unit!r} and {unit_key!r}"
            )
        word.key = word.key or f"{parsed.slug}:{key}"
        parsed.items[key] = ParsedItem(unit_key, word)

    for unit_key, cards in folder.items():
        used = [(c, w) for c, w in cards if c.teaches(course.target, course.base)]
        if used and unit_key not in parsed.units:
            raise ContentError(f"{course_dir}: shared cards for unknown unit {unit_key!r}")
    for unit_key, unit in parsed.units.items():
        for card, word in folder.get(unit_key, []):
            if card.teaches(course.target, course.base):
                add(card.key_for(course.target), unit_key, word)
        for item in unit.items:
            add(item.resolved_key, unit_key, _course_word(item, course))
        if not any(item.unit == unit_key for item in parsed.items.values()):
            raise ContentError(f"{course_dir}: unit {unit_key!r} has no items")


def _check_duplicates(courses: list[ParsedCourse]) -> None:
    """The same card written twice should be a shared card, whatever its direction."""
    seen: dict[frozenset, ParsedWord] = {}
    for parsed in courses:
        for item in parsed.items.values():
            word = item.word
            if word.data["kind"] == "cloze":
                continue
            sides = [(code, texts[0].casefold()) for code, texts in word.data["texts"].items()]
            for index, (code, text) in enumerate(sides):
                for other, other_text in sides[index + 1 :]:
                    if base_language(code) == base_language(other):
                        continue
                    pair = frozenset(
                        ((base_language(code), text), (base_language(other), other_text))
                    )
                    if seen.setdefault(pair, word) is not word:
                        raise ContentError(
                            f"duplicate card {text!r} / {other_text!r}: {seen[pair].key} and "
                            f"{word.key}; write it once, in content/shared"
                        )


def parse_course(
    course_dir: Path, language_codes: set[str], shared: SharedCards | None = None
) -> ParsedCourse:
    slug = course_dir.name
    if not re.match(KEY_RE, slug):
        raise ContentError(f"{course_dir}: invalid course folder name")
    course_path = course_dir / "course.yaml"
    course = _validate(CourseFile, _read_yaml(course_path), course_path)
    for code in (course.target, course.base):
        if code not in language_codes:
            raise ContentError(
                f"{course_path}: unknown language {code!r} (add it to languages.yaml)"
            )
    parsed = ParsedCourse(slug=slug, course=course)

    for path in sorted((course_dir / "units").glob("*.yaml")):
        if not re.match(KEY_RE, path.stem):
            raise ContentError(f"{path}: file name must be a lowercase key")
        parsed.units[path.stem] = _validate(UnitFile, _read_yaml(path), path)
    if not parsed.units:
        raise ContentError(f"{course_dir}: course has no units")

    _add_items(parsed, shared or {}, course_dir)

    for path in sorted((course_dir / "lessons").glob("*.md")):
        if not re.match(KEY_RE, path.stem):
            raise ContentError(f"{path}: file name must be a lowercase key")
        front, body = _split_front_matter(path.read_text(encoding="utf-8"), path)
        meta = _validate(LessonFrontMatter, front, path)
        if meta.unit not in parsed.units:
            raise ContentError(f"{path}: unknown unit {meta.unit!r}")
        parsed.lessons.append(ParsedLesson(key=path.stem, meta=meta, body_html=_md.render(body)))
    return parsed


def parse_all(content_root: Path) -> tuple[LanguagesFile, list[ParsedCourse]]:
    """Parse and validate every content file. Raises ContentError on the first problem."""
    languages = parse_languages(content_root)
    codes = {lang.code for lang in languages.languages}
    courses_dir = content_root / "courses"
    shared = parse_shared(content_root, codes)
    dirs = [d for d in sorted(courses_dir.iterdir()) if d.is_dir()]
    courses = [parse_course(d, codes, shared) for d in dirs]
    if not courses:
        raise ContentError(f"{courses_dir}: no courses found")
    _check_duplicates(courses)
    return languages, courses


def parse_exercises(content_root: Path, pairs: set[tuple[str, str]]) -> dict[str, ExerciseFile]:
    """The exercise topics, in order. ``pairs`` are the (target, base) languages of the courses:
    every word needs a text in all of them, and no two words of a topic may look the same."""
    folder = content_root / "exercises"
    topics: dict[str, ExerciseFile] = {}
    paths = {}
    for path in sorted(folder.glob("*.yaml")):
        name = re.sub(r"^\d+-", "", path.stem)
        if not re.match(KEY_RE, name) or name in topics:
            raise ContentError(f"{path}: file name must be a number and a unique lowercase key")
        topics[name] = _validate(ExerciseFile, _read_yaml(path), path)
        paths[name] = path
    for name, topic in topics.items():
        path = paths[name]
        if missing := set(LOCALES) - set(topic.title):
            raise ContentError(f"{path}: no title in {sorted(missing)}")
        if unknown := set(topic.related) - set(topics):
            raise ContentError(f"{path}: unknown related topics {sorted(unknown)}")
        for lang in sorted({code for pair in pairs for code in pair}):
            seen: dict[str, str] = {}
            for word in topic.words:
                texts = pick_all(word.texts, lang)
                if not texts:
                    raise ContentError(f"{path}: {word.key!r} has no text in {lang!r}")
                other = seen.setdefault(texts[0].casefold(), word.key)
                if other != word.key:
                    raise ContentError(
                        f"{path}: {other!r} and {word.key!r} are both {texts[0]!r} in {lang!r}"
                    )
    return topics


def _sync(session: Session, existing: dict, wanted_keys: list[str], make, update, report, label):  # noqa: ANN001
    """Upsert rows by key and delete the ones no longer wanted."""
    rows = {}
    for key in wanted_keys:
        row = existing.pop(key, None)
        if row is None:
            row = make(key)
            session.add(row)
        update(row, key)
        rows[key] = row
    for key, row in existing.items():
        report.removed.append(f"{label} {key}")
        session.delete(row)
    return rows


def _load_words(session: Session, courses: list[ParsedCourse]) -> dict[str, Word]:
    existing = {w.key: w for w in session.scalars(select(Word).where(Word.source == Word.PTILI))}
    parsed = {item.word.key: item.word for course in courses for item in course.items.values()}
    rows = {}
    for key, word in parsed.items():
        row = existing.get(key)
        if row is None:
            row = Word(key=key, source=Word.PTILI)
            session.add(row)
        for name, value in word.data.items():
            setattr(row, name, value)
        rows[key] = row
    session.flush()
    return rows


def load_content(session: Session, content_root: Path) -> LoadReport:
    languages, courses = parse_all(content_root)
    # The app reads these from the files; checked here to find mistakes early.
    parse_exercises(content_root, {(c.course.target, c.course.base) for c in courses})
    report = LoadReport()

    for lang in languages.languages:
        session.merge(Language(**lang.model_dump()))
    session.flush()

    words = _load_words(session, courses)
    report.words = len(words)

    existing_courses = {c.slug: c for c in session.scalars(select(Course))}
    for parsed in courses:
        course = existing_courses.pop(parsed.slug, None)
        if course is None:
            course = Course(slug=parsed.slug)
            session.add(course)
        course.target_lang = parsed.course.target
        course.base_lang = parsed.course.base
        course.title = parsed.course.title
        course.description = parsed.course.description
        session.flush()
        report.courses += 1

        # Units
        def update_unit(unit: Unit, key: str, course=course, parsed=parsed) -> None:
            data = parsed.units[key]
            unit.course_id = course.id
            unit.position = list(parsed.units).index(key)
            unit.cefr = data.cefr
            unit.title = data.title
            unit.description = data.description

        units = _sync(
            session,
            {u.key: u for u in session.scalars(select(Unit).where(Unit.course_id == course.id))},
            list(parsed.units),
            lambda key: Unit(key=key),
            update_unit,
            report,
            f"{parsed.slug} unit",
        )
        session.flush()
        report.units += len(units)

        # Items
        positions = {key: pos for pos, key in enumerate(parsed.items)}

        def update_item(
            row: Item, key: str, course=course, units=units, parsed=parsed, positions=positions
        ) -> None:
            data = parsed.items[key]
            row.course_id = course.id
            row.unit_id = units[data.unit].id
            row.word_id = words[data.word.key].id
            row.position = positions[key]

        items = _sync(
            session,
            {
                i.key: i
                for i in session.scalars(
                    select(Item).where(Item.course_id == course.id, Item.unit_id.is_not(None))
                )
            },
            list(parsed.items),
            lambda key: Item(key=key),
            update_item,
            report,
            f"{parsed.slug} item",
        )
        report.items += len(items)

        # Lessons
        lesson_data = {lesson.key: lesson for lesson in parsed.lessons}

        def update_lesson(
            row: Lesson, key: str, course=course, units=units, lesson_data=lesson_data
        ) -> None:
            data = lesson_data[key]
            row.course_id = course.id
            row.unit_id = units[data.meta.unit].id
            row.position = list(lesson_data).index(key)
            row.title = data.meta.title
            row.summary = data.meta.summary
            row.body_html = data.body_html

        lessons = _sync(
            session,
            {
                lesson.key: lesson
                for lesson in session.scalars(select(Lesson).where(Lesson.course_id == course.id))
            },
            list(lesson_data),
            lambda key: Lesson(key=key),
            update_lesson,
            report,
            f"{parsed.slug} lesson",
        )
        report.lessons += len(lessons)
        session.flush()

    for slug, course in existing_courses.items():
        report.removed.append(f"course {slug}")
        session.delete(course)
    session.flush()

    # Words that no course uses any more, now that the items point to the right ones.
    for word in session.scalars(select(Word).where(Word.source == Word.PTILI)).all():
        if word.key not in words:
            session.delete(word)
    place_custom_words(session)
    session.commit()
    return report
