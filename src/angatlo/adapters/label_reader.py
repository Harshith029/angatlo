"""What every label reader shares: the fields to copy, the instructions, and a strict reading of the reply.

ADR 0001: the AI only reads; the rules decide. So a reader copies and never judges, and the costly
mistake is a false pass: the rules calling an item fine when it is not. Hence:
- the instructions forbid guessing, completing, correcting or translating;
- a field that comes back as the wrong kind of value is dropped and its item marked "unreadable";
- a reader may mark items unreadable itself, and Sarvam's low-confidence fields count as unreadable.
An unreadable item becomes a retake or a helper's job, never a pass. Two things are not doubts: a null
part of an additive is simply not printed, as a missing field is; and the languages are a judgement,
not copied text, so when the ingredients, nutrition and allergen text read are in English, the label
counts as using English whatever the reader guessed.

Every reader (Gemini, Sarvam, and Lyzr if its credits come) implements the LabelReader port with
these same fields, so the bake-off compares readers and nothing else.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from angatlo.adapters.http import base_type
from angatlo.models import Additive, LabelReading
from angatlo.rules.items import ITEM_KEYS
from angatlo.runtime.ports import Media, PermanentError

MAX_PHOTOS = 8  # the sides of one pack; more is a mistake or abuse, and each photo costs money
MAX_TEXT = 2000  # characters per field; a reader that loops must not flood the rules
MAX_ENTRIES = 100  # list entries per field
REPLY_LIMIT = 2 * 1024 * 1024  # bytes; a reading's JSON is a few kilobytes, so anything this big is a fault
# The label counts as using English when this text, read surely, holds enough English and hardly any other
# script than English or Devanagari (Hindi's): the name, address and weight do not count, as they are often
# in English letters on a label otherwise in Kannada or Telugu.
ENGLISH_FIELDS = ("ingredients", "nutrition_text", "allergen_statement")
ENGLISH_LETTERS = 20
ENGLISH_SHARE = 0.8  # of each field's letters, at least this share in English or Devanagari
VEG_ANSWERS = {"veg": "veg", "non-veg": "non-veg", "non veg": "non-veg", "nonveg": "non-veg", "none": "", "": ""}

INSTRUCTIONS = """These photos show one packaged food made in India: the front, the back and the sides of the same pack.
Fill in each field by copying what is printed on the pack.

