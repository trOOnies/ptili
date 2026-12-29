"""The learner's character: a small human in the style of an 8-bit platformer.

The sprite is 16x24 pixels, drawn as text: each letter is a color slot of ``Layer`` art and
"." is transparent. A character is a choice for each part (``PARTS``): colors fill the slots,
shapes pick which layers are drawn. Layers are stacked in ``LAYERS`` order.
"""

import re
from dataclasses import dataclass
from functools import cache
from typing import Literal
from urllib.parse import parse_qsl, urlencode

from pydantic import create_model

WIDTH, HEIGHT = 16, 24

SKIN = {
    "porcelain": "#ffe0cc",
    "light": "#f7c9a4",
    "beige": "#e8b088",
    "tan": "#d0925f",
    "bronze": "#b0713f",
    "brown": "#8c5430",
    "dark": "#683c24",
    "deep": "#48291b",
}
HAIR = {
    "black": "#2c2a35",
    "dark-brown": "#4f3222",
    "brown": "#85522c",
    "auburn": "#9e3b22",
    "ginger": "#dc7228",
    "blonde": "#efc050",
    "grey": "#9a9ca6",
    "white": "#ecedf2",
    "pink": "#f078ac",
    "purple": "#8a52cc",
    "blue": "#3f78e0",
    "green": "#3da35a",
}
EYES = {
    "dark": "#26202c",
    "brown": "#7a4420",
    "hazel": "#a0782a",
    "green": "#2c8a48",
    "blue": "#2a6ed0",
    "grey": "#6c7684",
}
CLOTHES = {
    "red": "#d83a34",
    "orange": "#ee8430",
    "yellow": "#f2c636",
    "green": "#48a03c",
    "teal": "#229a94",
    "blue": "#3468d4",
    "purple": "#8448c0",
    "pink": "#ec72a4",
    "brown": "#865a38",
    "black": "#3a3a48",
    "grey": "#8c909c",
    "white": "#f0f0f4",
}


@dataclass(frozen=True)
class Part:
    name: str
    options: tuple[str, ...]
    default: str
    colors: dict[str, str] | None = None  # for color parts: option -> hex


def _color(name: str, colors: dict[str, str], default: str) -> Part:
    return Part(name, tuple(colors), default, colors)


PARTS = {
    part.name: part
    for part in (
        _color("skin", SKIN, "tan"),
        _color("eyes", EYES, "dark"),
        Part(
            "hair",
            (
                "none",
                "short",
                "parted",
                "spiky",
                "curly",
                "afro",
                "bob",
                "long",
                "ponytail",
                "bun",
                "mohawk",
            ),
            "short",
        ),
        _color("hair_color", HAIR, "dark-brown"),
        Part("beard", ("none", "stubble", "moustache", "goatee", "full"), "none"),
        Part("glasses", ("none", "round", "square", "sun"), "none"),
        Part("hat", ("none", "cap", "beanie", "headband", "headscarf", "crown"), "none"),
        _color("hat_color", CLOTHES, "red"),
        Part("top", ("tshirt", "striped", "hoodie", "jacket", "overalls", "tank"), "tshirt"),
        _color("top_color", CLOTHES, "green"),
        Part("bottom", ("trousers", "shorts", "skirt", "long-skirt"), "trousers"),
        _color("bottom_color", CLOTHES, "blue"),
        _color("shoes_color", CLOTHES, "brown"),
    )
}

# The editor's sections.
GROUPS = {
    "face": ("skin", "eyes", "beard", "glasses"),
    "hair": ("hair", "hair_color"),
    "hat": ("hat", "hat_color"),
    "clothes": ("top", "top_color", "bottom", "bottom_color", "shoes_color"),
}

