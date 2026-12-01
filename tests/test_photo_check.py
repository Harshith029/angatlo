"""The photo check, on label-like photos drawn in memory (label_photos.py).

The costly mistake is sending a good photo back, so the "good" cases are the widest set here.
"""
import io

import pytest
from label_photos import KRAFT, dark_design_label, label_photo
from PIL import Image

from angatlo.adapters.photo_check import (
    BLURRY,
    TOO_DARK,
    TOO_SMALL,
    UNREADABLE,
    Measures,
    PhotoCheck,
    Thresholds,
    measure,
)
from angatlo.runtime.ports import Media

CHECK = PhotoCheck()


def problem(data: bytes) -> str:
    return CHECK.problem(Media("p", "image/jpeg", data))


GOOD = {
    "landscape": lambda: label_photo(),
    "portrait": lambda: label_photo(1200, 1600, seed=2),
    "sparse-text": lambda: label_photo(dense=False, seed=3),
    "kraft-paper": lambda: label_photo(background=KRAFT, seed=4),
    "small-but-enough": lambda: label_photo(640, 480, seed=5),
    "heavily-compressed": lambda: label_photo(quality=40),
    "grainy": lambda: label_photo(grain=20),
    "slightly-soft": lambda: label_photo(blur=1.0),
    "dim-but-readable": lambda: label_photo(brightness=0.3),
    "png": lambda: label_photo(fmt="PNG"),
    "black-and-gold-design": dark_design_label,
}


@pytest.mark.parametrize("make", GOOD.values(), ids=GOOD.keys())
def test_good_photos_are_never_sent_back(make):
    assert problem(make()) == ""


BLURRED = {
    "out-of-focus": lambda: label_photo(blur=2.5),
    "very-out-of-focus": lambda: label_photo(blur=4),
    "portrait-out-of-focus": lambda: label_photo(1200, 1600, seed=2, blur=2.5),
    "kraft-out-of-focus": lambda: label_photo(background=KRAFT, seed=4, blur=2.5),
    "hand-moved": lambda: label_photo(shake=6),  # 0.79: real WhatsApp photos score up to about 0.70 when clear
}


@pytest.mark.parametrize("make", BLURRED.values(), ids=BLURRED.keys())
def test_blurry_or_shaken_photos_are_sent_back(make):
    assert problem(make()) == BLURRY


@pytest.mark.parametrize("brightness", [0.2, 0.12])
def test_a_photo_taken_in_the_dark_is_sent_back(brightness):
    assert problem(label_photo(brightness=brightness)) == TOO_DARK


@pytest.mark.parametrize("size", [(400, 300), (639, 479), (1000, 300)])
def test_a_tiny_photo_is_sent_back(size):
    assert problem(label_photo(*size)) == TOO_SMALL


def test_a_close_up_strip_of_one_label_line_passes():
    """Live test, 1 Dec: a sharp close-up of a pickle jar's ingredients line came through WhatsApp at
    1600x287 and was sent back as too small, though its words were large, so the bot then asked for the
    ingredients again. Size is judged by the pixels the label gets, as many as a 640x480 photo has."""
    assert CHECK.judge(Measures(1600, 287, 146, 0.563)) == ""
    assert CHECK.judge(Measures(1600, 150, 146, 0.563)) == TOO_SMALL  # too thin to hold a line of text
    assert CHECK.judge(Measures(600, 600, 146, 0.563)) == TOO_SMALL  # 640 pixels on the longer side, still


@pytest.mark.parametrize("data", [b"", b"not an image at all", label_photo()[:2000]],
                         ids=["empty", "text", "cut-off-download"])
def test_something_that_is_not_a_whole_image_is_unreadable(data):
    assert problem(data) == UNREADABLE


@pytest.mark.parametrize("fmt", ["GIF", "BMP", "TIFF"])
def test_formats_whatsapp_never_sends_are_not_even_parsed(fmt):
    buffer = io.BytesIO()
    Image.open(io.BytesIO(label_photo())).save(buffer, fmt)
    assert problem(buffer.getvalue()) == UNREADABLE


def test_an_image_too_big_to_decode_safely_is_refused_before_decoding(monkeypatch):
    monkeypatch.setattr("angatlo.adapters.photo_check.MAX_DECODED_PIXELS", 1000)
    assert problem(label_photo(fmt="PNG")) == UNREADABLE


def test_a_big_jpeg_is_counted_after_its_cheap_reduced_decode(monkeypatch):
    monkeypatch.setattr("angatlo.adapters.photo_check.MAX_DECODED_PIXELS", 3_500_000)  # 4000x3000 is 12 MP
    assert problem(label_photo(4000, 3000)) == ""  # draft() decodes it at 2000x1500, 3 MP, which fits


