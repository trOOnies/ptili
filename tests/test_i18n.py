import pytest

from ptili.i18n import LOCALES, _catalog, negotiate, translate


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, "en"),
        ("", "en"),
        ("es", "es"),
        ("es-AR,es;q=0.9,en;q=0.5", "es"),
        ("en;q=0.4,es;q=0.8", "es"),
        ("fr,de;q=0.9", "en"),  # nothing supported: default
        ("fr,es;q=0.1", "es"),
        ("es;q=abc,en;q=0.5", "en"),  # a malformed weight ranks last
        ("ES-mx", "es"),
    ],
)
def test_negotiate(header, expected):
    assert negotiate(header) == expected


def test_translate_falls_back_to_english_then_to_the_key():
    assert translate("es", "nav.dashboard") != translate("en", "nav.dashboard")
    assert translate("es", "no.such.key") == "no.such.key"
    assert translate("es", "study.summary", done=3, correct=2).count("3") == 1


def test_every_locale_has_the_same_strings():
    keys = set(_catalog("en"))
    for locale in LOCALES:
        assert set(_catalog(locale)) == keys, locale