# Color slots: letter -> (part, shaded) or a fixed color.
SLOTS: dict[str, tuple[str, bool] | str] = {
    "S": ("skin", False),
    "s": ("skin", True),
    "E": ("eyes", False),
    "H": ("hair_color", False),
    "h": ("hair_color", True),
    "C": ("hat_color", False),
    "c": ("hat_color", True),
    "T": ("top_color", False),
    "t": ("top_color", True),
    "P": ("bottom_color", False),
    "p": ("bottom_color", True),
    "B": ("shoes_color", False),
    "b": ("shoes_color", True),
    "K": "#1c1a26",  # outline
    "W": "#ffffff",
    "M": "#a8443e",  # mouth
    "G": "#f6cc3c",  # gold
    "R": "#a82a3c",  # red frames
    "D": "#343446",  # dark lenses
}


# Hats that cover the hair above the hat line, and the one that covers all of it.
HATS = ("cap", "beanie", "headscarf", "crown")
SCARF = ("headscarf",)


@dataclass(frozen=True)
class Layer:
    part: str  # the shape part it belongs to, or "" when it is always drawn
    option: str
    top: int  # first row
    art: tuple[str, ...]
    hidden_by: tuple[str, ...] = ()  # hats that cover it


def _layer(part: str, option: str, top: int, art: str, hidden_by: tuple[str, ...] = ()) -> Layer:
    rows = tuple(art.split())
    assert all(len(row) == WIDTH for row in rows), (part, option, rows)
    assert top + len(rows) <= HEIGHT, (part, option)
    return Layer(part, option, top, rows, hidden_by)


def _hair(option: str, top: int, art: str) -> list[Layer]:
    """Front hair, split at the hat line (row 5)."""
    rows = art.split()
    cut = max(0, 5 - top)
    layers = []
    if rows[:cut]:
        layers.append(_layer("hair", option, top, " ".join(rows[:cut]), HATS))
    if rows[cut:]:
        layers.append(_layer("hair", option, top + cut, " ".join(rows[cut:]), SCARF))
    return layers


