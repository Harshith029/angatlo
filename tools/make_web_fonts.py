"""Cuts her chat page's web fonts (src/angatlo/web_fonts.py) from the Noto Sans fonts the labels use.

Each file keeps its script's characters only, with every layout feature shaping needs, at the width and the
weights web_fonts.py gives it, and it keeps the font's copyright and licence (SIL Open Font License 1.1, also
in label_assets/fonts/OFL-*.txt). Run it from the repository's root after changing a range in
web_fonts.py, then copy the range into chat.css's @font-face rule (a test checks the two agree):

    py -3.11 tools/make_web_fonts.py

It needs fontTools (pip install -e ".[dev]"), which the bot itself does not.
"""
from __future__ import annotations

import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from angatlo.web_fonts import WEB_FONTS, WebFont, code_points  # noqa: E402

LABEL_FONTS = ROOT / "src" / "angatlo" / "label_assets" / "fonts"
STATIC = ROOT / "src" / "angatlo" / "static"
KEPT_NAMES = [0, 1, 2, 3, 4, 5, 6, 13, 14]  # copyright, names and version, and the licence and its address


def cut(font: WebFont) -> Path:
    """The font, cut to its characters, width and weights, written as WOFF next to chat.css."""
    shape = TTFont(LABEL_FONTS / font.source, recalcTimestamp=False)  # its date stays, so a new cut is the same
    options = subset.Options()
    options.layout_features = ["*"]  # Kannada, Telugu and Devanagari need every shaping feature they have
    options.name_IDs = KEPT_NAMES
    options.notdef_outline = True
    options.hinting = False  # phones and Edge draw Noto well without it, and it is a third of the size
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=code_points(font.ranges))
    subsetter.subset(shape)
    lightest, heaviest = font.weights
    weights = font.weights if lightest < heaviest else heaviest  # one weight alone leaves the font no axis
    shape = instantiateVariableFont(shape, {"wdth": font.width, "wght": weights})
    shape.flavor = "woff"
    target = STATIC / font.file
    shape.save(target)
    return target


def main() -> None:
    for font in WEB_FONTS:
        target = cut(font)
        print(f"{target.name}: {target.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
