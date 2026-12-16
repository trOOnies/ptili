import re

from sqlalchemy import select

from ptili.models import Card, Enrollment, LessonProgress


def _card_id(html: str) -> int:
    return int(re.search(r'name="card_id" value="(\d+)"', html).group(1))


def _session_start(html: str) -> int:
    return int(re.search(r'name="s" value="(\d+)"', html).group(1))


def test_pages_render(client):
    for url in ("/", "/courses", "/settings", "/c/it-en"):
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


def test_cross_site_post_is_blocked(client):
    response = client.post("/courses/it-en/enroll", headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403
    response = client.post("/courses/it-en/enroll", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    response = client.post(
        "/courses/it-en/enroll", headers={"Sec-Fetch-Site": "same-origin"}, follow_redirects=False
    )
    assert response.status_code == 303


def test_enroll_two_courses_and_study_one(client, session):
    assert client.post("/courses/it-en/enroll").status_code == 200
    assert client.post("/courses/es-en/enroll").status_code == 200
    dashboard = client.get("/").text
    assert (
        "Italian for English speakers" in dashboard and "Spanish for English speakers" in dashboard
    )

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
    assert cards("es-en") == []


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
    client.post("/courses/es-en/enroll")
    page = client.get("/c/es-en/study?mode=typed").text
    response = client.post(
        "/c/es-en/study",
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
    assert data["next_url"].startswith("/c/es-en/study?mode=typed")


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


def test_settings_change_interface_language_and_theme(client):
    client.post("/settings", data={"ui_locale": "es", "theme": "dark"})
    page = client.get("/").text
    assert '<html lang="es">' in page
    assert '<meta name="color-scheme" content="dark">' in page
    assert "Tus idiomas" in page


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
    assert "/courses/it-en/enroll" in page and "/courses/es-en/enroll" in page
    assert "/courses/en-es/enroll" not in page
    client.post("/settings", data={"ui_locale": "es", "theme": "system"})
    page = client.get("/courses").text
    assert "/courses/en-es/enroll" in page
    assert "/courses/it-en/enroll" not in page


def test_interface_language_from_dropdown(client):
    client.post(
        "/settings", data={"ui_locale": "other", "ui_locale_other": "es", "theme": "system"}
    )
    assert '<html lang="es">' in client.get("/").text
    page = client.get("/settings").text
    assert re.search(r'value="other" checked', page)
    assert re.search(r'<option value="es" lang="es" selected', page)
    response = client.post("/settings", data={"ui_locale": "other", "theme": "system"})
    assert response.status_code == 422


def test_name_setting(client):
    client.post("/settings", data={"ui_locale": "en", "theme": "system", "name": "  Ana "})
    assert 'value="Ana"' in client.get("/settings").text
    assert "Ana&#39;s languages" in client.get("/").text
    client.post("/settings", data={"ui_locale": "en", "theme": "system", "name": ""})
    assert "Your languages" in client.get("/").text
    response = client.post(
        "/settings", data={"ui_locale": "en", "theme": "system", "name": "x" * 65}
    )
    assert response.status_code == 422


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
    client.post("/courses/es-en/enroll")
    page = client.get("/c/it-en/study?mode=typed").text
    response = client.post(
        "/c/it-en/study",
        data={"card_id": _card_id(page), "mode": "typed", "s": _session_start(page), "typed": "x"},
        follow_redirects=False,
    )
    location = response.headers["location"]
    assert client.get(location).status_code == 200
    assert client.get(location.replace("/c/it-en/", "/c/es-en/")).status_code == 404
    assert client.get("/c/it-en/study/review/99999").status_code == 404


def test_not_enrolled_and_unknown_pages(client):
    assert client.get("/c/it-en/lessons/no-such-lesson").status_code == 404
    complete = client.post("/c/it-en/lessons/a1-01-essere-avere/complete", data={"done": "true"})
    assert complete.status_code == 409
    assert client.post("/settings/courses/it-en", data={"new_per_day": "5"}).status_code == 409