LAYERS: list[Layer] = [
    # ---- hair behind the body
    _layer(
        "hair",
        "long",
        5,
        """
        ..KHHHHHHHHHHK..
        ..KHHHHHHHHHHK..
        ..KHHHHHHHHHHK..
        ..KHHHHHHHHHHK..
        ..KHHHHHHHHHHK..
        ..KHHHHHHHHHHK..
        .KHHHHHHHHHHHHK.
        .KHHHHHHHHHHHHK.
        .KHHhHHHHHHhHHK.
        .KhHhHHHHHHhHhK.
        ..KKKKKKKKKKKK..
        """,
        SCARF,
    ),
    # ---- body
    _layer(
        "",
        "",
        2,
        """
        .....KKKKKK.....
        ....KSSSSSSK....
        ...KSSSSSSSSK...
        ...KSSSSSSSSK...
        ..KSSSSSSSSSSK..
        ..KSSWESSWESSK..
        ..KsSWESSWESsK..
        ...KSSSSSSSSK...
        ...KsSSMMSSsK...
        ....KKssssKK....
        ....KSSssSSK....
        ...KSSSSSSSSK...
        ..KSSSSSSSSSSK..
        ..KSKSSSSSSKSK..
        ..KSKSSSSSSKSK..
        ..KSKSSSSSSKSK..
        ...KKSSSSSSKK...
        ....KSSKKSSK....
        ....KSSKKSSK....
        ....KSSKKSSK....
        ...KBBBKKBBBK...
        ...KbbbKKbbbK...
        """,
    ),
    # ---- facial hair
    _layer("beard", "stubble", 9, "...KsSSSSSSsK... ...KssSMMSssK... ....KKssssKK...."),
    _layer("beard", "moustache", 9, ".....HHHHHH..... .....H.MM.H....."),
    _layer("beard", "goatee", 9, "......HHHH...... ......HMMH...... ......HHHH......"),
    _layer(
        "beard",
        "full",
        8,
        """
        ...H........H...
        ...HHHHHHHHHH...
        ...KHHHMMHHHK...
        ....KHHHHHHK....
        .....KhhhhK.....
        """,
    ),
    # ---- bottoms
    _layer(
        "bottom",
        "trousers",
        17,
        """
        ....KPPPPPPK....
        ....KPPPPPPK....
        ....KPPKKPPK....
        ....KPpKKPpK....
        ....KPpKKPpK....
        """,
    ),
    _layer("bottom", "shorts", 17, "....KPPPPPPK.... ....KPPPPPPK.... ....KPpKKPpK...."),
    _layer(
        "bottom",
        "skirt",
        17,
        """
        ....KPPPPPPK....
        ...KPPpPPpPPK...
        ...KPPpPPpPPK...
        ...KKKKKKKKKK...
        """,
    ),
    _layer(
        "bottom",
        "long-skirt",
        17,
        """
        ....KPPPPPPK....
        ....KPPpPPPK....
        ...KPPpPPpPPK...
        ...KPPpPPpPPK...
        ...KPpPPPPpPK...
        ...KKKKKKKKKK...
        """,
    ),
    # ---- tops
    _layer(
        "top",
        "tshirt",
        12,
        """
        ....KTTssTTK....
        ...KTTTTTTTTK...
        ..KTTTTTTTTTTK..
        ..KtKTTTTTTKtK..
        ....KTTTTTTK....
        ....KttttttK....
        """,
    ),
    _layer(
        "top",
        "striped",
        12,
        """
        ....KTTssTTK....
        ...KTTTTTTTTK...
        ..KWWWWWWWWWWK..
        ..KTKTTTTTTKTK..
        ..KWKWWWWWWKWK..
        ....KTTTTTTK....
        """,
    ),
    _layer(
        "top",
        "hoodie",
        11,
        """
        ...KtKssssKtK...
        ...KttTssTttK...
        ...KTTWTTWTTK...
        ..KTTTWTTWTTTK..
        ..KTKTTTTTTKTK..
        ..KtKTttttTKtK..
        ....KTttttTK....
        """,
    ),
    _layer(
        "top",
        "jacket",
        12,
        """
        ....KtTWWTtK....
        ...KTTtWWtTTK...
        ..KTTTtWWtTTTK..
        ..KTKTtWWtTKTK..
        ..KtKTTWWTTKtK..
        ....KTTWWTTK....
        """,
    ),
    _layer(
        "top",
        "overalls",
        12,
        """
        ....KTPssPTK....
        ...KTTPTTPTTK...
        ..KTTTPPPPTTTK..
        ..KtKTGPPGTKtK..
        ....KPPPPPPK....
        ....KPPPPPPK....
        """,
    ),
    _layer(
        "top",
        "tank",
        12,
        """
        ....KSTssTSK....
        ...KSSTTTTSSK...
        ..KSSKTTTTKSSK..
        ..KSKTTTTTTKSK..
        ....KTTTTTTK....
        ....KttttttK....
        """,
    ),
    # ---- hair in front
    *_hair(
        "short",
        1,
        """
        .....KKKKKK.....
        ....KHHHHHHK....
        ...KHHHHHHHHK...
        ..KHHHHHHHHHHK..
        ..KHHHhHHhHHHK..
        ..KHhS....ShHK..
        """,
    ),
    *_hair(
        "parted",
        1,
        """
        .....KKKKKK.....
        ....KHHHhHHK....
        ...KHHHhHHHHK...
        ..KHHHhHHHHHHK..
        ..KHHhSSHHHHHK..
        ..KHh....ShHHK..
        ..KH........HK..
        """,
    ),
    *_hair(
        "spiky",
        0,
        """
        ...K..KK..KK....
        ..KHKKHHKKHHKK..
        ..KHHHHHHHHHHK..
        .KHHHHHHHHHHHHK.
        ..KHHHHHHHHHHK..
        ..KHhHHhHHhHHK..
        ..KhS.h..h.ShK..
        """,
    ),
    *_hair(
        "curly",
        0,
        """
        .....KK.KKK.....
        ...KKHHKHHHKK...
        ..KHHhHHHhHHHK..
        .KHhHHHhHHHhHHK.
        .KHHHhHHHhHHHHK.
        .KHhHHHhHHHhHhK.
        .KHHH.H..H.HHHK.
        ..KHh......hHK..
        """,
    ),
    *_hair(
        "afro",
        0,
        """
        ....KKKKKKKK....
        ..KKHHHHHHHHKK..
        .KHHHHhHHHHhHHK.
        .KHhHHHHHhHHHHK.
        KHHHHHhHHHHHHhHK
        KHHhHHHHHHhHHHHK
        KHHHH......HHHHK
        KHhH........HhHK
        .KHH........HHK.
        ..KK........KK..
        """,
    ),
    *_hair(
        "bob",
        1,
        """
        .....KKKKKK.....
        ....KHHHHHHK....
        ...KHHHHHHHHK...
        ..KHHHHHHHHHHK..
        .KHHHHHHHHHHHHK.
        .KHHHHHHHHHHHHK.
        .KHHh......hHHK.
        .KHH........HHK.
        .KHHH......HHHK.
        .KhHH......HHhK.
        ..KKK......KKK..
        """,
    ),
    *_hair(
        "long",
        1,
        """
        .....KKKKKK.....
        ....KHHHhHHK....
        ...KHHHhHHHHK...
        ..KHHHhHHHHHHK..
        ..KHHhSSHHHHHK..
        ..KHh....ShHHK..
        ..KH........HK..
        ..KH........HK..
        ..KHH......HHK..
        ..KHH......HHK..
        """,
    ),
    *_hair(
        "ponytail",
        1,
        """
        .....KKKKKK.....
        ....KHHHHHHK....
        ...KHHHHHHHHK...
        ..KHHhHHHHhHHK..
        ..KHhHHSSHHhHK..
        ..KHh......hHK..
        """,
    ),
    *_hair(
        "bun",
        0,
        """
        .....KHHHHK.....
        .....KHhhHK.....
        ....KKHHHHKK....
        ...KHHHHHHHHK...
        ..KHHhHHHHhHHK..
        ..KHhHHSSHHhHK..
        ..KHh......hHK..
        """,
    ),
    *_hair(
        "mohawk",
        0,
        """
        ......KHHK......
        .....KHHHHK.....
        .....KHHHHK.....
        .....KHhhHK.....
        ......HHHH......
        ......hHHh......
        """,
    ),
    _layer(
        "hair",
        "ponytail",
        4,
        """
        .............KK.
        .............HHK
        .............HHK
        ............KHHK
        ............KHHK
        ............KHHK
        ............KhHK
        ............KhK.
        .............K..
        """,
        SCARF,
    ),
    # ---- glasses
    _layer(
        "glasses", "round", 6, ".....GG..GG..... ...GGWEGGWEGG... .....WE..WE..... .....GG..GG....."
    ),
    _layer("glasses", "square", 7, "...RRWERRWERR... ....RWE..WER.... ....RRR..RRR...."),
    _layer("glasses", "sun", 7, "..KKKKKKKKKKKK.. ...KWDDKKWDDK... ....KKK..KKK...."),
    # ---- hats
    _layer(
        "hat",
        "cap",
        0,
        """
        .....KKKKKK.....
        ...KKCCCCCCKK...
        ..KCCCCWWCCCCK..
        ..KCCCCWWCCCCK..
        ..KCCCCCCCCCCK..
        ..KccccccccccK..
        ..KKKKKKKKKKKK..
        """,
    ),
    _layer(
        "hat",
        "beanie",
        0,
        """
        ......KWWK......
        ....KKCCCCKK....
        ...KCCCCCCCCK...
        ..KCCCCCCCCCCK..
        ..KCcCcCcCcCcK..
        ..KCcCcCcCcCcK..
        ...KKKKKKKKKK...
        """,
    ),
    _layer("hat", "headband", 5, "..KCCCCCCCCCCK.. ..KccccccccccK.."),
    _layer(
        "hat",
        "headscarf",
        1,
        """
        .....KKKKKK.....
        ....KCCCCCCK....
        ...KCCCCCCCCK...
        ..KCCCCCCCCCCK..
        ..KCCccccccCCK..
        .KCCc......cCCK.
        .KCC........CCK.
        .KCC........CCK.
        .KCCc......cCCK.
        ..KCCc....cCCK..
        ..KCCCccccCCCK..
        ...KCCCCCCCCK...
        ....KKcCCcKK....
        """,
    ),
    _layer(
        "hat",
        "crown",
        0,
        """
        ...K..KKKK..K...
        ..KGKKGGGGKKGK..
        ..KGGKGCCGKGGK..
        ..KGGGGGGGGGGK..
        ..KGCGGCCGGCGK..
        ..KKKKKKKKKKKK..
        """,
    ),
]


