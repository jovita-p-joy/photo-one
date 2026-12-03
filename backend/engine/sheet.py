"""4 x 6 inch print sheet: as many copies of the print photo as fit, with cut marks.

Customers print it at any photo lab or kiosk ("4x6" / 10x15 cm is the standard print) and
cut the copies out. The sheet is 1800 x 1200 px at 300 dpi. Each copy is the print output
resized to its exact mm size at 300 dpi, so on a 6x4 in print a 35x45 mm photo measures
35x45 mm. Saved as JPEG and as a one-page PDF whose page is exactly 6 x 4 in.

Pure engine code: returns bytes. All numbers come from engine/config.py.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from engine import config
from engine.export import resize_lanczos, srgb_icc
from engine.rules import MM_PER_INCH, Document, Output


@dataclass
class Sheet:
    rgb: np.ndarray = field(repr=False)
    jpeg: bytes = field(repr=False)
    pdf: bytes = field(repr=False)
    copies: int
    cols: int
    rows: int
    photo_px: tuple[int, int]      # one copy's size on the sheet, px at SHEET_DPI
    label: str

    def to_dict(self) -> dict:
        return {"copies": self.copies, "cols": self.cols, "rows": self.rows,
                "photo_px": list(self.photo_px), "size_px": [self.rgb.shape[1], self.rgb.shape[0]],
                "dpi": config.SHEET_DPI, "label": self.label}


def sheet_size() -> tuple[int, int]:
    return round(config.SHEET_WIDTH_IN * config.SHEET_DPI), round(config.SHEET_HEIGHT_IN * config.SHEET_DPI)


def photo_size_on_sheet(output: Output) -> tuple[int, int]:
    """The print output's mm size in px at the sheet's dpi (35 mm at 300 dpi = 413 px)."""
    return (round(output.width_mm / MM_PER_INCH * config.SHEET_DPI),
            round(output.height_mm / MM_PER_INCH * config.SHEET_DPI))


def sheet_layout(photo_w: int, photo_h: int) -> tuple[int, int]:
    """(cols, rows) that fit inside the margins, with a gap between copies and the text strip
    at the bottom. n copies need n*size + (n-1)*gap, so n = (space + gap) // (size + gap)."""
    w, h = sheet_size()
    m, g = config.SHEET_MARGIN_PX, config.SHEET_GAP_PX
    avail_w = w - 2 * m
    avail_h = h - 2 * m - config.SHEET_TEXT_STRIP_PX
    return max(0, (avail_w + g) // (photo_w + g)), max(0, (avail_h + g) // (photo_h + g))


def _cut_marks(draw: ImageDraw.ImageDraw, x: int, y: int, pw: int, ph: int) -> None:
    """Short grey lines continuing each edge of the photo outward from each corner, a few px
    away from it, so they sit in the gap/margin and never on the photo itself."""
    length, off = config.SHEET_CUT_MARK_PX, config.SHEET_CUT_MARK_OFFSET_PX
    col, wid = config.SHEET_CUT_MARK_RGB, config.SHEET_CUT_MARK_WIDTH_PX
    x1, y1 = x + pw - 1, y + ph - 1  # last pixel column / row of the photo
    for cx, sx in ((x, -1), (x1, 1)):          # left / right edge, and which way is "out"
        for cy, sy in ((y, -1), (y1, 1)):      # top / bottom edge
            # horizontal mark on the row of this corner, outside the photo
            draw.line([(cx + sx * off, cy), (cx + sx * (off + length), cy)], fill=col, width=wid)
            # vertical mark on the column of this corner, outside the photo
            draw.line([(cx, cy + sy * off), (cx, cy + sy * (off + length))], fill=col, width=wid)


def make_sheet(print_rgb: np.ndarray, output: Output, document: Document) -> Sheet:
    """Lay out copies of `print_rgb` (the document's print output) on a 6x4 in sheet."""
    if output.kind != "print":
        raise ValueError(f"the print sheet needs a print output, got '{output.id}' ({output.kind})")
    pw, ph = photo_size_on_sheet(output)
    cols, rows = sheet_layout(pw, ph)
    if cols * rows == 0:
        raise ValueError(f"a {output.width_mm:g}x{output.height_mm:g} mm photo does not fit on the sheet")
    photo = Image.fromarray(resize_lanczos(print_rgb, (pw, ph)))

    w, h = sheet_size()
    m, g = config.SHEET_MARGIN_PX, config.SHEET_GAP_PX
    grid_w, grid_h = cols * pw + (cols - 1) * g, rows * ph + (rows - 1) * g
    area_h = h - 2 * m - config.SHEET_TEXT_STRIP_PX   # the space above the text strip
    x0, y0 = (w - grid_w) // 2, m + (area_h - grid_h) // 2  # grid centred in that space

    sheet = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    for r in range(rows):
        for c in range(cols):
            x, y = x0 + c * (pw + g), y0 + r * (ph + g)
            sheet.paste(photo, (x, y))
            _cut_marks(draw, x, y, pw, ph)

    label = f"Photo One · {document.name} · {output.width_mm:g}x{output.height_mm:g} mm"
    font = ImageFont.load_default(size=config.SHEET_TEXT_SIZE_PX)  # Pillow's built-in font
    strip_top = h - m - config.SHEET_TEXT_STRIP_PX
    draw.text((w // 2, strip_top + config.SHEET_TEXT_STRIP_PX // 2), label,
              fill=config.SHEET_TEXT_RGB, font=font, anchor="mm")  # "mm" = centred both ways

    dpi = (config.SHEET_DPI, config.SHEET_DPI)
    jpg = io.BytesIO()
    sheet.save(jpg, format="JPEG", quality=config.SHEET_JPEG_QUALITY, dpi=dpi, icc_profile=srgb_icc())
    pdf = io.BytesIO()
    # resolution = px per inch, so the PDF page is 1800/300 x 1200/300 = 6 x 4 in exactly.
    # quality reaches the JPEG encoder Pillow uses inside the PDF.
    sheet.save(pdf, format="PDF", resolution=float(config.SHEET_DPI), quality=config.SHEET_JPEG_QUALITY)
    return Sheet(np.asarray(sheet), jpg.getvalue(), pdf.getvalue(), cols * rows, cols, rows, (pw, ph), label)
