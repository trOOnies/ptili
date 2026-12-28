import re

import pytest
from sqlalchemy import select

from ptili.config import PACKAGE_DIR, ROOT_DIR
from ptili.content.schema import ExerciseFile
from ptili.models import Course, ExerciseResult
from ptili.services import exercises
from ptili.services.exercises import Activity, Pair
from ptili.services.grading import Verdict
from ptili.services.loader import ContentError, parse_exercises

ASKED_FOR = {
    "colors",
    "fruits",
    "vegetables",
    "clothes",
    "moods",
    "countries",
    "sports",
    "workout",
    "health",
}


@pytest.fixture
def topics(session):
    return exercises.load_topics(session)


@pytest.fixture
def pair(session):
    def _pair(slug: str) -> Pair:
        return Pair(session.scalar(select(Course).where(Course.slug == slug)))

    return _pair


def test_topics(topics):
    assert set(topics) >= ASKED_FOR
    for name, topic in topics.items():
        for word in topic.words:
            if word.pic.startswith("flag:"):
                flag = PACKAGE_DIR / "static/flags" / f"{word.pic[5:]}.svg"
                assert flag.is_file(), (name, word.key)


def test_every_exercise_works_in_every_course(session, topics):
    for course in session.scalars(select(Course)):
        pair = Pair(course)
        for name, topic in topics.items():
            for activity in exercises.activities(topic):
                questions = exercises.make_round(topics, name, activity, pair, 7)
                assert questions == exercises.make_round(topics, name, activity, pair, 7)
                assert 7 <= len(questions) <= exercises.ROUND_SIZE
                assert len({q.answer.key for q in questions}) == len(questions)
                for q in questions:
                    keys = [option.key for option in q.options]
                    if activity in (Activity.WRITE, Activity.MATCH):
                        assert not keys
                        given = q.answer.term
                    else:
                        assert len(set(keys)) == exercises.OPTIONS
                        assert len({option.term for option in q.options}) == len(keys)
                        given = q.answer.key
                    graded = exercises.grade(q, given, pair)
                    assert graded.verdict == Verdict.CORRECT, (course.slug, name, q.answer)


def test_odd_one_out_is_from_an_unrelated_topic(topics, pair):
    italian = pair("it-en")
    fruits = {word.key for word in topics["fruits"].words}
    related = {word.key for t in ("vegetables", "colors") for word in topics[t].words}
    for seed in range(20):
        for q in exercises.make_round(topics, "fruits", Activity.ODD, italian, seed):
            assert q.answer.key not in fruits | related
            assert sum(option.key in fruits for option in q.options) == 3


def test_sums_are_right(topics, pair):
    for seed in range(20):
        for q in exercises.make_round(topics, "numbers", Activity.SUMS, pair("fr-en"), seed):
            left, sign, right = q.clue[0].split()
            result = int(left) + int(right) if sign == "+" else int(left) - int(right)
            assert result == int(q.answer.pic)


def test_mixes_do_not_offer_their_own_colors(topics, pair):
    for q in exercises.make_round(topics, "colors", Activity.MIX, pair("fr-en"), 1):
        assert not set(q.clue) & {option.pic for option in q.options}
        assert " + " in q.clue_label


def test_only_the_languages_change(topics, pair):
    italian = exercises.make_round(topics, "fruits", Activity.PICTURES, pair("it-en"), 5)
    english = exercises.make_round(topics, "fruits", Activity.PICTURES, pair("en-es"), 5)
    assert [q.answer.key for q in italian] == [q.answer.key for q in english]
    word = next(w for w in exercises.words(topics["fruits"], pair("it-en")) if w.key == "apple")
    assert (word.term, word.meaning) == ("la mela", "apple")
    word = next(w for w in exercises.words(topics["fruits"], pair("en-es")) if w.key == "apple")
    assert (word.term, word.meaning) == ("apple", "la manzana")


def test_regional_words_and_readings(topics, pair):
    def term(slug, topic, key):
        words = exercises.words(topics[topic], pair(slug))
        return next(word for word in words if word.key == key)

    assert term("es-es-en", "vegetables", "potato").term == "la patata"
    assert term("es-419-en", "vegetables", "potato").term == "la papa"
    red = term("ja-en", "colors", "red")
    assert red.reading == "あか (aka)" and red.accepted == ["赤", "あか", "aka"]


