"""The photo check: a blurry, dark or tiny photo goes back for a retake before any AI sees it.

Plain image measurements with Pillow and no AI, so a bad photo costs nothing and she hears back in
seconds. In order:
1. "unreadable": it must open as one whole still image in JPEG, PNG or WebP, of a size that is safe to
   decode (not a decompression bomb);
2. "too small": the label needs as many pixels as a 640x480 photo has, and 640 on the longer side. Judged
   by area, not the shorter side, so a sharp close-up strip of one line of it (1600x287, live on 1 Dec)
   passes;
3. "too dark": the brightest 5% of the photo must reach 60 of 255. A label printed black with gold
   text passes, because its text is bright; a photo taken in a dark room does not;
4. "blurry": the no-reference blur effect of Crete-Roffet et al. (2007), "The Blur Effect:
   Perception and Estimation with a New No-Reference Perceptual Blur Metric". Blur the photo a little
   more, along one direction at a time, and see how much of its edge detail survives: a sharp photo
   loses a lot, a blurry one has little left to lose. 0 is sharp, 1 is blurry. A 3x3 median filter
   runs first, so grain does not pass for detail.

Each word is what the core puts into "This photo is {problem}. Please take it again...". A photo under
1200 pixels is judged as it is: enlarging it would add blur of its own. A plain page with no edges at
all scores 1 and goes back as "blurry", since there is no label on it to read.

The thresholds are first choices from synthetic label photos (tests/label_photos.py): sharp,
compressed or grainy photos scored 0.41-0.49 and slightly soft ones up to 0.65, while out-of-focus or
shaken ones scored 0.73-0.92. Very grainy and blurry photos can still score 0.58-0.69 and pass; the
label reader then asks again for any part it cannot read. The team's own label photos tune them
(python -m angatlo.cli.photo_check), counting good photos wrongly sent back: those cost her most.

resave() is for the web chat, which keeps her photos itself: WhatsApp strips a photo's hidden data (the
phone, the time, often the GPS position of her kitchen) before the bot sees it, and resave does the same,
with this check's own decoder and limits.
"""
from __future__ import annotations

import io
import logging
import threading
from dataclasses import dataclass
from itertools import accumulate

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

from angatlo.runtime.ports import Media

LOG = logging.getLogger(__name__)
BLURRY, TOO_DARK, TOO_SMALL, UNREADABLE = "blurry", "too dark", "too small", "unreadable"
WORKING_SIZE = 1200  # photos are judged at this longer side; WhatsApp sends them at 1600 or less
# The pixels one decode may hold in memory: about 100 MB. A JPEG is counted after draft() has scaled it
# down, which costs almost nothing, so a big phone photo still opens; a PNG or WebP is counted at full size.
MAX_DECODED_PIXELS = 25_000_000
_DECODES = threading.BoundedSemaphore(2)  # at most two decodes at once, however many workers there are
MIN_MEASURABLE = 16  # pixels; below this there is nothing to measure blur on
# A photo saved again for the web chat is at most this on its longer side: at 2048 a small nutrition table could
# not be read (live run, 4 Dec).
RESAVE_LONG_SIDE = 3072
RESAVE_QUALITY = 85
# resave works in colour and holds a copy or two while it turns the photo upright and lays it on white, so it
# opens fewer pixels than the grey check: a 4096-pixel square (a JPEG counted after draft(), as above). The chat's
# page sends at most 3072 pixels on the longer side (static/chat.js).
RESAVE_MAX_PIXELS = 4096 * 4096
# Photos come from strangers, so only the formats WhatsApp actually delivers are parsed; Pillow's other
# readers (EPS through Ghostscript, for one) have a history of security holes and are never reached.
FORMATS = ("JPEG", "PNG", "WEBP")
_SOBEL_X = ImageFilter.Kernel((3, 3), (-1, 0, 1, -2, 0, 2, -1, 0, 1), scale=8, offset=128)
_SOBEL_Y = ImageFilter.Kernel((3, 3), (-1, -2, -1, 0, 0, 0, 1, 2, 1), scale=8, offset=128)
_ACROSS = ImageFilter.Kernel((5, 5), (0,) * 10 + (1,) * 5 + (0,) * 10, scale=5)  # 5-pixel blur, sideways only
_DOWN = ImageFilter.Kernel((5, 5), (0, 0, 1, 0, 0) * 5, scale=5)  # 5-pixel blur, up and down only


