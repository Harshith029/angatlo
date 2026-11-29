"""Shared test data: one complete, rule-following pickle label."""
import pytest

from angatlo.models import LabelReading, Product

PICKLE = Product(name="Mango pickle", category="pickle")

GOOD_LABEL = LabelReading(
    food_name_front="Mango Pickle",
    ingredients=("Mango", "Gingelly oil", "Chilli powder", "Salt", "Mustard", "Fenugreek"),
    nutrition_text="Per 100 g: Energy 250 kcal, Protein 2 g, Carbohydrate 10 g, Total sugars 1 g, Total fat 22 g",
    nutrients=("energy", "protein", "carbohydrate", "total sugars", "total fat"),
    veg_mark="veg",
    address_prefix="Manufactured by",
    address_text="Lakshmi Foods, 2-14 Main Road, Guntur, Andhra Pradesh 522001",
    fssai_logo=True,
    fssai_number="20123456789012",
    net_quantity="Net Wt. 500 g",
    mrp_text="MRP Rs 180 (incl. of all taxes)",
    consumer_care="Customer care: 9876543210",
    batch="B-14",
    mfg_or_pack_date="Pkd 10/2026",
    use_by_or_expiry="Use by 04/2027",
    storage="Store in a cool, dry place",
    languages=("English", "Telugu"),
)


@pytest.fixture
def pickle_product() -> Product:
    return PICKLE


@pytest.fixture
def good_label() -> LabelReading:
    return GOOD_LABEL