def test_a_phone_photo_with_depth_data_is_judged_by_its_main_picture():
    main = Image.open(io.BytesIO(label_photo())).convert("RGB")
    depth = main.convert("L").resize((main.width // 4, main.height // 4)).convert("RGB")
    buffer = io.BytesIO()
    main.save(buffer, "MPO", save_all=True, append_images=[depth])
    assert Image.open(io.BytesIO(buffer.getvalue())).format == "MPO"  # two pictures in one JPEG file
    assert problem(buffer.getvalue()) == ""  # a sharp photo, not "unreadable"


def test_an_animation_is_not_a_photo():
    frames = [Image.open(io.BytesIO(label_photo(blur=blur))) for blur in (0, 3)]
    buffer = io.BytesIO()
    frames[0].save(buffer, "WEBP", save_all=True, append_images=frames[1:])
    assert problem(buffer.getvalue()) == UNREADABLE


def test_any_failure_inside_the_image_library_means_unreadable(monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise ZeroDivisionError("a reader bug on a strange file")

    monkeypatch.setattr("angatlo.adapters.photo_check.Image.open", broken)
    caplog.set_level("INFO")
    assert problem(label_photo()) == UNREADABLE
    assert any(getattr(record, "error", "") == "ZeroDivisionError" for record in caplog.records)


def test_the_measures_say_why():
    sharp, blurry = measure(label_photo()), measure(label_photo(blur=3))
    assert (sharp.width, sharp.height) == (1600, 1200) and sharp.bright_p95 > 200
    assert sharp.blur < 0.5 and blurry.blur > 0.8


def test_a_large_phone_photo_is_measured_at_working_size_but_keeps_its_real_size():
    seen = measure(label_photo(4000, 3000))
    assert (seen.width, seen.height) == (4000, 3000) and seen.blur < 0.6


def reencode(data: bytes, convert: str, fmt: str, **options) -> bytes:
    buffer = io.BytesIO()
    Image.open(io.BytesIO(data)).convert(convert).save(buffer, fmt, **options)
    return buffer.getvalue()


def see_through_label() -> bytes:
    """A label design as exported for print: dark text on a see-through (transparent black) background."""
    rgba = Image.open(io.BytesIO(label_photo())).convert("RGBA")
    ink = rgba.convert("L").point(lambda value: 255 if value < 200 else 0)
    buffer = io.BytesIO()
    Image.composite(rgba, Image.new("RGBA", rgba.size, (0, 0, 0, 0)), ink).save(buffer, "PNG")
    return buffer.getvalue()


def sixteen_bit_label() -> bytes:
    grey = Image.open(io.BytesIO(label_photo())).convert("L")
    buffer = io.BytesIO()
    grey.convert("I").point(lambda value: value * 257).convert("I;16").save(buffer, "PNG")
    return buffer.getvalue()


OTHER_KINDS = {
    "see-through-png": see_through_label,
    "16-bit-png": sixteen_bit_label,
    "palette-png": lambda: reencode(label_photo(), "P", "PNG"),
    "cmyk-jpeg": lambda: reencode(label_photo(), "CMYK", "JPEG", quality=85),
    "webp": lambda: reencode(label_photo(), "RGB", "WEBP", quality=80),
}


@pytest.mark.parametrize("make", OTHER_KINDS.values(), ids=OTHER_KINDS.keys())
def test_good_label_images_of_every_kind_whatsapp_can_carry_pass(make):
    assert problem(make()) == ""


def test_a_plain_page_with_nothing_on_it_goes_back_as_blurry():
    buffer = io.BytesIO()
    Image.new("RGB", (1600, 1200), "white").save(buffer, "JPEG")
    assert measure(buffer.getvalue()).blur == 1.0 and problem(buffer.getvalue()) == BLURRY


def test_a_photo_too_small_to_measure_scores_as_blurry_and_is_judged_too_small():
    buffer = io.BytesIO()
    Image.new("L", (8, 8), 255).save(buffer, "PNG")
    seen = measure(buffer.getvalue())
    assert seen.blur == 1.0 and CHECK.judge(seen) == TOO_SMALL


def test_the_thresholds_can_be_tuned():
    strict = PhotoCheck(Thresholds(max_blur=0.3))
    assert strict.problem(Media("p", "image/jpeg", label_photo())) == BLURRY
    assert strict.judge(None) == UNREADABLE


def test_a_whatsapp_sized_photo_as_soft_as_real_readable_ones_passes():
    """WhatsApp sends photos at 720x1280. On the first live test (1 Dec) the readable ones scored 0.60 to 0.68
    and clear ones just over the old 0.70 limit were sent back, so the limit leaves room above them."""
    assert PhotoCheck().judge(Measures(720, 1280, 210, 0.75)) == ""
    assert PhotoCheck().judge(Measures(720, 1280, 210, 0.85)) == BLURRY
