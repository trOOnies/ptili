import re

import pytest

from ptili.i18n import _catalog
from ptili.models import Setting
from ptili.services.character import GROUPS, LAYERS, PARTS, SLOTS, Character

DEFAULT = Character.load(None)


def _with(**choices) -> Character:
    return Character({**DEFAULT.choices, **choices})


def _drawn(character: Character) -> set[tuple[str, str]]:
    return {(d.layer.part, d.layer.option) for d in character.drawing()}


def test_every_option_can_be_drawn():
    drawn = {(layer.part, layer.option) for layer in LAYERS}
    for name, part in PARTS.items():
        assert part.default in part.options
        if part.colors is None:
            for option in part.options:
                assert option == "none" or (name, option) in drawn, (name, option)
    assert {pixel for layer in LAYERS for row in layer.art for pixel in row} - {"."} <= set(SLOTS)
    assert sorted(name for names in GROUPS.values() for name in names) == sorted(PARTS)


def test_every_option_has_a_name():
    for name, part in PARTS.items():
        assert f"character.{name}" in _catalog("en")
        for option in part.options:
            key = f"color.{option}" if part.colors else f"character.{name}.{option}"
            assert name == "skin" or key in _catalog("en"), key


def test_hats_cover_the_hair():
    def hair(hat):
        return [d for d in _with(hair="short", hat=hat).drawing() if d.layer.part == "hair"]

    assert len(hair("none")) == len(hair("headband")) == 2
    assert len(hair("cap")) == 1  # only what is below the hat
    assert hair("headscarf") == []


@pytest.mark.parametrize("stored", [None, "", "nonsense", "hair=nope&skin=", "x=1&&="])
def test_bad_stored_characters_fall_back_to_the_default(stored):
    assert Character.load(stored) == DEFAULT


def test_the_longest_character_fits_in_a_setting():
    longest = {
        name: max((o for o in part.options if o != part.default), key=len)
        for name, part in PARTS.items()
    }
    stored = _with(**longest).dump()
    assert len(stored) <= Setting.__table__.c.value.type.length
    assert Character.load(stored).choices == longest


def test_edit_the_character(client, session):
    page = client.get("/character").text
    assert page.count("checked>") == len(PARTS)
    assert re.search(r'data-part="hair" data-option="afro"[^>]* hidden>', page)

    choices = {**DEFAULT.choices, "hair": "afro", "skin": "deep", "hat": "headband"}
    response = client.post("/character", data=choices, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/character?saved=1"
    assert session.get(Setting, "character").value == "skin=deep&hair=afro&hat=headband"

    page = client.get("/character?saved=1").text
    assert "Character saved." in page
    assert re.search(r'name="hair" value="afro"\s+checked', page)
    assert not re.search(r'data-part="hair" data-option="afro"[^>]* hidden>', page)
    dashboard = client.get("/").text
    assert f"--skin:{PARTS['skin'].colors['deep']}" in dashboard
    assert 'href="/character"' in dashboard


def test_unknown_options_are_rejected(client, session):
    assert client.post("/character", data={"hair": "tentacles"}).status_code == 422
    assert session.get(Setting, "character") is None


def test_drawing_only_has_the_chosen_options():
    character = _with(glasses="round", beard="full")
    assert _drawn(character) >= {("", ""), ("glasses", "round"), ("beard", "full")}
    assert ("glasses", "sun") not in _drawn(character)
    assert len(character.drawing(every_option=True)) == len(LAYERS)
