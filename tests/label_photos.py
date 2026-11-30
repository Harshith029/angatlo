"""Label-like test photos, drawn in memory: sharp, blurred, shaken, grainy, dark or tiny.

They stand in for real label photos until the team's own are graded; the photo check's thresholds
were first chosen on these, so each case here has a comfortable margin either side.
"""
import io
import random
from functools import cache

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

WORDS = ("Coriander", "Red", "chilli", "Toor", "dal", "Chana", "dal", "Cumin", "Asafoetida", "Salt", "Turmeric",
         "Curry", "leaves", "Fenugreek", "Mustard", "Garlic", "Tamarind", "Sesame", "oil", "Jaggery")
CREAM, KRAFT = (250, 248, 240), (196, 160, 110)
SIDEWAYS_SHAKE = ImageFilter.Kernel((5, 5), (0,) * 10 + (1,) * 5 + (0,) * 10, scale=5)


@cache
def label_photo(width: int = 1600, height: int = 1200, *, seed: int = 1, dense: bool = True,
                background: tuple[int, int, int] = CREAM, blur: float = 0.0, shake: int = 0, grain: int = 0,
                brightness: float = 1.0, quality: int = 80, fmt: str = "JPEG") -> bytes:
    """A printed-label photo: a red brand band, then lines of ingredient text at 14 to 36 pixels."""
    image = _label(width, height, seed, dense, background)
    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    for _ in range(shake):  # each pass smears 5 pixels sideways, like a hand that moved
        image = image.filter(SIDEWAYS_SHAKE)
    if grain:
        image = ImageChops.add(image, _grain(image.size, grain, seed).convert("RGB"), scale=1.0, offset=-128)
    if brightness != 1.0:
        image = ImageEnhance.Brightness(image).enhance(brightness)
    return _encode(image, fmt, quality)


@cache
def dark_design_label() -> bytes:
    """A pickle label printed black with gold text: dark overall, but its text is bright and sharp."""
    image = Image.new("RGB", (1600, 1200), (25, 20, 20))
    draw = ImageDraw.Draw(image)
    for y in range(150, 1150, 40):
        draw.text((40, y), "AVAKAYA MANGO PICKLE  Ingredients: Mango, Mustard, Chilli, Salt, Oil", fill=(230, 200, 120),
                  font=ImageFont.load_default(size=24))
    return _encode(image, "JPEG", 80)


def _label(width: int, height: int, seed: int, dense: bool, background: tuple[int, int, int]) -> Image.Image:
    rng = random.Random(seed)
    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, width, height // 8), fill=(180, 30, 30))
    draw.text((40, 20), "SAVITRI HOME MASALA", fill="white", font=ImageFont.load_default(size=height // 14))
    y = height // 6
    while y < height - 40:
        size = rng.choice((14, 16, 18, 22, 28) if dense else (22, 28, 36))
        line = " ".join(rng.choice(WORDS) for _ in range(12))
        draw.text((40, y), line, fill=(20, 20, 20), font=ImageFont.load_default(size=size))
        y += int(size * (1.5 if dense else 2.5))
    return image


def _grain(size: tuple[int, int], spread: int, seed: int) -> Image.Image:
    """Seeded sensor-like noise around 128, so a grainy photo is the same photo on every run."""
    noise = Image.frombytes("L", size, random.Random(seed).randbytes(size[0] * size[1]))
    return ImageEnhance.Contrast(noise).enhance(spread / 74)  # uniform noise over 0-255 spreads about 74


def _encode(image: Image.Image, fmt: str, quality: int) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, fmt, **({"quality": quality} if fmt == "JPEG" else {}))
    return buffer.getvalue()
