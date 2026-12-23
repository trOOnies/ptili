"""Small line drawings for the exercises, for things that have no emoji.

Each one is the inside of a 48x48 SVG, drawn with the text color; ``pain`` marks where it hurts.
"""

_GROUND = '<path class="thin" d="M4 42H44"/>'
# Someone from the waist up, facing us.
_PERSON = '<circle cx="24" cy="12" r="7"/><path d="M9 46V34q0-9 9-9h12q9 0 9 9v12"/>'


def _pain(x: int, y: int) -> str:
    return (
        f'<path class="pain" d="M{x - 5} {y}H{x + 5}M{x} {y - 5}V{y + 5}'
        f'M{x - 4} {y - 4}L{x + 4} {y + 4}M{x - 4} {y + 4}L{x + 4} {y - 4}"/>'
    )


DRAWINGS: dict[str, str] = {
    "push-ups": '<circle cx="9" cy="25" r="4"/><path d="M14 28 43 39M17 29V41"/>'
    '<path class="thin" d="M29 7V21M25 11l4-4 4 4M25 17l4 4 4-4"/>' + _GROUND,
    "plank": '<circle cx="8" cy="28" r="4"/><path d="M13 31 43 38M17 32V40H9"/>'
    '<g class="thin"><circle cx="31" cy="15" r="7"/><path d="M31 15V11M31 8V5M28 5h6"/></g>'
    + _GROUND,
    "squats": '<circle cx="22" cy="8" r="4"/><path d="M21 14 17 28 30 29 26 41H31M20 18H36"/>'
    + _GROUND,
    "sit-ups": '<circle cx="12" cy="17" r="4"/><path d="M14 23 24 39 34 26 40 40M15 25 29 27"/>'
    + _GROUND,
    "pull-ups": '<path class="thin" d="M4 6H44"/><circle cx="24" cy="14" r="4"/>'
    '<path d="M14 6V13L24 21 34 13V6M24 21V34L20 44M24 34 28 44"/>',
    "lunges": '<circle cx="22" cy="8" r="4"/>'
    '<path d="M22 14V27L35 29V41H39M22 27 14 38 5 41M22 18 29 24 34 20"/>' + _GROUND,
    "stretching": '<circle cx="12" cy="29" r="4"/><path d="M16 25 31 18V41H26M18 24 23 39"/>'
    + _GROUND,
    "jumping-jacks": '<circle cx="24" cy="9" r="4"/>'
    '<path d="M24 15V28L12 43M24 28 36 43M24 18 9 7M24 18 39 7"/>',
    "skipping": '<circle cx="24" cy="8" r="4"/>'
    '<path d="M24 14V27L20 37M24 27 28 37M12 23 24 17 36 23"/>'
    '<path class="thin" d="M12 23C-6 51 54 51 36 23"/>',
    "headache": _PERSON + _pain(33, 7),
    "sore-throat": _PERSON + _pain(24, 22),
    "stomach-ache": _PERSON + _pain(24, 38),
    "backache": '<circle cx="13" cy="12" r="6"/>'
    '<path d="M17 19Q31 20 30 32V46M30 32 20 46M19 21 14 34"/>' + _pain(33, 20),
}