# --- Content checks ------------------------------------------------------------------------


def _topic(**changes):
    words = [
        {"key": f"w{n}", "pic": str(n), "en": f"word {n}", "it": f"parola {n} / par-{n}"}
        for n in range(10)
    ]
    return {"icon": "🔤", "title": {"en": "T", "es": "T"}, "words": words, "sums": True} | changes


def test_a_valid_topic():
    word = ExerciseFile.model_validate(_topic()).words[3]
    assert word.texts == {"en": ["word 3"], "it": ["parola 3"]}
    assert word.readings == {"it": "par-3"}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"sums": False}, "riddles, mixes or sums"),
        ({"riddles": {"w1": "🔤"}}, "riddles, mixes or sums"),
        ({"riddles": {"nope": "🔤"}, "sums": False}, "unknown words"),
        ({"words": _topic()["words"] + [_topic()["words"][0]]}, "same key"),
        ({"words": _topic()["words"] + [{"key": "x", "pic": "🔤", "en": "x"}]}, "sums need"),
        ({"words": _topic()["words"] + [{"key": "x", "pic": "1", "en": ""}]}, "blank"),
        ({"words": _topic()["words"] + [{"key": "x", "pic": "drawing:x", "en": "x"}]}, "drawing"),
    ],
)
def test_invalid_topics(changes, message):
    with pytest.raises(ValueError, match=message):
        ExerciseFile.model_validate(_topic(**changes))


GOOD = (ROOT_DIR / "content/exercises/03-fruits.yaml").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("name", "old", "new", "message"),
    [
        ("03-Fruits", "", "", "file name"),
        ("03-fruits", ", es: Frutas", "", "no title"),
        ("03-fruits", "vegetables", "nope", "unknown related"),
        ("03-fruits", "it: la mela, ", "", "no text in 'it'"),
        ("03-fruits", "it: la mela,", "it: la pera,", "are both 'la pera'"),
    ],
)
def test_invalid_files(tmp_path, name, old, new, message):
    (tmp_path / "exercises").mkdir()
    text = GOOD.replace(old, new, 1) if old else GOOD
    if message != "unknown related":
        text = text.replace("related: [vegetables, colors]\n", "")
    (tmp_path / "exercises" / f"{name}.yaml").write_text(text, encoding="utf-8")
    with pytest.raises(ContentError, match=message):
        parse_exercises(tmp_path, {("it", "en")})


# --- Pages ---------------------------------------------------------------------------------

LANGS = "from=en&to=it"


def _fields(page):
    return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', page))


def test_exercises_tab(client):
    page = client.get("/exercises").text
    assert 'href="/exercises" aria-current="page"' in page
    assert page.count('class="course-tile"') >= 17
    assert client.get("/", headers={"Accept-Language": "es"}).status_code == 200


def test_only_course_pairs(client, session):
    page = client.get("/exercises?from=en&to=ja").text
    assert "From English to Japanese" in page and "There are no exercises" not in page
    # Spanish speakers can only learn English for now.
    page = client.get("/exercises?from=es&to=ja").text
    assert "There are no exercises for that pair" in page and "From Spanish to English" in page
    assert re.search(r'value="it" data-from="en"', page)
    assert "There are no exercises" in client.get("/exercises?from=xx&to=yy").text
    assert client.get("/exercises/fruits?from=es&to=ja").status_code == 404


def test_the_pair_defaults_to_the_last_one_used(client, session, enroll):
    enroll("de-en")
    assert "From English to German" in client.get("/exercises").text
    course = session.scalar(select(Course).where(Course.slug == "ko-en"))
    session.add(ExerciseResult(course_id=course.id, topic="fruits", activity="read", best=50))
    session.commit()
    page = client.get("/exercises").text
    assert "From English to Korean" in page and "1 of 6 exercises done" in page


def test_topic_page(client):
    page = client.get(f"/exercises/fruits?{LANGS}").text
    assert page.count('class="panel activity"') == 6
    assert "la mela" in page and "Emoji riddles" in page
    assert "Mix the colours" in client.get(f"/exercises/colors?{LANGS}").text
    assert client.get("/exercises/countries?from=en&to=ja").status_code == 200
    assert client.get("/exercises/workout?from=en&to=zh").text.count('viewBox="0 0 48 48"') > 5


