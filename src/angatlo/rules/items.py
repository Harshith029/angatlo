"""The 15 label items Angatlo checks, with the FSSAI regulation behind each.

Source: FSS (Labelling and Display) Regulations 2020, regulations 4, 5 and 8, as
checked on 17 November 2026 against FSSAI's compendium and the amendments since.
The two 2026 amendments take effect in July 2027 and July 2028, so they are not
applied yet.
"""
from dataclasses import dataclass
from types import MappingProxyType

from angatlo.models import FixKind


@dataclass(frozen=True)
class ItemSpec:
    key: str
    label: str
    rule: str
    fix_kind: FixKind  # who usually fixes a gap in this item
    action: str  # what to do, in plain words, for the fix list
    may_go_on_outer_pack: bool = False  # small packs may move it to the outer pack (Reg 8(1))


ITEMS: tuple[ItemSpec, ...] = (
    ItemSpec("name_front", "Name of the food, on the front", "Reg 5(1)", FixKind.DRAFT,
             "Print the food's real name, not only the brand, on the front."),
    ItemSpec("ingredients", "Ingredients, heaviest first", "Reg 5(2)", FixKind.HER_FACT,
             "Tell us your recipe, so we list the ingredients heaviest first.", True),
    ItemSpec("nutrition", "Nutrition information per 100 g", "Reg 5(3)", FixKind.LAB,
             "Get the nutrition values per 100 g from a lab report.", True),
    ItemSpec("veg_mark", "Veg or non-veg mark", "Reg 5(4)", FixKind.DRAFT,
             "Confirm the food is veg, and we add the green veg mark."),
    ItemSpec("additives", "Additives by class, with name or INS number", "Reg 5(5)", FixKind.HER_FACT,
             "Tell us each additive you use, so we write its class with its name or INS number.", True),
    ItemSpec("address", "Name and full address, with 'Mfd by' or 'Mkt by'", "Reg 5(6)", FixKind.HER_FACT,
             "Give your business name and full address with PIN code; we add 'Manufactured by'."),
    ItemSpec("fssai", "FSSAI logo and 14-digit number", "Reg 5(7)", FixKind.HELPER,
             "A café helper checks your 14-digit FSSAI number on FoSCoS; we print it with the logo.", True),
    ItemSpec("net_qty", "Net quantity", "Reg 5(8)", FixKind.HER_FACT,
             "Tell us the net weight or volume with its unit: g, kg, ml or l."),
    ItemSpec("mrp", "MRP, inclusive of all taxes", "Reg 5(8)", FixKind.HER_FACT,
             "Tell us your MRP; we write it as 'MRP Rs ... (incl. of all taxes)'."),
    ItemSpec("consumer_care", "Customer care phone or email", "Reg 5(8)", FixKind.HER_FACT,
             "Give a phone number or email for customer complaints."),
    ItemSpec("batch", "Batch, lot or code number", "Reg 5(9)", FixKind.HER_FACT,
             "Send a 20-second voice note about this batch; it gives you a batch number.", True),
    ItemSpec("dates", "Packing or manufacture date, and use-by", "Reg 5(10)", FixKind.HER_FACT,
             "Tell us the packing date; the use-by date needs your own trial or a lab report."),
    ItemSpec("storage", "Storage instructions, if shelf life depends on them", "Reg 5(10)(c)", FixKind.DRAFT,
             "Confirm how to store it, for example 'Store in a cool, dry place'."),
    ItemSpec("allergens", "Allergens declared as 'Contains ...'", "Reg 5(14)", FixKind.DRAFT,
             "Confirm the 'Contains: ...' line we draft from your ingredients."),
    ItemSpec("language", "Mandatory details in English or Hindi", "Reg 4(5)", FixKind.DRAFT,
             "Keep the required details in English or Hindi; your own language can be added."),
)

ITEM_KEYS: tuple[str, ...] = tuple(item.key for item in ITEMS)
ITEMS_BY_KEY = MappingProxyType({item.key: item for item in ITEMS})

# Which label item each field of a LabelReading belongs to. The label readers name the same items
# (adapters/label_reader.FIELDS), and a test keeps the two in step.
READING_FIELD_ITEMS = MappingProxyType({
    "food_name_front": "name_front", "ingredients": "ingredients", "ingredients_text": "ingredients",
    "nutrition_text": "nutrition", "nutrients": "nutrition", "veg_mark": "veg_mark", "additives": "additives",
    "address_prefix": "address", "address_text": "address", "fssai_logo": "fssai", "fssai_number": "fssai",
    "net_quantity": "net_qty", "mrp_text": "mrp", "consumer_care": "consumer_care", "batch": "batch",
    "mfg_or_pack_date": "dates", "use_by_or_expiry": "dates", "best_before": "dates", "storage": "storage",
    "allergen_statement": "allergens", "languages": "language",
})
