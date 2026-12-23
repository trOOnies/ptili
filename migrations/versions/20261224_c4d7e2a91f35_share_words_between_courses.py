"""store the text of flashcards once, in words, shared by the courses that use it

An item becomes a word's place in a course. Items keep their id, so progress is untouched.
Items without a unit are custom words, added by the learner.

Revision ID: c4d7e2a91f35
Revises: 5e1a9c3b7f20
Create Date: 2026-12-24 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4d7e2a91f35"
down_revision: str | None = "5e1a9c3b7f20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

words = sa.table(
    "words",
    sa.column("id", sa.Integer),
    sa.column("key", sa.String),
    sa.column("source", sa.String),
    sa.column("kind", sa.String),
    sa.column("texts", sa.JSON),
    sa.column("readings", sa.JSON),
    sa.column("pos", sa.String),
    sa.column("gender", sa.String),
    sa.column("examples", sa.JSON),
    sa.column("notes", sa.JSON),
    sa.column("answers", sa.JSON),
)
courses = sa.table(
    "courses",
    sa.column("id", sa.Integer),
    sa.column("slug", sa.String),
    sa.column("target_lang", sa.String),
    sa.column("base_lang", sa.String),
)
# The columns that move from items to words.
CONTENT = {
    "kind": sa.String(8),
    "term": sa.String(256),
    "reading": sa.String(256),
    "translations": sa.JSON(),
    "alternatives": sa.JSON(),
    "pos": sa.String(16),
    "gender": sa.String(4),
    "example": sa.Text(),
    "example_translation": sa.Text(),
    "notes": sa.Text(),
    "answer": sa.String(128),
}
items = sa.table(
    "items",
    sa.column("id", sa.Integer),
    sa.column("course_id", sa.Integer),
    sa.column("unit_id", sa.Integer),
    sa.column("word_id", sa.Integer),
    sa.column("key", sa.String),
    *(sa.column(name, type_) for name, type_ in CONTENT.items()),
)


def _texts(**by_lang: str) -> dict[str, str]:
    return {lang: text for lang, text in by_lang.items() if text}


def upgrade() -> None:
    op.create_table(
        "words",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(length=128), nullable=True, unique=True),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("texts", sa.JSON(), nullable=False),
        sa.Column("readings", sa.JSON(), nullable=False),
        sa.Column("pos", sa.String(length=16), nullable=False),
        sa.Column("gender", sa.String(length=4), nullable=False),
        sa.Column("examples", sa.JSON(), nullable=False),
        sa.Column("notes", sa.JSON(), nullable=False),
        sa.Column("answers", sa.JSON(), nullable=False),
    )
    op.create_index("ix_words_source", "words", ["source"])
    op.add_column("items", sa.Column("word_id", sa.Integer(), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(
        sa.select(items, courses.c.slug, courses.c.target_lang, courses.c.base_lang).join_from(
            items, courses, items.c.course_id == courses.c.id
        )
    ).all()
    for row in rows:
        target, base = row.target_lang, row.base_lang
        cloze = row.kind == "cloze"
        others = list(row.alternatives or [])
        conn.execute(
            sa.insert(words).values(
                # The item's id is as good as any, and free: the table is empty.
                id=row.id,
                key=f"{row.slug}:{row.key}",
                source="ptili",
                kind="cloze" if cloze else "word",
                texts={
                    target: [row.term] if cloze else [row.term, *others],
                    base: list(row.translations),
                },
                readings=_texts(**{target: row.reading}),
                pos=row.pos,
                gender=row.gender,
                examples=_texts(**{target: row.example, base: row.example_translation}),
                notes=_texts(**{target: row.notes}),
                answers=[row.answer, *others] if cloze else [],
            )
        )
    conn.execute(sa.update(items).values(word_id=items.c.id))

    with op.batch_alter_table("items") as batch:
        for name in CONTENT:
            batch.drop_column(name)
        batch.alter_column("unit_id", existing_type=sa.Integer(), nullable=True)
        batch.alter_column("word_id", existing_type=sa.Integer(), nullable=False)
        batch.create_foreign_key(
            "fk_items_word_id_words", "words", ["word_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index("ix_items_word_id", ["word_id"])


def _keys(values: dict, lang: str) -> list[str]:
    base = lang.split("-", 1)[0]
    for code in (lang, base):
        if code in values:
            return [code]
    return [code for code in values if code.split("-", 1)[0] == lang]


def downgrade() -> None:
    conn = op.get_bind()
    # Items had to belong to a unit: custom words and their progress can't be kept.
    for statement in (
        "DELETE FROM review_log WHERE card_id IN (SELECT cards.id FROM cards "
        "JOIN items ON items.id = cards.item_id WHERE items.unit_id IS NULL)",
        "DELETE FROM cards WHERE item_id IN (SELECT id FROM items WHERE unit_id IS NULL)",
        "DELETE FROM items WHERE unit_id IS NULL",
    ):
        conn.execute(sa.text(statement))

    with op.batch_alter_table("items") as batch:
        for name, type_ in CONTENT.items():
            default = "[]" if isinstance(type_, sa.JSON) else ""
            batch.add_column(sa.Column(name, type_, nullable=False, server_default=default))

    rows = conn.execute(
        sa.select(
            items.c.id.label("item_id"), words, courses.c.target_lang, courses.c.base_lang
        ).select_from(
            items.join(words, items.c.word_id == words.c.id).join(
                courses, items.c.course_id == courses.c.id
            )
        )
    ).all()
    for row in rows:
        target, base = row.target_lang, row.base_lang

        def one(values: dict, lang: str) -> str:
            return next((values[key] for key in _keys(values, lang)), "")

        def texts(lang: str, values: dict = row.texts) -> list[str]:
            return list(dict.fromkeys(t for key in _keys(values, lang) for t in values[key]))

        terms = texts(target)
        conn.execute(
            sa.update(items)
            .where(items.c.id == row.item_id)
            .values(
                kind=row.kind,
                term=terms[0],
                reading=one(row.readings, target),
                translations=texts(base),
                alternatives=row.answers[1:] if row.kind == "cloze" else terms[1:],
                pos=row.pos,
                gender=row.gender,
                example=one(row.examples, target),
                example_translation=one(row.examples, base),
                notes=one(row.notes, target),
                answer=row.answers[0] if row.answers else "",
            )
        )

    with op.batch_alter_table("items") as batch:
        batch.drop_index("ix_items_word_id")
        batch.drop_constraint("fk_items_word_id_words", type_="foreignkey")
        batch.drop_column("word_id")
        batch.alter_column("unit_id", existing_type=sa.Integer(), nullable=False)
    op.drop_table("words")