1. Copy, never guess. Write text exactly as printed: the same words, digits and spelling. Do not complete, correct, \
translate or summarise anything.
2. If something is not printed on the pack, leave its field empty (false for fssai_logo, "none" for veg_mark).
3. If you can see that text is there but cannot read all of it (blurred, shiny, folded, covered or cut off at the edge \
of a photo), copy only what you can read and add that item to "unreadable".
4. Copy numbers digit for digit, above all the FSSAI number. Never add, drop or change a digit.
5. fssai_logo is true only if the FSSAI logo itself is printed. The number alone is not the logo.
6. veg_mark is "veg" only if the green veg symbol is printed (a green square with a filled green circle inside), and \
"non-veg" only if the brown symbol is printed (a brown square with a filled triangle inside). Words such as "pure veg" \
without the symbol do not count: answer "none".
7. Read every photo: any field may be on any side of the pack."""


@dataclass(frozen=True)
class Field:
    name: str  # the LabelReading field
    item: str  # the label item it belongs to (rules/items.py)
    kind: str  # text, flag, texts, veg or additives
    description: str


FIELDS: tuple[Field, ...] = (
    Field("food_name_front", "name_front", "text",
          "The food's own name as printed on the front, such as 'Sambar Powder' or 'Mango Pickle'; "
          "not only the brand."),
    Field("ingredients", "ingredients", "texts", "Each ingredient, in the order printed, copied word for word."),
    Field("nutrition_text", "nutrition", "text", "The nutrition information exactly as printed, row by row."),
    Field("nutrients", "nutrition", "texts",
          "The name of each nutrient in the nutrition table, such as Energy, Protein, Carbohydrate, Total Fat."),
    Field("veg_mark", "veg_mark", "veg",
          "'veg' only if the green veg symbol is printed, 'non-veg' only if the brown non-veg symbol is printed, "
          "otherwise 'none'."),
    Field("additives", "additives", "additives",
          "Each additive declared, with its class (such as Preservative), its name and its INS number, as printed."),
    Field("address_prefix", "address", "text",
          "The words printed before the business name, such as 'Manufactured by', 'Mfd. by' or 'Marketed by'."),
    Field("address_text", "address", "text", "The business name and full address as printed, with the PIN code."),
    Field("fssai_logo", "fssai", "flag", "True only if the FSSAI logo is printed. The number alone is not the logo."),
    Field("fssai_number", "fssai", "text", "The FSSAI licence or registration number, digit for digit as printed."),
    Field("net_quantity", "net_qty", "text", "The net quantity as printed, with its unit, such as 'Net Wt. 200 g'."),
    Field("mrp_text", "mrp", "text", "The MRP as printed, such as 'MRP Rs 90 (incl. of all taxes)'."),
    Field("consumer_care", "consumer_care", "text", "The customer care line as printed, with its phone or email."),
    Field("batch", "batch", "text", "The batch, lot or code number as printed."),
    Field("mfg_or_pack_date", "dates", "text", "The packing or manufacture date as printed."),
    Field("use_by_or_expiry", "dates", "text", "The use-by or expiry date as printed; not the best-before."),
    Field("best_before", "dates", "text", "The best-before words as printed, such as 'Best before 6 months'."),
    Field("storage", "storage", "text", "The storage instructions as printed."),
    Field("allergen_statement", "allergens", "text", "The allergen line as printed, such as 'Contains: wheat, milk'."),
    Field("languages", "language", "texts", "Each language the label is printed in, such as English, Hindi, Telugu."),
)
UNREADABLE_DESCRIPTION = ("The label items whose text you can see on the pack but cannot read clearly: blurred, "
                          "shiny, folded, covered or cut off.")


class ReadingError(ValueError):
    """A reply that cannot be read as a label reading at all; the reader may try once more."""


def reading_schema() -> dict[str, Any]:
    """The JSON Schema both readers fill: plain types, one enum, nested no deeper than Sarvam allows (4)."""
    properties: dict[str, Any] = {field.name: _property(field) for field in FIELDS}
    properties["unreadable"] = {"type": "array", "description": UNREADABLE_DESCRIPTION,
                                "items": {"type": "string", "enum": list(ITEM_KEYS)}}
    return {"type": "object", "properties": properties}


def contract_version() -> str:
    """A short fingerprint of what every reader is asked: the instructions and the schema.

    Saved readings carry it, so readings made under older instructions are never scored as if made
    under the new ones, and the 9 Dec accuracy run can show its prompt was frozen.
    """
    asked = INSTRUCTIONS + json.dumps(reading_schema(), sort_keys=True)
    return hashlib.sha256(asked.encode()).hexdigest()[:12]


def reading_from_reply(reply: object, doubtful: Collection[str] = ()) -> LabelReading:
    """A LabelReading from a reader's JSON object.

    A missing field means "not seen". A field of the wrong kind, or a non-empty one named in
    `doubtful` (read with low confidence), is left empty and its item marked unreadable, so it can
    never pass. An empty doubtful field stays plain "not seen": she is not asked to retake a photo of
    something that is simply not on her label. When the ingredients, nutrition and allergen text show
    English (ENGLISH_FIELDS), English is among the languages, whatever the reader guessed, and an unsure
    list of languages no longer makes the item unreadable; the reader's own "unreadable" mark for it
    stays, and any other language still comes from the reader.
    """
    if not isinstance(reply, Mapping):
        raise ReadingError("the reply is not a JSON object")
    values: dict[str, Any] = {}
    marked = set(_known_items(reply.get("unreadable")))
    unreadable = set(marked)
    for field in FIELDS:
        raw = reply.get(field.name)
        if raw is None:
            continue
        value = _PARSERS[field.kind](raw)
        if value is None or (value and field.name in doubtful):
            unreadable.add(field.item)
        else:
            values[field.name] = value
    if _shows_english(values):
        values["languages"] = _with_english(values.get("languages", ()))
        if "language" not in marked:
            unreadable.discard("language")
    return LabelReading(**values, unreadable=tuple(key for key in ITEM_KEYS if key in unreadable))


def _shows_english(values: Mapping[str, Any]) -> bool:
    """Whether the ingredients, nutrition and allergen text read are in English, with Hindi at most: each one
    read must be, and together they must hold ENGLISH_LETTERS English letters. Hindi or Kannada written in
    English letters counts as English: letters alone cannot tell them apart."""
    fields = [[char for text in _as_texts(values.get(name)) for char in text if char.isalpha()]
              for name in ENGLISH_FIELDS]
    if any(sum(map(_english_or_hindi, letters)) < ENGLISH_SHARE * len(letters) for letters in fields):
        return False
    return sum(char.isascii() for letters in fields for char in letters) >= ENGLISH_LETTERS


def _english_or_hindi(char: str) -> bool:
    """A letter of English (or of the accented Latin of an import's French) or of Devanagari, Hindi's script."""
    return char < _LATIN_END or _DEVANAGARI[0] <= char <= _DEVANAGARI[1]


def _as_texts(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    return tuple(text for text in value if isinstance(text, str)) if isinstance(value, tuple) else ()


def _with_english(languages: tuple[str, ...]) -> tuple[str, ...]:
    if any(language.strip().lower() == "english" for language in languages):
        return languages
    return ("English", *languages)


def check_photos(photos: Sequence[Media], accepted: Collection[str]) -> None:
    """Refuse, before any paid call, photos a reader cannot use."""
    if not 1 <= len(photos) <= MAX_PHOTOS:
        raise PermanentError(f"label reader: needs 1 to {MAX_PHOTOS} photos, got {len(photos)}")
    for photo in photos:
        if base_type(photo.mime_type) not in accepted or not photo.data:
            raise PermanentError(f"label reader: cannot read {base_type(photo.mime_type) or 'a file with no type'}")


def _property(field: Field) -> dict[str, Any]:
    if field.kind == "flag":
        return {"type": "boolean", "description": field.description}
    if field.kind == "texts":
        return {"type": "array", "description": field.description, "items": {"type": "string"}}
    if field.kind == "veg":
        return {"type": "string", "description": field.description, "enum": ["veg", "non-veg", "none"]}
    if field.kind == "additives":
        parts = {"functional_class": "Its class, such as Preservative or Acidity regulator.",
                 "name": "Its name, such as Sodium benzoate.", "ins": "Its INS number, such as 211."}
        item = {"type": "object", "properties": {key: {"type": "string", "description": text}
                                                 for key, text in parts.items()}}
        return {"type": "array", "description": field.description, "items": item}
    return {"type": "string", "description": field.description}


_ABSENT = re.compile(r"n/?a|nil|none|null|unknown|nothing|not (?:applicable|available|found|given|mentioned|"
                     r"present|printed|seen|shown|specified|visible)")
_UNREADABLE_WORDS = re.compile(r"illegible|unreadable|unclear|blurred|blurry|cut off|not (?:clear|legible|readable)")
_LATIN_END = "ɐ"  # English and the accented Latin letters (French on an import) come before this
_DEVANAGARI = ("ऀ", "ॿ")


def _cleaned(raw: str) -> str | None:
    """The text; '' when it only says nothing is there ('N/A', '-'); None when it says it could not be read.

    Models often write a placeholder instead of leaving a field empty, and a placeholder must never pass.
    """
    text = raw.strip()[:MAX_TEXT]
    core = text.strip(" .,:;!?-_*()[]{}'\"").lower()
    if not re.search(r"\w", core) or _ABSENT.fullmatch(core):
        return ""
    return None if _UNREADABLE_WORDS.fullmatch(core) else text


def _text(raw: object) -> str | None:
    if isinstance(raw, str):
        return _cleaned(raw)
    if isinstance(raw, int) and not isinstance(raw, bool):
        return str(raw)  # an FSSAI number sent as a whole number keeps every digit
    return None


def _flag(raw: object) -> bool | None:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.strip().lower() in ("true", "false"):
        return raw.strip().lower() == "true"
    return None


def _texts(raw: object) -> tuple[str, ...] | None:
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list | tuple) or not all(isinstance(entry, str) for entry in raw):
        return None
    entries = [_cleaned(entry) for entry in raw]
    if any(entry is None for entry in entries):
        return None  # part of the list says it could not be read: the whole item is unreadable
    return tuple(entry for entry in entries if entry)[:MAX_ENTRIES]


def _veg(raw: object) -> str | None:
    return VEG_ANSWERS.get(raw.strip().lower()) if isinstance(raw, str) else None


def _additives(raw: object) -> tuple[Additive, ...] | None:
    if not isinstance(raw, list | tuple) or not all(isinstance(entry, Mapping) for entry in raw):
        return None
    parsed = []
    for entry in raw[:MAX_ENTRIES]:
        parts = [_part(entry.get(key)) for key in ("functional_class", "name", "ins")]
        if any(part is None for part in parts):
            return None
        if any(parts):  # an additive with nothing in it declares nothing
            parsed.append(Additive(*parts))  # type: ignore[arg-type]
    return tuple(parsed)


def _part(raw: object) -> str | None:
    """One part of an additive. A null part is not printed, as a missing field is not seen."""
    return "" if raw is None else _text(raw)


def _known_items(raw: object) -> Iterable[str]:
    return [entry for entry in raw if entry in ITEM_KEYS] if isinstance(raw, list | tuple) else []


_PARSERS = {"text": _text, "flag": _flag, "texts": _texts, "veg": _veg, "additives": _additives}
