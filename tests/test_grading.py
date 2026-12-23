import pytest

from ptili.services.grading import Verdict, grade_typed, levenshtein, normalize, strip_accents
from ptili.services.srs import Rating


@pytest.mark.parametrize(
    ("text", "lang", "expected"),
    [
        ("  Il Pane ", "it", "pane"),
        ("l'acqua", "it", "acqua"),
        ("l’acqua", "it", "acqua"),
        ("el agua", "es", "agua"),
        ("el agua", "es-419", "agua"),  # regional variants share the rules
        ("la casa", "es-ES", "casa"),
        ("¿Cómo estás?", "es", "cómo estás"),
        ("to eat", "en", "eat"),
        ("you (formal)", "en", "you"),
        ("the", "en", "the"),  # a lone article is kept
        ("la", "it", "la"),
    ],
)
def test_normalize(text, lang, expected):
    assert normalize(text, lang) == expected


def test_strip_accents_and_levenshtein():
    assert strip_accents("perché è così") == "perche e cosi"
    assert levenshtein("formaggio", "formagio") == 1
    assert levenshtein("", "abc") == 3


def test_exact_and_alternative_answers():
    grade = grade_typed("thanks", ["thank you", "thanks"], "en")
    assert grade.verdict == Verdict.CORRECT
    assert grade.rating == Rating.GOOD
    assert grade.expected == "thanks"


def test_article_is_optional_both_ways():
    assert grade_typed("pane", ["il pane"], "it").verdict == Verdict.CORRECT
    assert grade_typed("the bread", ["bread"], "en").verdict == Verdict.CORRECT


def test_missing_accent_is_close():
    grade = grade_typed("caffe", ["il caffè"], "it")
    assert grade.verdict == Verdict.CLOSE
    assert grade.rating == Rating.HARD
    assert grade.expected == "il caffè"


def test_one_typo_is_close_only_for_longer_words():
    assert grade_typed("formagio", ["il formaggio"], "it").verdict == Verdict.CLOSE
    # "tre" vs "tra": one letter, but in a short word that's a different word.
    assert grade_typed("tra", ["tre"], "it").verdict == Verdict.WRONG


def test_wrong_and_empty_answers():
    assert grade_typed("vino", ["il pane"], "it").verdict == Verdict.WRONG
    grade = grade_typed("   ", ["il pane"], "it")
    assert grade.verdict == Verdict.WRONG
    assert grade.rating == Rating.AGAIN


def test_no_accepted_answers_is_an_error():
    with pytest.raises(ValueError):
        grade_typed("x", [], "en")


def test_chinese_and_japanese_ignore_spacing():
    assert normalize("nǐ hǎo", "zh") == normalize("nǐhǎo", "zh")
    assert grade_typed("kon'nichiwa", ["konnichiwa"], "ja").verdict == Verdict.CORRECT
    assert grade_typed("ni hao", ["nǐ hǎo"], "zh").verdict == Verdict.CLOSE


@pytest.mark.parametrize(
    ("answer", "accepted", "lang"),
    [("pomme", ["la pomme"], "fr"), ("Apfel", ["der Apfel"], "de"), ("maçã", ["a maçã"], "pt")],
)
def test_articles_are_optional_in_new_languages(answer, accepted, lang):
    assert grade_typed(answer, accepted, lang).verdict == Verdict.CORRECT