@pytest.mark.parametrize("path", ["nope", "fruits/nope", "fruits/mix", "colors/riddles"])
def test_unknown_exercises(client, path):
    assert client.get(f"/exercises/{path}?{LANGS}").status_code in (404, 422)


@pytest.mark.parametrize(
    ("topic", "activity"),
    [
        ("fruits", "read"),
        ("countries", "pictures"),
        ("sports", "odd"),
        ("health", "riddles"),
        ("colors", "mix"),
        ("numbers", "sums"),
        ("workout", "write"),
    ],
)
def test_a_whole_round(client, session, topics, pair, topic, activity):
    """Without JS: question, feedback, next question, final score."""
    page = client.get(f"/exercises/{topic}/{activity}?{LANGS}")
    seed = int(_fields(page.text)["seed"])
    assert f"seed={seed}" in str(page.url)
    questions = exercises.make_round(topics, topic, Activity(activity), pair("it-en"), seed)
    page = page.text
    for index, question in enumerate(questions):
        fields = _fields(page)
        assert fields["done"] == str(index)
        # The first answer is wrong, the others are right.
        if question.options:
            wrong = next(o.key for o in question.options if o is not question.answer)
            fields["choice"] = question.answer.key if index else wrong
        else:
            fields["typed"] = question.answer.term if index else "xyz"
        page = client.post(f"/exercises/{topic}/{activity}", data=fields).text
        assert ("Correct!" if index else "Not quite.") in page
        url = re.search(r'class="button" href="([^"]+)" autofocus', page)[1]
        page = client.get(url.replace("&amp;", "&")).text
    total = len(questions)
    assert f"You answered {total} questions, {total - 1} of them right." in page
    result = session.scalar(select(ExerciseResult))
    assert (result.topic, result.activity) == (topic, activity)
    assert (result.best, result.rounds) == (round(100 * (total - 1) / total), 1)
    # Posting after the end goes back to the score, and doesn't count.
    data = {"from": "en", "to": "it", "seed": seed, "done": total, "ok": total}
    client.post(f"/exercises/{topic}/{activity}", data=data)
    session.expire_all()
    assert session.scalar(select(ExerciseResult)).rounds == 1


def test_feedback_as_json(client, topics, pair):
    question = exercises.make_round(topics, "fruits", Activity.READ, pair("it-en"), 5)[0]
    data = {"from": "en", "to": "it", "seed": 5, "done": 0, "ok": 0}
    response = client.post(
        "/exercises/fruits/read",
        data=data | {"choice": question.answer.key},
        headers={"Accept": "application/json"},
    ).json()
    assert response["verdict"] == "correct"
    assert response["expected"] == response["given"] == question.answer.meaning
    assert "done=1&ok=1" in response["next_url"]
    response = client.post(
        "/exercises/fruits/read",
        data=data | {"choice": "nonsense"},
        headers={"Accept": "application/json"},
    ).json()
    assert response["verdict"] == "wrong" and response["given"] == ""


def test_matching(client, session, topics, pair):
    page = client.get(f"/exercises/fruits/match?{LANGS}&seed=3").text
    questions = exercises.make_round(topics, "fruits", Activity.MATCH, pair("it-en"), 3)
    assert page.count('class="match-row"') == len(questions) == exercises.MATCH_SIZE
    keys = [question.answer.key for question in questions]
    data = {"from": "en", "to": "it", "seed": 3}
    swapped = [keys[1], keys[0], *keys[2:]]
    page = client.post("/exercises/fruits/match", data=data | {"pairs": swapped}).text
    assert "You answered 8 questions, 6 of them right." in page
    assert page.count("miss-mark") == 2
    page = client.post("/exercises/fruits/match", data=data | {"pairs": keys}).text
    assert "Perfect!" in page
    page = client.post("/exercises/fruits/match", data=data | {"pairs": keys[:1]}).text
    assert "1 of them right" in page
    result = session.scalar(select(ExerciseResult))
    assert (result.best, result.rounds) == (100, 3)  # the best round is kept


def test_exercises_in_spanish(client):
    client.post("/settings", data={"ui_locale": "es", "username": "tester"})
    page = client.get("/exercises").text
    assert "De español a inglés" in page and "Frutas" in page
    page = client.get("/exercises/moods/match?from=es&to=en&seed=1").text
    assert ("Une las parejas" in page and "happy" in page) or "sad" in page