@dataclass(frozen=True)
class Thresholds:
    min_pixels: int = 640 * 480
    min_long_side: int = 640
    min_bright_p95: int = 60
    # WhatsApp sends 720x1280. On 1 Dec readable live photos scored 0.60-0.68 and clear ones just over 0.70
    # were sent back; drawn hand shake scores 0.77 and up from level 5. Each check logs its numbers, to tune this.
    max_blur: float = 0.76


DEFAULT_THRESHOLDS = Thresholds()


@dataclass(frozen=True)
class Measures:
    width: int  # as she sent it, before the check scales it down
    height: int
    bright_p95: int  # the brightness, 0 to 255, that 95% of the photo stays under
    blur: float  # 0 sharp to 1 blurry


class PhotoCheck:
    """The PhotoQuality port. It holds no state, so one is safely shared between threads."""

    def __init__(self, thresholds: Thresholds = DEFAULT_THRESHOLDS) -> None:
        self._limits = thresholds

    def problem(self, photo: Media) -> str:
        measures = measure(photo.data)
        found = self.judge(measures)
        if measures is not None:  # numbers only, never the photo, to tune the limits on real photos
            LOG.info("photo checked", extra={"width": measures.width, "height": measures.height,
                                              "brightness": measures.bright_p95, "blur": round(measures.blur, 3),
                                              "problem": found or "none"})
        return found

    def judge(self, measures: Measures | None) -> str:
        """The first problem found, or "" when the photo is good enough to read."""
        if measures is None:
            return UNREADABLE
        limits = self._limits
        pixels, long = measures.width * measures.height, max(measures.width, measures.height)
        if pixels < limits.min_pixels or long < limits.min_long_side:
            return TOO_SMALL
        if measures.bright_p95 < limits.min_bright_p95:
            return TOO_DARK
        if measures.blur > limits.max_blur:
            return BLURRY
        return ""


def measure(data: bytes) -> Measures | None:
    """The photo's size, brightness and blur score; None when it does not open as a whole image."""
    opened = _open_grey(data)
    if opened is None:
        return None
    grey, (width, height) = opened
    return Measures(width, height, _percentile(grey, 0.95), _blur(grey))


def resave(data: bytes) -> bytes | None:
    """Her photo as a new JPEG made from its pixels alone: turned the way she saw it, at most RESAVE_LONG_SIDE
    on its longer side, see-through parts on white. Nothing else of her file is kept: no EXIF (the phone,
    the time, the GPS position), no comment, no colour profile. None for anything the check would not
    open, under the same limits: these bytes come from strangers too."""
    try:
        with _DECODES, Image.open(io.BytesIO(data), formats=FORMATS) as image:
            if image.format != "MPO" and getattr(image, "n_frames", 1) > 1:
                return None  # an animation; a phone's MPO photo is saved as its main picture
            image.draft("RGB", (RESAVE_LONG_SIDE, RESAVE_LONG_SIDE))
            if image.width * image.height > RESAVE_MAX_PIXELS:
                return None
            upright = _to_rgb(ImageOps.exif_transpose(image))
            upright.thumbnail((RESAVE_LONG_SIDE, RESAVE_LONG_SIDE), Image.Resampling.LANCZOS)
            pixels_only = Image.frombytes("RGB", upright.size, upright.tobytes())  # a new image: no info carried
            buffer = io.BytesIO()
            pixels_only.save(buffer, "JPEG", quality=RESAVE_QUALITY)
    except Exception as error:
        LOG.info("photo did not open", extra={"error": type(error).__name__})
        return None
    return buffer.getvalue()


