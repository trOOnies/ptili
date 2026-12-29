import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from ptili.config import get_settings
from ptili.main import create_app
from ptili.models import Card, Enrollment, LessonProgress


def _card_id(html: str) -> int:
    return int(re.search(r'name="card_id" value="(\d+)"', html).group(1))


def _session_start(html: str) -> int:
    return int(re.search(r'name="s" value="(\d+)"', html).group(1))


def test_pages_render(client):
    for url in ("/", "/courses", "/flashcards", "/character", "/settings", "/c/it-en"):
        response = client.get(url)
        assert response.status_code == 200, url
        assert "<!DOCTYPE html>" in response.text
    assert "Pick your first course" in client.get("/").text


def test_security_headers(client):
    response = client.get("/")
    csp = response.headers["content-security-policy"]
    assert "script-src 'nonce-" in csp and "frame-ancestors 'none'" in csp
    nonce = re.search(r"'nonce-([^']+)'", csp).group(1)
    assert f'nonce="{nonce}"' in response.text


def test_no_other_site_can_frame_it(client):
    link = {
        "Sec-Fetch-Site": "cross-site",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Dest": "document",
    }
    for path, headers, status in (
        ("/courses", {}, 200),
        ("/courses", link, 200),  # following a link from another site
        ("/courses", link | {"Sec-Fetch-Dest": "iframe"}, 403),
        ("/courses", {"Host": "evil.example"}, 400),
        ("/static/favicon.svg", {}, 200),
        ("/docs", {}, 200),
        ("/nope", {}, 404),
    ):
        response = client.get(path, headers=headers)
        assert response.status_code == status, (path, headers)
        assert response.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_cross_site_post_is_blocked(client):
    response = client.post("/courses/it-en/enroll", headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403
    response = client.post("/courses/it-en/enroll", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    response = client.post(
        "/courses/it-en/enroll", headers={"Sec-Fetch-Site": "same-origin"}, follow_redirects=False
    )
    assert response.status_code == 303


@pytest.mark.parametrize("host", ["localhost:8006", "127.0.0.1", "[::1]:8006"])
def test_this_computers_names_are_answered(client, host):
    assert client.get("/courses", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8006", "testserver", "", "[::1"])
def test_other_host_names_are_refused(client, host):
    """DNS rebinding: a site's domain pointed at 127.0.0.1 looks same-origin to the browser."""
    headers = {"Host": host, "Sec-Fetch-Site": "same-origin"}
    assert client.get("/courses", headers=headers).status_code == 400
    response = client.post("/courses/it-en/enroll", headers=headers)
    assert response.status_code == 400 and "PTILI_ALLOWED_HOSTS" in response.text


def test_allowed_hosts(client, monkeypatch):
    def status(bound: str, host: str) -> int:
        with TestClient(create_app(bound), base_url=f"http://{host}") as c:
            return c.get("/static/favicon.svg").status_code

    assert status("192.168.1.20", "192.168.1.20:8006") == 200
    assert status("0.0.0.0", "192.168.1.20:8006") == 400
    monkeypatch.setattr(get_settings(), "allowed_hosts", " ptili.lan , Kitchen-PC")
    assert status("0.0.0.0", "kitchen-pc:8006") == 200
    monkeypatch.setattr(get_settings(), "allowed_hosts", "*")
    assert status("0.0.0.0", "anything") == 200


def test_enroll_two_courses_and_study_one(client, session):
    assert client.post("/courses/it-en/enroll").status_code == 200
    assert client.post("/courses/es-es-en/enroll").status_code == 200
    dashboard = client.get("/").text
    assert "Italian for English speakers" in dashboard
    assert "Spanish (Spain) for English speakers" in dashboard

    page = client.get("/c/it-en/study?mode=flip")
    assert page.status_code == 200
    assert 'lang="it">ciao</p>' in page.text
    response = client.post(
        "/c/it-en/study",
        data={
            "card_id": _card_id(page.text),
            "mode": "flip",
            "s": _session_start(page.text),
            "rating": 3,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/c/it-en/study?mode=flip")
    assert "done=1" in response.headers["location"]

    enrollments = {e.course.slug: e for e in session.scalars(select(Enrollment))}
    cards = lambda slug: session.scalars(  # noqa: E731
        select(Card).where(Card.enrollment_id == enrollments[slug].id)
    ).all()
    assert len(cards("it-en")) == 1 and cards("it-en")[0].reps == 1
    assert cards("es-es-en") == []


def test_typed_answer_without_js_shows_feedback_page(client):
    client.post("/courses/it-en/enroll")
    page = client.get("/c/it-en/study?mode=typed").text
    response = client.post(
        "/c/it-en/study",
        data={"card_id": _card_id(page), "mode": "typed", "s": _session_start(page), "typed": "hi"},
    )
    assert response.status_code == 200
    assert "Correct!" in response.text
    assert re.search(r'href="/c/it-en/study\?mode=typed[^"]*done=1', response.text)


def test_answer_with_json(client):
    client.post("/courses/es-es-en/enroll")
    page = client.get("/c/es-es-en/study?mode=typed").text
    response = client.post(
        "/c/es-es-en/study",
        data={
            "card_id": _card_id(page),
            "mode": "typed",
            "s": _session_start(page),
            "typed": "helo",
        },
        headers={"Accept": "application/json"},
    )
    data = response.json()
    assert data["verdict"] == "close"
    assert data["expected"] == "hello"
    assert data["next_url"].startswith("/c/es-es-en/study?mode=typed")


def test_choice_mode(client):
    client.post("/courses/en-es/enroll")
    page = client.get("/c/en-es/study?mode=choice").text
    options = re.findall(r'name="choice" value="(\d+)"', page)
    assert len(options) == 4
    assert "Traduce al español" not in page  # interface follows the browser (English here)


def test_unenroll_and_reenroll_keeps_progress(client, session):
    client.post("/courses/it-en/enroll")
    page = client.get("/c/it-en/study").text
    client.post(
        "/c/it-en/study",
        data={"card_id": _card_id(page), "mode": "flip", "s": _session_start(page), "rating": 4},
        follow_redirects=False,
    )
    client.post("/courses/it-en/unenroll")
    assert "Italian for English speakers" not in client.get("/").text
    assert client.get("/c/it-en/study").status_code == 409

    client.post("/courses/it-en/enroll")
    enrollment = session.scalar(select(Enrollment))
    session.refresh(enrollment)
    assert enrollment.active
    cards = session.scalars(select(Card).where(Card.enrollment_id == enrollment.id)).all()
    recognize = [c for c in cards if c.direction == "recognize"]
    # Rating a new card "Easy" also unlocked its produce (reverse) card.
    assert len(recognize) == 1 and recognize[0].reps == 1
    assert {c.direction for c in cards} == {"recognize", "produce"}


def test_lesson_completion(client, session):
    client.post("/courses/it-en/enroll")
    page = client.get("/c/it-en/lessons/a1-01-essere-avere")
    assert page.status_code == 200 and "<table>" in page.text
    client.post("/c/it-en/lessons/a1-01-essere-avere/complete", data={"done": "true"})
    assert session.scalar(select(LessonProgress)) is not None
    client.post("/c/it-en/lessons/a1-01-essere-avere/complete", data={"done": "false"})
    session.expire_all()
    assert session.scalar(select(LessonProgress)) is None


def test_settings_change_interface_language(client):
    client.post("/settings", data={"username": "tester", "ui_locale": "es"})
    page = client.get("/").text
    assert '<html lang="es">' in page
    assert "Los idiomas de tester" in page


def test_theme_button(client):
    page = client.get("/").text
    # The browser's preference by default; the button is right before Exit, not in Settings.
    assert '<meta name="color-scheme" content="light dark">' in page
    assert re.search(r'<form[^>]*class="theme-toggle">.*?</form>\s*<div class="exit">', page, re.S)
    assert 'name="theme"' not in client.get("/settings").text.split("<main")[1]

    json = {"Accept": "application/json"}
    response = client.post("/theme", data={"theme": "dark"}, headers=json)
    assert response.status_code == 204
    assert "prefetchCache" in response.headers["clear-site-data"]
    assert '<meta name="color-scheme" content="dark">' in client.get("/courses").text
    # Saving the settings keeps the theme.
    client.post("/settings", data={"username": "tester", "ui_locale": "en"})
    assert '<meta name="color-scheme" content="dark">' in client.get("/").text
    client.post("/theme", data={"theme": "system"}, headers=json)
    assert '<meta name="color-scheme" content="light dark">' in client.get("/").text
    assert client.post("/theme", data={"theme": "pink"}, headers=json).status_code == 422


@pytest.mark.parametrize(
    ("referer", "location"),
    [
        ("http://127.0.0.1/c/it-en/study?mode=typed", "/c/it-en/study?mode=typed"),
        ("http://127.0.0.1//evil.example/x", "/evil.example/x"),
        ("https://evil.example/x", "/"),
        (None, "/"),
    ],
)
def test_theme_button_without_js_returns_to_the_same_page(client, referer, location):
    headers = {"Referer": referer} if referer else {}
    response = client.post(
        "/theme", data={"theme": "light"}, headers=headers, follow_redirects=False
    )
    assert response.status_code == 303 and response.headers["location"] == location


def test_theme_button_works_on_the_welcome_page(new_client):
    assert 'action="/theme"' in new_client.get("/welcome").text
    new_client.post("/theme", data={"theme": "dark"})
    assert '<meta name="color-scheme" content="dark">' in new_client.get("/welcome").text


def test_catalog_shows_the_highest_level(client):
    page = client.get("/courses").text
    for slug, level in (("it-en", "C2"), ("fr-en", "A2")):
        tile = re.search(rf'<a class="course-tile" href="/c/{slug}">(.*?)</a>', page, re.S).group(1)
        assert f"Up to {level}" in tile


def test_dashboard_shows_overall_progress(client):
    assert "Overall progress" not in client.get("/").text  # nothing to show without courses
    client.post("/courses/it-en/enroll")
    page = client.get("/").text
    assert "Overall progress" in page and "after your first study session" in page
    assert 'class="heatmap"' not in page
    study = client.get("/c/it-en/study").text
    client.post(
        "/c/it-en/study",
        data={"card_id": _card_id(study), "mode": "flip", "s": _session_start(study), "rating": 3},
    )
    page = client.get("/").text
    for text in ("Activity", "Words started", "Accuracy by week", "How well you know your words"):
        assert f"<h3>{text}</h3>" in page
    assert 'data-value="1 answer"' in page and "after your first study session" not in page


def test_browser_language_is_used_by_default(client):
    page = client.get("/", headers={"Accept-Language": "es-AR,es;q=0.9,en;q=0.5"}).text
    assert '<html lang="es">' in page


def test_new_per_day_setting(client, session):
    client.post("/courses/it-en/enroll")
    client.post("/settings/courses/it-en", data={"new_per_day": "25"})
    assert session.scalar(select(Enrollment)).new_per_day == 25
    assert client.post("/settings/courses/it-en", data={"new_per_day": "500"}).status_code == 422


def test_unknown_course_is_404(client):
    response = client.get("/c/xx-yy")
    assert response.status_code == 404
    assert "Something went wrong" in response.text


def test_static_caching(client):
    versioned = client.get("/static/css/app.css?v=abc")
    assert "immutable" in versioned.headers["cache-control"]
    plain = client.get("/static/js/accent-keys.js")
    assert plain.headers["cache-control"] == "no-cache"


def test_catalog_shows_courses_taught_in_interface_language(client):
    page = client.get("/courses").text
    taught_in_english = (
        *("it-en", "es-es-en", "es-419-en", "fr-en", "de-en"),
        *("pt-en", "zh-en", "ja-en", "ko-en"),
    )
    for slug in taught_in_english:
        assert f'href="/c/{slug}"' in page, slug
    assert 'href="/c/en-es"' not in page
    assert "Taught in English" in page and 'href="/settings"' in page
    order = re.findall(r'class="course-tile-name">([^<]+)<', page)
    assert order == sorted(order) and order[0] == "Chinese"
    client.post("/settings", data={"username": "tester", "ui_locale": "es"})
    page = client.get("/courses").text
    assert 'href="/c/en-es"' in page and 'href="/c/it-en"' not in page
    assert "Enseñado en español" in page


def test_two_spanish_courses_have_their_own_name_and_flag(client):
    page = client.get("/courses").text
    for slug, code, name in (
        ("es-es-en", "es-ES", "Spanish (Spain)"),
        ("es-419-en", "es-419", "Spanish (Latin America)"),
    ):
        tile = re.search(rf'<a class="course-tile" href="/c/{slug}">(.*?)</a>', page, re.S).group(1)
        assert f"/static/flags/{code}.svg?v=" in tile and name in tile
        assert client.get(f"/static/flags/{code}.svg").status_code == 200
    client.post("/courses/es-419-en/enroll")
    course = client.get("/c/es-419-en").text
    assert "Learn Spanish (Latin America)" in course
    lesson = client.get("/c/es-419-en/lessons/a1-03-present-ar").text
    assert (
        "ustedes" in lesson and "vosotros | **" not in lesson and "habláis</strong>" not in lesson
    )


def test_catalog_tiles_show_flag_and_language(client):
    client.post("/courses/zh-en/enroll")
    page = client.get("/courses").text
    tile = re.search(r'<a class="course-tile" href="/c/zh-en">(.*?)</a>', page, re.S).group(1)
    assert "/static/flags/zh.svg?v=" in tile and "Chinese" in tile and "Enrolled" in tile
    pt = re.search(r'<a class="course-tile" href="/c/pt-en">(.*?)</a>', page, re.S).group(1)
    assert "Portuguese (Brazil)" in pt and "Enrolled" not in pt
    assert client.get("/static/flags/zh.svg").headers["content-type"].startswith("image/svg")


def test_course_preview_has_flag_and_enroll_button(client):
    page = client.get("/c/ja-en").text
    assert "/static/flags/ja.svg" in page and 'action="/courses/ja-en/enroll"' in page


def _level_headings(page: str) -> list[str]:
    return re.findall(r'<h3[^>]*class="level-title"><span class="badge">(\w\d)</span>', page)


def test_units_are_grouped_by_cefr_level(client):
    preview = client.get("/c/fr-en").text
    assert _level_headings(preview) == ["A1", "A2"]
    assert "Beginner" in preview and "Elementary" in preview
    a2 = preview.index('<span class="badge">A2</span>')
    assert preview.index("Greetings and basics") < a2 < preview.index("Travel and transport")

    client.post("/courses/fr-en/enroll")
    page = client.get("/c/fr-en").text
    assert _level_headings(page) == ["A1", "A2"]
    a2 = page.index('id="level-A2"')
    assert page.index("Everyday actions") < a2 < page.index("Weather and free time")
    # The level is shown once per group, not on every unit.
    assert page.count('<span class="badge">A1</span>') == 1


def test_italian_covers_every_cefr_level(client):
    levels = ["A1", "A2", "B1", "B2", "C1", "C2"]
    assert _level_headings(client.get("/c/it-en").text) == levels
    client.post("/courses/it-en/enroll")
    assert _level_headings(client.get("/c/it-en").text) == levels


def test_exit_asks_for_confirmation(client):
    page = client.get("/").text
    button = re.search(r'<div class="exit">\s*<button([^>]*)>', page).group(1)
    assert 'commandfor="exit-dialog"' in button and 'command="show-modal"' in button
    dialog = re.search(r'<dialog id="exit-dialog".*?</dialog>', page, re.S).group(0)
    assert 'action="/exit"' in dialog and "Exit ptili?" in dialog


def test_chinese_study_shows_pinyin_and_accepts_it(client, session):
    client.post("/courses/zh-en/enroll")
    page = client.get("/c/zh-en/study?mode=typed").text
    assert 'lang="zh">你好</p>' in page
    assert '<p class="reading" lang="zh">nǐ hǎo</p>' in page
    card = session.get(Card, _card_id(page))
    card.direction = "produce"  # the "type it in Chinese" side
    session.commit()
    page = client.get("/c/zh-en/study?mode=typed").text
    assert '<p class="reading"' not in page  # under the prompt it would give the answer away
    assert 'data-insert="ǎ"' in page  # tone-mark buttons
    for typed, verdict in (("你好", "correct"), ("nǐhǎo", "correct"), ("ni hao", "close")):
        response = client.post(
            "/c/zh-en/study",
            data={"card_id": card.id, "mode": "typed", "s": 1, "typed": typed},
            headers={"Accept": "application/json"},
        )
        assert response.json()["verdict"] == verdict, typed


def test_interface_language_from_dropdown(client):
    client.post(
        "/settings",
        data={
            "username": "tester",
            "ui_locale": "other",
            "ui_locale_other": "es",
        },
    )
    assert '<html lang="es">' in client.get("/").text
    page = client.get("/settings").text
    assert re.search(r'value="other" checked', page)
    assert re.search(r'<option value="es" lang="es" selected', page)
    response = client.post("/settings", data={"username": "tester", "ui_locale": "other"})
    assert response.status_code == 422


def test_username_setting(client):
    page = client.get("/settings").text
    assert 'name="username" value="tester"' in page
    assert "tester&#39;s languages" in client.get("/").text
    client.post("/settings", data={"ui_locale": "en", "username": " José_1 "})
    assert 'value="José_1"' in client.get("/settings").text
    assert "José_1&#39;s languages" in client.get("/").text


@pytest.mark.parametrize("username", ["", "a", "1abc", "_abc", "has space", "x" * 33, "a<b"])
def test_invalid_username_is_not_saved(client, username):
    response = client.post("/settings", data={"ui_locale": "es", "username": username})
    assert response.status_code == 422
    assert "doesn&#39;t follow the rules" in response.text
    assert 'data-saved="tester"' in response.text
    page = client.get("/settings").text
    assert 'value="tester"' in page and '<html lang="en">' in page


def test_first_run_asks_for_a_username(new_client):
    for url in (
        "/",
        "/courses",
        "/flashcards",
        "/character",
        "/settings",
        "/c/it-en",
        "/c/it-en/study",
    ):
        response = new_client.get(url, follow_redirects=False)
        assert response.status_code == 303, url
        assert response.headers["location"] == "/welcome"
    blocked = new_client.post("/courses/it-en/enroll", follow_redirects=False)
    assert blocked.headers["location"] == "/welcome"

    page = new_client.get("/welcome").text
    assert 'action="/welcome"' in page and 'name="username"' in page
    assert 'href="/courses"' not in page  # no navigation until there is a username
    assert 'action="/exit"' in page

    rejected = new_client.post("/welcome", data={"username": "no spaces"})
    assert rejected.status_code == 422
    assert 'value="no spaces"' in rejected.text and 'aria-invalid="true"' in rejected.text

    response = new_client.post("/welcome", data={"username": "Ana"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/"
    assert "Ana&#39;s languages" in new_client.get("/").text
    # Once set, the welcome page is skipped and can't change the username.
    assert new_client.get("/welcome", follow_redirects=False).headers["location"] == "/"
    new_client.post("/welcome", data={"username": "Other"})
    assert "Ana&#39;s languages" in new_client.get("/").text


def test_welcome_page_in_spanish(new_client):
    page = new_client.get("/welcome", headers={"Accept-Language": "es"}).text
    assert "Te damos la bienvenida a ptili" in page


def test_settings_tracks_unsaved_changes(client):
    client.post("/courses/it-en/enroll")
    page = client.get("/settings").text
    assert page.count("data-track-changes") == 2
    assert page.count('type="button" data-undo hidden') == 2
    assert 'id="unsaved-toast" role="alert" hidden' in page
    assert "save or undo them first" in page
    assert 'id="unsaved-dialog"' not in page


def test_api_docs(client):
    page = client.get("/")
    assert 'href="/docs" target="_blank"' in page.text
    response = client.get("/docs")
    assert response.status_code == 200
    nonce = re.search(r"'nonce-([^']+)'", response.headers["content-security-policy"]).group(1)
    assert response.text.count(f'<script nonce="{nonce}"') == 2
    assert "/openapi.json" in response.text
    assert "/courses/{slug}/enroll" in client.get("/openapi.json").json()["paths"]


def test_exit_stops_the_server(client, monkeypatch):
    calls = []
    monkeypatch.setattr("ptili.routes.pages.shutdown_server", lambda: calls.append(True))
    assert 'action="/exit"' in client.get("/").text
    response = client.post("/exit")
    assert response.status_code == 200
    assert "ptili has stopped" in response.text
    assert calls == [True]


def test_study_edge_cases(client):
    client.post("/courses/it-en/enroll")
    unit_page = client.get("/c/it-en/study?unit=a1-01-greetings")
    assert unit_page.status_code == 200 and 'name="unit" value="a1-01-greetings"' in unit_page.text
    assert client.get("/c/it-en/study?unit=a1-99-nope").status_code == 404
    assert 'name="mode" value="flip"' in client.get("/c/it-en/study?mode=bogus").text
    assert "Session complete" in client.get("/c/it-en/study?done=20&ok=20").text
    assert "No weak words" in client.get("/c/it-en/study?focus=weak").text


def test_invalid_answers_are_rejected(client):
    client.post("/courses/it-en/enroll")
    page = client.get("/c/it-en/study").text
    base = {"card_id": _card_id(page), "s": _session_start(page)}
    assert client.post("/c/it-en/study", data={**base, "mode": "flip"}).status_code == 422
    assert client.post("/c/it-en/study", data={**base, "mode": "choice"}).status_code == 422
    unknown = {**base, "card_id": 99999, "mode": "flip", "rating": 3}
    assert client.post("/c/it-en/study", data=unknown).status_code == 422


def test_choice_answer_without_js_shows_feedback_page(client, session):
    client.post("/courses/it-en/enroll")
    page = client.get("/c/it-en/study?mode=choice").text
    card = session.get(Card, _card_id(page))
    options = {int(v) for v in re.findall(r'name="choice" value="(\d+)"', page)}
    wrong = min(options - {card.item_id})
    response = client.post(
        "/c/it-en/study",
        data={"card_id": card.id, "mode": "choice", "s": _session_start(page), "choice": wrong},
        follow_redirects=False,
    )
    assert response.status_code == 303
    feedback = client.get(response.headers["location"])
    assert feedback.status_code == 200
    assert "Not quite." in feedback.text
    assert "ok=0" in feedback.text and "done=1" in feedback.text


def test_review_page_is_private_to_the_enrollment(client):
    client.post("/courses/it-en/enroll")
    client.post("/courses/es-es-en/enroll")
    page = client.get("/c/it-en/study?mode=typed").text
    response = client.post(
        "/c/it-en/study",
        data={"card_id": _card_id(page), "mode": "typed", "s": _session_start(page), "typed": "x"},
        follow_redirects=False,
    )
    location = response.headers["location"]
    assert client.get(location).status_code == 200
    assert client.get(location.replace("/c/it-en/", "/c/es-es-en/")).status_code == 404
    assert client.get("/c/it-en/study/review/99999").status_code == 404


def test_not_enrolled_and_unknown_pages(client):
    assert client.get("/c/it-en/lessons/no-such-lesson").status_code == 404
    complete = client.post("/c/it-en/lessons/a1-01-essere-avere/complete", data={"done": "true"})
    assert complete.status_code == 409
    assert client.post("/settings/courses/it-en", data={"new_per_day": "5"}).status_code == 409
