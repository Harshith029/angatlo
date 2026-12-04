"""The photo check, on label-like photos drawn in memory (label_photos.py).

The costly mistake is sending a good photo back, so the "good" cases are the widest set here.
"""
import io

import pytest
from label_photos import KRAFT, dark_design_label, label_photo
from PIL import ExifTags, Image

from angatlo.adapters.photo_check import (
    BLURRY,
    RESAVE_LONG_SIDE,
    TOO_DARK,
    TOO_SMALL,
    UNREADABLE,
    Measures,
    PhotoCheck,
    Thresholds,
    measure,
    resave,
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


# ---------- saving her photo again for the web chat (resave) ----------

def phone_photo(orientation: int = 6, width: int = 1600, height: int = 1200) -> bytes:
    """A JPEG as a phone saves it: stored on its side with a tag saying which way is up, and carrying the
    phone's name, a comment and the GPS position of the kitchen it was taken in."""
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "PhoneMaker"
    exif[ExifTags.Base.Model] = "Kitchen Phone 7"
    exif[ExifTags.Base.Orientation] = orientation
    exif[ExifTags.IFD.GPSInfo] = {ExifTags.GPS.GPSLatitudeRef: "N", ExifTags.GPS.GPSLatitude: (12.0, 58.0, 30.0)}
    buffer = io.BytesIO()
    Image.open(io.BytesIO(label_photo(width, height))).save(buffer, "JPEG", exif=exif, comment=b"made at home")
    return buffer.getvalue()


def test_a_photo_saved_again_keeps_none_of_the_phones_hidden_data():
    source = phone_photo()
    assert Image.open(io.BytesIO(source)).getexif().get_ifd(ExifTags.IFD.GPSInfo)  # the position is there to begin with
    cleaned = resave(source)
    again = Image.open(io.BytesIO(cleaned))
    assert again.format == "JPEG" and len(again.getexif()) == 0 and "comment" not in again.info
    assert not any(hidden in cleaned for hidden in (b"Exif", b"PhoneMaker", b"Kitchen Phone", b"made at home"))


def test_a_photo_is_turned_the_right_way_up_before_its_tag_is_dropped():
    """Stored 1600x1200 with "turn it a quarter" in its tag: she saw it standing, 1200x1600, so the reader must too."""
    assert Image.open(io.BytesIO(resave(phone_photo(orientation=6)))).size == (1200, 1600)
    assert Image.open(io.BytesIO(resave(phone_photo(orientation=1)))).size == (1600, 1200)


@pytest.mark.parametrize("size, kept", [((4000, 3000), (RESAVE_LONG_SIDE, RESAVE_LONG_SIDE * 3 // 4)),
                                        ((1200, 900), (1200, 900))], ids=["large", "small"])
def test_a_large_photo_comes_down_to_the_working_size_and_a_small_one_keeps_its_size(size, kept):
    assert Image.open(io.BytesIO(resave(label_photo(*size)))).size == kept


def test_a_photo_saved_again_keeps_enough_pixels_for_a_small_nutrition_table():
    """Live run, 4 Dec: at 2048 pixels on the longer side, her pack's nutrition table could not be read."""
    assert Image.open(io.BytesIO(resave(label_photo(4000, 3000)))).size == (3072, 2304)


def test_a_see_through_label_is_laid_on_white():
    """A design exported with a see-through background, which read plainly would be black around the ink."""
    design = Image.new("RGBA", (800, 600), (0, 0, 0, 0))
    design.paste((20, 20, 20, 255), (300, 200, 500, 400))  # one block of ink
    buffer = io.BytesIO()
    design.save(buffer, "PNG")
    cleaned = Image.open(io.BytesIO(resave(buffer.getvalue())))
    assert cleaned.mode == "RGB" and min(cleaned.getpixel((50, 50))) >= 250 and max(cleaned.getpixel((400, 300))) <= 40


@pytest.mark.parametrize("make", [*OTHER_KINDS.values(), GOOD["png"]], ids=[*OTHER_KINDS.keys(), "png"])
def test_every_kind_of_photo_the_check_takes_is_saved_again_as_a_jpeg_that_still_passes(make):
    cleaned = resave(make())
    assert Image.open(io.BytesIO(cleaned)).format == "JPEG" and problem(cleaned) == ""


def animation() -> bytes:
    frames = [Image.open(io.BytesIO(label_photo(blur=blur))) for blur in (0, 3)]
    buffer = io.BytesIO()
    frames[0].save(buffer, "WEBP", save_all=True, append_images=frames[1:])
    return buffer.getvalue()


def gif() -> bytes:
    buffer = io.BytesIO()
    Image.open(io.BytesIO(label_photo())).save(buffer, "GIF")
    return buffer.getvalue()


@pytest.mark.parametrize("make", [lambda: b"", lambda: b"not an image at all", lambda: label_photo()[:2000], gif,
                                  animation], ids=["empty", "text", "cut-off", "gif", "animation"])
def test_what_the_check_would_not_open_is_not_saved_again(make):
    assert resave(make()) is None


def test_a_photo_too_big_to_decode_safely_is_not_saved_again(monkeypatch):
    monkeypatch.setattr("angatlo.adapters.photo_check.RESAVE_MAX_PIXELS", 1000)
    assert resave(label_photo(fmt="PNG")) is None


def test_a_photo_saved_again_stops_at_fewer_pixels_than_the_check_takes():
    """resave works in colour, with a copy or two while it turns the photo and lays it on white, so it stops at a
    4096-pixel square, below the grey check's limit; the page sends at most 3072 on the longer side."""
    buffer = io.BytesIO()
    Image.new("L", (4097, 4096), 200).save(buffer, "PNG")
    assert resave(buffer.getvalue()) is None
    assert measure(buffer.getvalue()) is not None  # the check itself still opens it
