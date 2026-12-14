"""Every question the agent can ask, and which label gaps they fix.

Choice buttons carry ids of the form "A:<question>:<value>", so a tap is checked against the
question that is actually pending and an old button can never answer a new question.
"""
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType


class Kind(str, Enum):
    TEXT = "text"
    NUMBER = "number"
    DATE = "date"  # parsed to ISO yyyy-mm-dd
    CHOICE = "choice"


@dataclass(frozen=True)
class Choice:
    value: str
    title: str  # message id
    handoff: str = ""  # open this helper handoff instead of storing the value
    follow_up: str = ""  # ask this question instead of storing the value


@dataclass(frozen=True)
class Question:
    id: str
    field: str  # the fact this answer fills
    kind: Kind
    prompt: str  # message id
    choices: tuple[Choice, ...] = ()
    readback: bool = False  # read the answer back with Correct / Change before it counts

    def button_id(self, choice: Choice) -> str:
        return f"A:{self.id}:{choice.value}"

    def choice(self, value: str) -> Choice | None:
        return next((c for c in self.choices if c.value == value), None)


_YES_NO = (Choice("yes", "btn_yes"), Choice("no", "btn_no"))

_ALL = (
    Question("q_category", "category", Kind.CHOICE, "ask_category",
             (Choice("spice_mix", "btn_spice"), Choice("pickle", "btn_pickle"), Choice("snack", "btn_snack"))),
    Question("q_food_name", "food_name", Kind.TEXT, "ask_food_name", readback=True),
    Question("q_ingredients", "ingredients", Kind.TEXT, "ask_ingredients", readback=True),
    Question("q_veg", "veg_mark", Kind.CHOICE, "ask_veg", (Choice("veg", "btn_veg"), Choice("non-veg", "btn_nonveg"))),
    Question("q_additives", "additives", Kind.TEXT, "ask_additives", (Choice("none", "btn_none"),), readback=True),
    Question("q_address", "maker_address", Kind.TEXT, "ask_address", readback=True),
    Question("q_fssai", "fssai_number", Kind.TEXT, "ask_fssai", readback=True),
    Question("q_net_qty", "net_quantity", Kind.TEXT, "ask_net_qty", readback=True),
    Question("q_mrp", "mrp", Kind.NUMBER, "ask_mrp", readback=True),
    Question("q_care", "consumer_care", Kind.TEXT, "ask_care", readback=True),
    Question("q_batch", "batch", Kind.TEXT, "ask_batch", (Choice("new", "btn_new_batch"),), readback=True),
    Question("q_packing_date", "packing_date", Kind.DATE, "ask_packing_date", readback=True),
    Question("q_shelf_basis", "shelf_life_basis", Kind.CHOICE, "ask_shelf_basis",
             (Choice("lab", "btn_lab_report"), Choice("own_trial", "btn_own_trial"),
              Choice("none", "btn_not_tested", handoff="shelf_life_test"))),
    Question("q_shelf_days", "shelf_life_days", Kind.NUMBER, "ask_shelf_days", readback=True),
    Question("q_storage", "storage", Kind.CHOICE, "ask_storage",
             (Choice("yes", "btn_yes"), Choice("change", "btn_change", follow_up="q_storage_text"))),
    Question("q_storage_text", "storage", Kind.TEXT, "ask_storage_text", readback=True),
    Question("q_allergens", "allergen_line", Kind.CHOICE, "ask_allergens",
             (Choice("yes", "btn_yes"), Choice("change", "btn_change", handoff="label_change"))),
    Question("q_nutrition", "nutrition", Kind.CHOICE, "ask_nutrition",
             (Choice("have", "btn_have_report", handoff="nutrition_report"),
              Choice("not_yet", "btn_not_yet", handoff="book_lab"))),
    Question("q_unit_cost", "unit_cost", Kind.NUMBER, "ask_unit_cost", readback=True),
    Question("q_selling_price", "selling_price", Kind.NUMBER, "ask_selling_price", readback=True),
    Question("q_annual_sales", "annual_sales", Kind.NUMBER, "ask_annual_sales", readback=True),
    Question("q_other_states", "sells_other_states", Kind.CHOICE, "ask_other_states", _YES_NO),
    Question("q_gst_registered", "gst_registered", Kind.CHOICE, "ask_gst_registered", _YES_NO),
)

QUESTIONS = MappingProxyType({q.id: q for q in _ALL})

CATEGORY_QUESTION = "q_category"

# Which questions fix a gap in each label item, in the order they are asked.
LABEL_QUESTIONS = MappingProxyType({
    "name_front": ("q_food_name",),
    "ingredients": ("q_ingredients",),
    "nutrition": ("q_nutrition",),
    "veg_mark": ("q_veg",),
    "additives": ("q_additives",),
    "address": ("q_address",),
    "fssai": ("q_fssai",),
    "net_qty": ("q_net_qty",),
    "mrp": ("q_mrp",),
    "consumer_care": ("q_care",),
    "batch": ("q_batch",),
    "dates": ("q_packing_date", "q_shelf_basis", "q_shelf_days"),
    "storage": ("q_storage",),
    "allergens": ("q_allergens",),
    "language": (),  # the corrected label always carries English, so there is nothing to ask
})

PRICE_QUESTIONS = ("q_unit_cost", "q_selling_price")
NO_FSSAI = "none"  # her answer to q_fssai when she has no FSSAI registration (BUG-16)
RADIUS_QUESTIONS = ("q_annual_sales", "q_other_states", "q_gst_registered")
