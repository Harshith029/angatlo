"""Measure label photos the way the photo check does, to tune its thresholds on real photos.

    python -m angatlo.cli.photo_check PHOTO_OR_FOLDER [...]

Each photo gets one line: its size, how bright its brightest 5% is (0 to 255), its blur score
(0 sharp, 1 blurry) and what the check would tell the maker ("ok", "blurry", "too dark"...).
Nothing leaves the computer.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

from angatlo.adapters.photo_check import PhotoCheck, measure

PHOTO_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp"})
MAX_PHOTO_BYTES = 16 * 1024 * 1024  # the most WhatsApp lets her send, as in the server


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m angatlo.cli.photo_check",
                                     description="Measure label photos the way the photo check does.")
    parser.add_argument("paths", nargs="+", type=Path, help="photos, or folders of photos")
    args = parser.parse_args(argv)
    check = PhotoCheck()
    print(f"{'photo':40} {'size':>11} {'bright':>6} {'blur':>5}  verdict")
    for path in _photos(args.paths):
        name = _printable(path.name)
        try:
            if path.stat().st_size > MAX_PHOTO_BYTES:
                print(f"{name:40} skipped: over 16 MB, more than WhatsApp would send")
                continue
            data = path.read_bytes()
        except OSError as error:
            print(f"{name:40} cannot read ({error.strerror or type(error).__name__})")
            continue
        seen = measure(data)
        verdict = check.judge(seen) or "ok"
        if seen is None:
            print(f"{name:40} {'-':>11} {'-':>6} {'-':>5}  {verdict}")
        else:
            size = f"{seen.width}x{seen.height}"
            print(f"{name:40} {size:>11} {seen.bright_p95:>6} {seen.blur:>5.2f}  {verdict}")
    return 0


def _printable(name: str) -> str:
    """A file name safe to print: control characters, which could drive the terminal, become '?'."""
    return "".join(char if char.isprintable() else "?" for char in name)


def _photos(paths: Iterable[Path]) -> list[Path]:
    """The given files, and the photos inside the given folders, in name order."""
    found: list[Path] = []
    for path in paths:
        if not path.is_dir():
            found.append(path)
            continue
        try:
            found.extend(sorted(p for p in path.iterdir() if p.suffix.lower() in PHOTO_SUFFIXES))
        except OSError as error:  # a locked folder, say: name it and measure the rest
            print(f"{_printable(str(path))}: the folder could not be listed ({type(error).__name__})")
    return found


if __name__ == "__main__":
    sys.exit(main())
