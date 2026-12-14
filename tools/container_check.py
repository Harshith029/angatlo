"""Draws one real label inside the container, the way the bot does (CI's container job runs it; ADR 0005).

Run it in the running image: docker cp this file in, then `python -I container_check.py`. It uses the browser channel
the container is set to (ANGATLO_BROWSER_CHANNEL), draws her A6 label as a PNG and the A4 sheet as a PDF, and checks
that both are real files. No Sarvam call, no network. Exit code 0 only when both were drawn.
"""
from __future__ import annotations

import os
import struct
import sys

from angatlo.adapters.render import EdgeLabelDrawer
from angatlo.label_template import label_html, sheet_html
from angatlo.models import LabelReading, Product

READING = LabelReading(
    food_name_front="Mango Pickle / మామిడి పచ్చడి",  # a Telugu line too: the bundled fonts must draw it
    ingredients=("Mango", "Gingelly oil", "Chilli powder", "Salt", "Mustard", "Fenugreek"),
    nutrition_text="Per 100 g: Energy 250 kcal, Protein 2 g, Carbohydrate 10 g, Total sugars 1 g, Total fat 22 g",
    nutrients=("energy", "protein", "carbohydrate", "total sugars", "total fat"),
    veg_mark="veg", address_prefix="Manufactured by", address_text="Demo Foods, 1 Demo Road, Mysuru, Karnataka 570001",
    fssai_logo=True, fssai_number="20123456789012", net_quantity="Net Wt. 500 g",
    mrp_text="MRP Rs 180 (incl. of all taxes)", consumer_care="Customer care: 9876543210", batch="B-14",
    mfg_or_pack_date="Pkd 10/2026", use_by_or_expiry="Use by 04/2027", storage="Store in a cool, dry place",
    languages=("English", "Telugu"))
PRODUCT = Product(name="Mango pickle", category="pickle")
HASH = "0" * 64


def main() -> int:
    channel = os.environ.get("ANGATLO_BROWSER_CHANNEL", "chromium")
    drawer = EdgeLabelDrawer(channel=channel, wait_seconds=120)
    try:
        png, pdf = drawer.draw(label_html(READING, PRODUCT, HASH, False), sheet_html(READING, PRODUCT, HASH, False))
    finally:
        drawer.close()
    if png[:8] != b"\x89PNG\r\n\x1a\n" or not pdf.startswith(b"%PDF-"):
        print("not a PNG and a PDF", file=sys.stderr)
        return 1
    width, height = struct.unpack(">II", png[16:24])
    print(f"label drawn with channel {channel}: PNG {width}x{height} ({len(png)} bytes), PDF {len(pdf)} bytes")
    return 0 if width > 500 and height > 500 and len(pdf) > 5000 else 1


if __name__ == "__main__":
    sys.exit(main())
