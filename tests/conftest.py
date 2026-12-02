"""Shared test data: one complete, rule-following pickle label, and a few rows of India Post's PIN codes."""
import pytest

from angatlo import areas
from angatlo.models import LabelReading, Product

# A few rows in the shape of india_post/state_pincodes.csv. 533464 (Yanam) is listed under two states.
PIN_DIRECTORY = """state,pincode
Andhra Pradesh,522001
Andhra Pradesh,522002
Andhra Pradesh,522003
Andhra Pradesh,522005
Andhra Pradesh,533464
Puducherry,533464
Puducherry,605001
Telangana,500001
The Dadra and Nagar Haveli and Daman and Diu,396193
"""


@pytest.fixture
def pin_directory(tmp_path, monkeypatch):
    """areas.py reading PIN_DIRECTORY instead of the bundled file."""
    data = tmp_path / "state_pincodes.csv"
    data.write_text(PIN_DIRECTORY, encoding="utf-8")
    monkeypatch.setattr(areas, "DATA", data)
    areas.directory.cache_clear()
    yield
    areas.directory.cache_clear()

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
