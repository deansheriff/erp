"""Offer letter PDFs (ADR 0040, 17e), drawn on demand from the letter fixed when the offer
was approved, with reportlab's built-in fonts. They have no naira sign, so "₦" becomes
"NGN "."""

import io
import textwrap

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

INK = (0.086, 0.086, 0.165)
MUTED = (0.384, 0.384, 0.502)
LINE = (0.894, 0.894, 0.933)
WIDTH, HEIGHT = A4
LEFT, RIGHT = 25 * mm, WIDTH - 25 * mm
TOP, BOTTOM = float(HEIGHT - 25 * mm), float(25 * mm)
LEADING = 15
WRAP = 88  # characters a line at 10.5 pt across the text width


def _plain(text: str) -> str:
    """What the built-in fonts can draw (Latin-1)."""
    text = text.replace("₦", "NGN ").replace("–", "-").replace("—", "-")  # noqa: RUF001
    text = text.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")  # noqa: RUF001
    return text.encode("latin-1", "replace").decode("latin-1")


def offer_letter(*, organisation: str, number: str, dated: str, letter: str) -> bytes:
    buffer = io.BytesIO()
    pdf = Canvas(buffer, pagesize=A4)
    pdf.setTitle(f"Offer {number}")
    pdf.setAuthor(_plain(organisation))

    def header() -> float:
        pdf.setFillColorRGB(*INK)
        pdf.setFont("Helvetica-Bold", 14)
        pdf.drawString(LEFT, TOP, _plain(organisation))
        pdf.setFont("Helvetica", 9)
        pdf.setFillColorRGB(*MUTED)
        pdf.drawRightString(RIGHT, TOP, f"{number} · {dated}".replace("·", "-"))
        pdf.setStrokeColorRGB(*LINE)
        pdf.line(LEFT, TOP - 8, RIGHT, TOP - 8)
        pdf.setFillColorRGB(*INK)
        pdf.setFont("Helvetica", 10.5)
        return TOP - 30

    y = header()
    for paragraph in _plain(letter).split("\n"):
        lines = textwrap.wrap(paragraph, WRAP) or [""]
        for line in lines:
            if y < BOTTOM:
                pdf.showPage()
                y = header()
            pdf.drawString(LEFT, y, line)
            y -= LEADING
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
