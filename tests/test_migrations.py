import pytest
from alembic import command
from sqlalchemy import create_engine, select, text

from ptili import db
from ptili.cli import alembic_config
from ptili.config import ROOT_DIR
from ptili.models import Item
from ptili.services.loader import load_content


@pytest.mark.parametrize(
    ("name", "username"),
    [("Ana", "Ana"), ("  José ", "José"), ("Ana María", None), ("x", None), (None, None)],
)
def test_name_setting_becomes_username(tmp_path, name, username):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    command.upgrade(alembic_config(url), "a0f4afd04728")
    engine = create_engine(url)
    if name is not None:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO settings VALUES ('name', :v)"), {"v": name})

    command.upgrade(alembic_config(url), "head")
    with engine.connect() as conn:
        rows = dict(conn.execute(text("SELECT key, value FROM settings")).all())
    assert rows == ({"username": username} if username else {})

    command.downgrade(alembic_config(url), "a0f4afd04728")
    with engine.connect() as conn:
        rows = dict(conn.execute(text("SELECT key, value FROM settings")).all())
    assert rows == ({"name": username} if username else {})
    engine.dispose()


def test_spanish_course_becomes_spanish_spain(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    command.upgrade(alembic_config(url), "d11b62faa1f0")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO languages VALUES ('es', 'Spanish', 'Español')"))
        conn.execute(text("INSERT INTO languages VALUES ('en', 'English', 'English')"))
        conn.execute(
            text(
                "INSERT INTO courses (id, slug, target_lang, base_lang, title, description) "
                "VALUES (1, 'es-en', 'es', 'en', 'Spanish', '')"
            )
        )

    def slugs():
        with engine.connect() as conn:
            return [row[0] for row in conn.execute(text("SELECT slug FROM courses"))]

    command.upgrade(alembic_config(url), "head")
    assert slugs() == ["es-es-en"]
    command.downgrade(alembic_config(url), "d11b62faa1f0")
    assert slugs() == ["es-en"]
    engine.dispose()


def test_items_become_shared_words_and_keep_progress(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    command.upgrade(alembic_config(url), "5e1a9c3b7f20")
    engine = create_engine(url)
    when = "2026-12-20 10:00:00.000000"
    with engine.begin() as conn:
        for sql in (
            "INSERT INTO languages VALUES ('es', 'Spanish', 'E'), ('es-ES', 'S', 'E'), "
            "('en', 'English', 'E')",
            "INSERT INTO courses (id, slug, target_lang, base_lang, title, description) VALUES "
            "(1, 'en-es', 'en', 'es', 'T', ''), (2, 'es-es-en', 'es-ES', 'en', 'T', '')",
            "INSERT INTO units (id, course_id, key, cefr, position, title, description) VALUES "
            "(1, 1, 'a1-04-family', 'A1', 0, 'T', ''), (2, 2, 'a1-04-family', 'A1', 0, 'T', '')",
            "INSERT INTO items (id, course_id, unit_id, key, position, kind, term, reading, "
            "translations, alternatives, pos, gender, example, example_translation, notes, answer)"
            " VALUES "
            "(7, 1, 1, 'father', 0, 'word', 'father', '', '[\"el padre\"]', '[\"dad\"]', "
            "'noun', '', 'My father.', 'Mi padre.', 'Nota', ''),"
            "(8, 2, 2, 'el-padre', 0, 'word', 'el padre', '', '[\"father\"]', '[]', "
            "'noun', 'm', '', '', '', ''),"
            "(9, 2, 2, 'cloze-es', 1, 'cloze', 'Ella ___ alta.', '', '[\"She is tall.\"]', "
            "'[\"ES\"]', '', '', '', '', '', 'es')",
            f"INSERT INTO enrollments (id, course_id, enrolled_at, new_per_day) VALUES "
            f"(1, 1, '{when}', 10), (2, 2, '{when}', 10)",
            "INSERT INTO cards (id, enrollment_id, item_id, direction, state, due, reps, lapses, "
            f"introduced_at) VALUES (1, 1, 7, 'recognize', 2, '{when}', 5, 0, '{when}'), "
            f"(2, 2, 8, 'recognize', 2, '{when}', 6, 1, '{when}')",
            "INSERT INTO review_log (id, card_id, enrollment_id, mode, rating, answer, correct, "
            f"reviewed_at) VALUES (1, 1, 1, 'flip', 3, '', 1, '{when}')",
        ):
            conn.execute(text(sql))
        before = conn.execute(text("SELECT * FROM items ORDER BY id")).mappings().all()

    def progress():
        with engine.connect() as conn:
            cards = conn.execute(text("SELECT id, item_id, reps FROM cards ORDER BY id")).all()
            return cards, conn.execute(text("SELECT card_id FROM review_log")).all()

    expected = [(1, 7, 5), (2, 8, 6)], [(1,)]
    command.upgrade(alembic_config(url), "head")
    assert progress() == expected
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
        assert conn.execute(text("SELECT count(*) FROM words")).scalar() == 3

    # The content turns the two cards for "father" into one, and progress stays.
    db.configure(url)
    with db.session_factory()() as session:
        load_content(session, ROOT_DIR / "content")
        father, padre = session.get(Item, 7), session.get(Item, 8)
        assert father.word_id == padre.word_id
        assert father.term == "father" and padre.term == "el padre"
    db.get_engine().dispose()
    assert progress() == expected

    command.downgrade(alembic_config(url), "5e1a9c3b7f20")
    assert progress() == expected
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT * FROM items WHERE id < 10 ORDER BY id")).mappings().all()
    assert [r["term"] for r in rows][:2] == [r["term"] for r in before][:2]
    assert rows[0]["translations"].startswith('["el padre"') and rows[1]["key"] == "el-padre"
    engine.dispose()


def test_downgrade_restores_the_items(tmp_path):
    url = f"sqlite:///{tmp_path / 'new.db'}"
    command.upgrade(alembic_config(url), "head")
    db.configure(url)
    with db.session_factory()() as session:
        load_content(session, ROOT_DIR / "content")
        columns = ("kind", "term", "reading", "answer", "pos", "example", "notes")
        items = {
            i.id: [getattr(i, c) for c in columns]
            for i in session.scalars(select(Item))
            if "(" not in "".join(i.word.texts[next(iter(i.word.texts))])
        }
    db.get_engine().dispose()
    command.downgrade(alembic_config(url), "5e1a9c3b7f20")
    engine = create_engine(url)
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT * FROM items")).mappings().all()
    old = {r["id"]: [r[c] for c in columns] for r in rows}
    assert {k: v for k, v in old.items() if k in items and "(" not in v[1]} == {
        k: v for k, v in items.items() if "(" not in old[k][1]
    }
    engine.dispose()


def test_progress_survives_the_placement_migration(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    command.upgrade(alembic_config(url), "c4d7e2a91f35")
    engine = create_engine(url)
    with engine.begin() as conn:
        for statement in (
            "INSERT INTO languages VALUES ('it', 'Italian', 'Italiano')",
            "INSERT INTO languages VALUES ('en', 'English', 'English')",
            "INSERT INTO courses VALUES (1, 'it-en', 'it', 'en', 'Italian', '')",
            "INSERT INTO units VALUES (1, 1, 'u', 'A1', 0, 'U', '')",
            "INSERT INTO lessons VALUES (1, 1, 1, 'l', 0, 'L', '', '')",
            "INSERT INTO words (id, source, kind, texts, readings, pos, gender, examples, notes, "
            "answers) VALUES (1, 'ptili', 'word', '{}', '{}', '', '', '{}', '{}', '[]')",
            "INSERT INTO items (id, course_id, unit_id, word_id, key, position) "
            "VALUES (1, 1, 1, 1, 'ciao', 0)",
            "INSERT INTO enrollments (id, course_id, enrolled_at, new_per_day) "
            "VALUES (1, 1, '2026-12-01', 10)",
            "INSERT INTO cards (id, enrollment_id, item_id, direction, state, due, reps, lapses, "
            "introduced_at) VALUES (1, 1, 1, 'recognize', 2, '2026-12-20', 4, 0, '2026-12-01')",
            "INSERT INTO review_log (id, card_id, enrollment_id, mode, rating, answer, correct, "
            "reviewed_at) VALUES (1, 1, 1, 'flip', 3, '', 1, '2026-12-02')",
            "INSERT INTO lesson_progress VALUES (1, 1, '2026-12-02')",
        ):
            conn.execute(text(statement))

    def rows(query):
        with engine.connect() as conn:
            return [tuple(row) for row in conn.execute(text(query))]

    command.upgrade(alembic_config(url), "head")
    assert rows("SELECT reps, placed FROM cards") == [(4, 0)]
    assert rows("SELECT lesson_id, placed FROM lesson_progress") == [(1, 0)]
    command.downgrade(alembic_config(url), "c4d7e2a91f35")
    assert rows("SELECT reps FROM cards") == [(4,)]
    assert len(rows("SELECT * FROM review_log")) == 1
    engine.dispose()
