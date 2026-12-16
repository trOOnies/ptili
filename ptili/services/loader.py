"""Load content files into the database.

Loading is idempotent: rows are matched by their stable ``key`` and updated in place, so
learner progress (cards, lesson completion) survives edits to the content. Units, items and
lessons whose files or entries were removed are deleted, together with their progress.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from markdown_it import MarkdownIt
from sqlalchemy import select
from sqlalchemy.orm import Session

from ptili.content.schema import (
    KEY_RE,
    CourseFile,
    LanguagesFile,
    LessonFrontMatter,
    UnitFile,
)
from ptili.models import Course, Item, Language, Lesson, Unit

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
class ParsedCourse:
    slug: str
    course: CourseFile
    units: dict[str, UnitFile] = field(default_factory=dict)  # file order
    lessons: list[ParsedLesson] = field(default_factory=list)


@dataclass
class LoadReport:
    courses: int = 0
    units: int = 0
    items: int = 0
    lessons: int = 0
    removed: list[str] = field(default_factory=list)


def _read_yaml(path: Path) -> object:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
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
        return yaml.safe_load(front), body
    except yaml.YAMLError as exc:
        raise ContentError(f"{path}: invalid YAML in front matter: {exc}") from exc


def parse_languages(content_root: Path) -> LanguagesFile:
    path = content_root / "languages.yaml"
    return _validate(LanguagesFile, _read_yaml(path), path)


def parse_course(course_dir: Path, language_codes: set[str]) -> ParsedCourse:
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

    all_keys: dict[str, str] = {}
    for unit_key, unit in parsed.units.items():
        for item in unit.items:
            other = all_keys.setdefault(item.resolved_key, unit_key)
            if other != unit_key:
                raise ContentError(
                    f"{course_dir}: item key {item.resolved_key!r} used in units "
                    f"{other!r} and {unit_key!r}"
                )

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
    courses = [parse_course(d, codes) for d in sorted(courses_dir.iterdir()) if d.is_dir()]
    if not courses:
        raise ContentError(f"{courses_dir}: no courses found")
    return languages, courses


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


def load_content(session: Session, content_root: Path) -> LoadReport:
    languages, courses = parse_all(content_root)
    report = LoadReport()

    for lang in languages.languages:
        session.merge(Language(**lang.model_dump()))
    session.flush()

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
        item_data = {
            item.resolved_key: (unit_key, pos, item)
            for unit_key, unit in parsed.units.items()
            for pos, item in enumerate(unit.items)
        }

        def update_item(
            row: Item, key: str, course=course, units=units, item_data=item_data
        ) -> None:
            unit_key, pos, data = item_data[key]
            row.course_id = course.id
            row.unit_id = units[unit_key].id
            row.position = pos
            for attr in (
                "kind",
                "term",
                "reading",
                "translations",
                "alternatives",
                "pos",
                "gender",
                "example",
                "example_translation",
                "notes",
                "answer",
            ):
                setattr(row, attr, getattr(data, attr))

        items = _sync(
            session,
            {i.key: i for i in session.scalars(select(Item).where(Item.course_id == course.id))},
            list(item_data),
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

    session.commit()
    return report
