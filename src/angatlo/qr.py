"""A QR code drawn as inline SVG: on the printed guide (cli/whatsapp_guide.py), and on the chat page's "Scan to
open on your phone" (webchat.py)."""
import segno

QR_ERROR = "m"  # QR error correction "M": still reads with 15% of it smudged or folded
QR_BORDER = 2  # white modules around the code, inside its own white box


def qr_svg(link: str) -> str:
    """`link` as a QR code, for an HTML page: inline SVG with no size of its own, so its box sets its size."""
    return segno.make_qr(link, error=QR_ERROR).svg_inline(scale=1, border=QR_BORDER, omitsize=True)
