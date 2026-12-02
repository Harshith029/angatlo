"""Angatlo's printed guide: one A4 page for JanAI Café helpers and the presentation, with how to start and the
four steps in English, Kannada, Telugu and Hindi, and a QR code that opens the chat.

    python -m angatlo.cli.whatsapp_guide [--number "+91 98765 43210"] [--out FOLDER]

It writes angatlo-guide.pdf, to print, and angatlo-guide.png, to share. The number is the bot's own: given
with --number, or else asked of Meta for the number .env names. The QR code opens https://wa.me/<number> with
nothing typed in, so WhatsApp shows her the suggested first messages, one in each language
(cli/whatsapp_profile.PROMPTS): a typed-in message would hide them. Edge draws the page as it draws her
labels, with the bundled fonts, and nothing is fetched from the internet.

The English steps are the chat guide's own (agent/messages.GUIDE). The Kannada, Telugu and Hindi lines were
written for Angatlo: a speaker of each should read them before they are printed for makers.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import httpx
import segno
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup

from angatlo.adapters.edge_page import Drawing, Drawn, draw_page
from angatlo.adapters.render import css_px
from angatlo.adapters.whatsapp_profile import ProfileClient
from angatlo.cli.whatsapp_profile import LOGO, PROMPTS, whatsapp_config
from angatlo.label_template import ASSET_ORIGIN, FONT_FILES, TEMPLATES
from angatlo.runtime.ports import ServiceError
from angatlo.settings import ConfigError

A4_MM = (210, 297)
SCALE = 2  # the PNG has twice the page's CSS pixels: about 1588 x 2246, sharp on a phone
PDF_NAME, PNG_NAME = "angatlo-guide.pdf", "angatlo-guide.png"
FITS = ".page, section"  # the page, and each language's box, must hold all their text
# A number with its country code, as people write one: "+91 98765 43210", "+1 555-178-5711", "0091 98765 43210".
# Country codes never start with 0, so "098765 43210" is a number without one.
PHONE = re.compile(r"(?:\+|00)\s*([1-9][\d\s().-]*)")
MIN_DIGITS, MAX_DIGITS = 8, 15  # a number with its country code; E.164 allows at most 15 digits
QR_ERROR = "m"  # QR error correction "M": still reads with 15% of it smudged or folded
QR_BORDER = 2  # white modules around the code, inside its own white box
PROMPT = "{prompt}"
ZWNJ = "‌"  # zero-width non-joiner: keeps an English word's letters apart, as people write them

TAGLINE = "Get your food label right and sell online, on WhatsApp."
LANGUAGES = "Speak or type in English, ಕನ್ನಡ, తెలుగు or हिन्दी."
SCAN = "Scan to open the chat"
FOOTER = "Angatlo keeps your photos and answers only to help you. Send /delete any time to delete them."


@dataclass(frozen=True)
class GuideText:
    language: str  # Sarvam's code (languages.py)
    heading: str  # the language's name for itself
    start: str  # how to begin; {prompt} is this language's suggested first message
    steps: tuple[str, ...]
    commands: str


TEXTS = (
    GuideText(
        "en-IN", "English",
        "Scan the code. In WhatsApp, tap “{prompt}”, or send hi.",
        ("Send clear photos of your label: the front, the back and every side with writing.",
         "Answer my questions by voice note or text, in your own language, or tap the buttons.",
         "Check the corrected label I make, and approve it.",
         "I check your online listing against ONDC's rules."),
        "Any time: /help shows this again, /helper brings a JanAI Café helper, /delete deletes your data."),
    GuideText(
        "kn-IN", "ಕನ್ನಡ",
        "ಕೋಡ್ ಸ್ಕ್ಯಾನ್ ಮಾಡಿ. WhatsApp ನಲ್ಲಿ “{prompt}” ಒತ್ತಿ, ಅಥವಾ ಕನ್ನಡದಲ್ಲಿ ಏನಾದರೂ ಬರೆಯಿರಿ.",
        (f"ನಿಮ್ಮ ಲೇಬಲ್{ZWNJ}ನ ಸ್ಪಷ್ಟ ಫೋಟೋಗಳನ್ನು ಕಳುಹಿಸಿ: ಮುಂಭಾಗ, ಹಿಂಭಾಗ ಮತ್ತು ಬರಹ ಇರುವ ಪ್ರತಿಯೊಂದು ಬದಿ.",
         "ನನ್ನ ಪ್ರಶ್ನೆಗಳಿಗೆ ವಾಯ್ಸ್ ನೋಟ್ ಅಥವಾ ಟೈಪ್ ಮಾಡಿ, ನಿಮ್ಮ ಭಾಷೆಯಲ್ಲೇ ಉತ್ತರಿಸಿ, ಅಥವಾ ಬಟನ್ ಒತ್ತಿ.",
         "ನಾನು ಸರಿಪಡಿಸಿದ ಲೇಬಲ್ ನೋಡಿ, ಒಪ್ಪಿಗೆ ನೀಡಿ.",
         f"ನಿಮ್ಮ ಆನ್{ZWNJ}ಲೈನ್ ಲಿಸ್ಟಿಂಗ್ ಅನ್ನು ONDC ನಿಯಮಗಳ ಪ್ರಕಾರ ನಾನು ಪರಿಶೀಲಿಸುತ್ತೇನೆ."),
        "ಯಾವಾಗ ಬೇಕಾದರೂ: /help ಈ ಮಾರ್ಗದರ್ಶಿ, /helper JanAI Café ಸಹಾಯಕರು, /delete ನಿಮ್ಮ ಡೇಟಾ ಅಳಿಸಲು."),
    GuideText(
        "te-IN", "తెలుగు",
        "కోడ్ స్కాన్ చేయండి. WhatsApp లో “{prompt}” నొక్కండి, లేదా తెలుగులో ఏదైనా రాయండి.",
        ("మీ లేబుల్ స్పష్టమైన ఫోటోలు పంపండి: ముందు వైపు, వెనుక వైపు, రాత ఉన్న ప్రతి వైపు.",
         f"నా ప్రశ్నలకు వాయిస్ నోట్ లేదా టెక్స్ట్{ZWNJ}తో, మీ భాషలోనే జవాబు ఇవ్వండి, లేదా బటన్లు నొక్కండి.",
         f"నేను సరిచేసిన లేబుల్{ZWNJ}ను చూసి, ఆమోదించండి.",
         f"మీ ఆన్{ZWNJ}లైన్ లిస్టింగ్{ZWNJ}ను ONDC నియమాల ప్రకారం నేను తనిఖీ చేస్తాను."),
        "ఎప్పుడైనా: /help ఈ గైడ్, /helper JanAI Café సహాయకులు, /delete మీ డేటా తొలగించడానికి."),
    GuideText(
        "hi-IN", "हिन्दी",
        "कोड स्कैन करें। WhatsApp में “{prompt}” दबाएँ, या हिन्दी में कुछ भी लिखें।",
        ("अपने लेबल की साफ़ फ़ोटो भेजें: आगे, पीछे और हर वह तरफ़ जिस पर कुछ लिखा है।",
         "मेरे सवालों का जवाब वॉइस नोट या टेक्स्ट में, अपनी भाषा में दें, या बटन दबाएँ।",
         "सुधारा हुआ लेबल देखें और उसे मंज़ूर करें।",
         "आपकी ऑनलाइन लिस्टिंग ONDC के नियमों पर जाँची जाती है।"),
        "कभी भी: /help यह गाइड, /helper JanAI Café सहायक, /delete अपना डेटा मिटाने के लिए।"),
)


@dataclass(frozen=True)
class _Block:
    """One language's box on the page."""

    lang: str  # the HTML lang: "kn" for kn-IN
    heading: str
    before: str  # the start line around her suggested first message, which is printed in bold
    prompt: str
    after: str
    steps: tuple[str, ...]
    commands: str