def _open_grey(data: bytes) -> tuple[Image.Image, tuple[int, int]] | None:
    """The photo in grey at working size, with the size she sent it at; None if it will not open.

    The bytes come from strangers, so any failure at all means "unreadable": Pillow's readers raise
    many kinds of error on broken files, and its size warning can be turned into an error elsewhere.
    """
    try:
        with _DECODES, Image.open(io.BytesIO(data), formats=FORMATS) as image:
            sent_size = image.size
            if image.format != "MPO" and getattr(image, "n_frames", 1) > 1:
                return None  # an animated WebP or PNG; a phone's MPO photo is judged by its main picture
            image.draft("L", (WORKING_SIZE, WORKING_SIZE))  # a JPEG decodes straight at 1/2, 1/4 or 1/8 size
            if image.width * image.height > MAX_DECODED_PIXELS:
                return None
            grey = _to_grey(image)
            grey.thumbnail((WORKING_SIZE, WORKING_SIZE), Image.Resampling.LANCZOS)
    except Exception as error:
        LOG.info("photo did not open", extra={"error": type(error).__name__})
        return None
    return grey, sent_size


def _to_grey(image: Image.Image) -> Image.Image:
    """8-bit grey as she would see it: 16-bit values scaled down, see-through parts shown on white.

    A label design exported as a PNG often has a see-through background; read plainly, it would look
    black and be sent back as "too dark". A 16-bit PNG read plainly would be clipped to white.
    """
    if image.mode.startswith("I;16"):
        return image.convert("I").point(lambda value: value / 256).convert("L")
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        with_alpha = image.convert("LA")
        white = Image.new("L", with_alpha.size, 255)
        return Image.composite(with_alpha.getchannel("L"), white, with_alpha.getchannel("A"))
    return image.convert("L")


def _to_rgb(image: Image.Image) -> Image.Image:
    """8-bit colour as she would see it, by _to_grey's rules: 16-bit values scaled, see-through parts on white."""
    if image.mode.startswith("I;16"):
        return _to_grey(image).convert("RGB")
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        with_alpha = image.convert("RGBA")
        white = Image.new("RGBA", with_alpha.size, (255, 255, 255, 255))
        return Image.alpha_composite(white, with_alpha).convert("RGB")
    return image.convert("RGB")


def _percentile(grey: Image.Image, fraction: float) -> int:
    histogram = grey.histogram()
    target = fraction * sum(histogram)
    return next(level for level, seen in enumerate(accumulate(histogram)) if seen >= target)


def _blur(grey: Image.Image) -> float:
    """The blur effect: the worse of its sideways and up-and-down scores."""
    if min(grey.size) < MIN_MEASURABLE:
        return 1.0
    calm = grey.filter(ImageFilter.MedianFilter(3))
    return max(_blur_along(calm, _ACROSS, _SOBEL_X), _blur_along(calm, _DOWN, _SOBEL_Y))


def _blur_along(grey: Image.Image, blur: ImageFilter.Filter, gradient: ImageFilter.Filter) -> float:
    detail = _edges(grey, gradient)
    lost = ImageChops.subtract(detail, _edges(grey.filter(blur), gradient))  # what a little more blur takes
    total = _sum(detail)
    return 1.0 - _sum(lost) / total if total else 1.0


def _edges(grey: Image.Image, gradient: ImageFilter.Filter) -> Image.Image:
    """Edge strength in one direction: the Sobel filter stores 128 + value / 8, so take its distance from 128."""
    return ImageChops.difference(grey.filter(gradient), Image.new("L", grey.size, 128))


def _sum(image: Image.Image) -> float:
    """The sum over all but a 3-pixel border, where the filters copy pixels instead of filtering them."""
    width, height = image.size
    return ImageStat.Stat(image.crop((3, 3, width - 3, height - 3))).sum[0]