def shade(color: str) -> str:
    """A darker step of a color, for folds and shadows."""
    factors = (0.74, 0.7, 0.78)  # cooler as it gets darker
    channels = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{round(c * f):02x}" for c, f in zip(channels, factors, strict=True))


def _fill(slot: str) -> str:
    color = SLOTS[slot]
    if isinstance(color, str):
        return color
    part, shaded = color
    return f"var(--{part}{'-shade' if shaded else ''})"


@cache
def _paths(layer: Layer) -> tuple[tuple[str, str], ...]:
    """The layer as SVG: a (fill, path data) pair per color, one box per run of pixels."""
    boxes: dict[str, list[str]] = {}
    for y, row in enumerate(layer.art, start=layer.top):
        for run in re.finditer(r"([^.])\1*", row):
            width = run.end() - run.start()
            boxes.setdefault(run[1], []).append(f"M{run.start()} {y}h{width}v1h-{width}z")
    return tuple((_fill(slot), "".join(data)) for slot, data in boxes.items())


@dataclass(frozen=True)
class DrawnLayer:
    layer: Layer
    paths: tuple[tuple[str, str], ...]
    visible: bool


@dataclass(frozen=True)
class Character:
    choices: dict[str, str]

    @classmethod
    def load(cls, stored: str | None) -> "Character":
        """From the stored setting; missing or unknown choices get the default."""
        data = dict(parse_qsl(stored or ""))
        return cls(
            {
                name: data[name] if data.get(name) in part.options else part.default
                for name, part in PARTS.items()
            }
        )

    def dump(self) -> str:
        """Only what differs from the default, to fit in a setting."""
        return urlencode({n: v for n, v in self.choices.items() if v != PARTS[n].default})

    @property
    def style(self) -> str:
        """The chosen colors, as CSS custom properties for the paths' fills."""
        colors = {n: p.colors[self.choices[n]] for n, p in PARTS.items() if p.colors}
        return ";".join(f"--{n}:{c};--{n}-shade:{shade(c)}" for n, c in colors.items())

    def _visible(self, layer: Layer) -> bool:
        chosen = not layer.part or self.choices[layer.part] == layer.option
        return chosen and self.choices["hat"] not in layer.hidden_by

    def drawing(self, every_option: bool = False) -> list[DrawnLayer]:
        """The layers to draw; ``every_option`` adds the hidden ones, for the editor."""
        layers = [DrawnLayer(layer, _paths(layer), self._visible(layer)) for layer in LAYERS]
        return [drawn for drawn in layers if drawn.visible or every_option]


# The editor's form: each part must be one of its options.
CharacterForm = create_model(
    "CharacterForm",
    **{name: (Literal[part.options], part.default) for name, part in PARTS.items()},
)