_ENV = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=True, undefined=StrictUndefined,
                   trim_blocks=True, lstrip_blocks=True)
DrawPage = Callable[[Drawing], Drawn]


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None,
         http: httpx.Client | None = None, draw: DrawPage = draw_page) -> int:
    parser = argparse.ArgumentParser(prog="python -m angatlo.cli.whatsapp_guide",
                                     description="Make Angatlo's printed guide: one A4 page with a QR code to the chat.")
    parser.add_argument("--number", help="the bot's WhatsApp number with its country code, as people should read "
                                         "it; by default Meta is asked for the number .env names")
    parser.add_argument("--out", type=Path, default=Path(), help="the folder to write the PDF and the PNG in")
    args = parser.parse_args(argv)
    try:
        number = args.number or _number_from_meta(env, http)
        link = chat_link(number)
        drawn = draw(Drawing(guide_page(number), css_px(A4_MM[0]), css_px(A4_MM[1]), scale=SCALE, pdf=True,
                             fits=FITS))
    except (ValueError, ConfigError, ServiceError, OSError) as error:
        print(f"{str(error).rstrip('.')}. Nothing was written.")
        return 2
    return _write(args.out, drawn, link)


def chat_link(number: str) -> str:
    """The wa.me link that opens a chat with `number`: its digits, country code first, and nothing typed in."""
    written = PHONE.fullmatch(number.strip())
    digits = re.sub(r"\D", "", written.group(1)) if written else ""
    if not MIN_DIGITS <= len(digits) <= MAX_DIGITS:
        raise ValueError(f"{number!r} is not a phone number with its country code, like +91 98765 43210")
    return f"https://wa.me/{digits}"


def qr_svg(link: str) -> str:
    return segno.make_qr(link, error=QR_ERROR).svg_inline(scale=1, border=QR_BORDER, omitsize=True)


def guide_page(number: str) -> str:
    """The whole page, ready for Edge. The logo and the QR code are drawn inline, so the page needs only the
    bundled fonts."""
    return _ENV.get_template("whatsapp_guide.html").render(
        origin=ASSET_ORIGIN, fonts=FONT_FILES, logo=Markup(LOGO.read_text(encoding="utf-8")),
        qr=Markup(qr_svg(chat_link(number))), number=number.strip(), tagline=TAGLINE, languages=LANGUAGES,
        scan=SCAN, blocks=[_block(text) for text in TEXTS], footer=FOOTER)


def _block(text: GuideText) -> _Block:
    before, _, after = text.start.partition(PROMPT)
    return _Block(text.language.split("-")[0], text.heading, before, PROMPTS[text.language], after, text.steps,
                  text.commands)


def _number_from_meta(env: Mapping[str, str] | None, http: httpx.Client | None) -> str:
    with contextlib.closing(ProfileClient(whatsapp_config(env), http)) as client:
        number = client.number().display_number
    if not number:
        raise ValueError("Meta did not say the number: give it with --number")
    return number


def _write(out: Path, drawn: Drawn, link: str) -> int:
    pdf, png = out / PDF_NAME, out / PNG_NAME
    try:
        out.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(drawn.pdf)
        png.write_bytes(drawn.picture)
    except OSError as error:
        print(f"The guide could not be written to {out}: {error.strerror or type(error).__name__}.")
        return 2
    print(f"Wrote {pdf}, to print, and {png}, to share. Its QR code opens {link}.")
    return 0


if __name__ == "__main__":
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # a folder's name may be in any script
    sys.exit(main())
