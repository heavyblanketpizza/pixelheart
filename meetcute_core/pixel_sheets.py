"""Frame geometry and limits for the sheets the pixel painter edits.

Portraits are two columns of square expressions, sprites four columns of
frames twice as tall as they are wide, and tilesheets 16 × 16 cells. Painting
keeps a sheet's width, so frame columns and tile numbers never shift; rows are
added or removed at the bottom only. Furniture is painted on 16 × 16 cells and
keeps its size exactly, because the game finds each frame by position.
"""
from __future__ import annotations

from dataclasses import dataclass
import io

from PIL import Image


MAX_CANVAS_PIXELS = 4_194_304
MAX_TILESHEET_SIDE = 2048
KINDS = {
    "portrait": "Portrait sheet",
    "sprite": "Sprite sheet",
    "tilesheet": "Tilesheet",
    "furniture": "Furniture",
    "prop": "Prop / Effect sheet",
    "temp_actor": "Creature / Cameo sheet",
}
_MIN_ROWS = {"portrait": 3, "sprite": 4, "tilesheet": 1, "furniture": 1, "prop": 1, "temp_actor": 1}
_FIXED_SIZE = {"furniture"}
_CUSTOM_FRAME_KINDS = {"prop", "temp_actor"}


class SheetError(ValueError):
    """A sheet cannot be painted or saved within MEETC#TE's limits."""


@dataclass(frozen=True)
class SheetSpec:
    kind: str
    width: int
    frame_width: int
    frame_height: int
    regular: bool

    @property
    def label(self):
        return KINDS[self.kind]

    @property
    def columns(self):
        return self.width // self.frame_width

    def rows(self, height):
        return height // self.frame_height

    def frame_count(self, height):
        return self.columns * self.rows(height)

    def frame_box(self, index, height):
        if not 0 <= index < self.frame_count(height):
            raise SheetError("Choose a frame inside the sheet.")
        left = index % self.columns * self.frame_width
        top = index // self.columns * self.frame_height
        return left, top, left + self.frame_width, top + self.frame_height

    def frame_at(self, x, y, height):
        if not (0 <= x < self.width and 0 <= y < height):
            return None
        return y // self.frame_height * self.columns + x // self.frame_width

    def can_add_row(self, height):
        new_height = height + self.frame_height
        if not self.regular or self.kind in _FIXED_SIZE or self.width * new_height > MAX_CANVAS_PIXELS:
            return False
        return self.kind != "tilesheet" or new_height <= MAX_TILESHEET_SIDE

    def can_remove_row(self, height):
        return self.regular and self.kind not in _FIXED_SIZE and self.rows(height) > _MIN_ROWS[self.kind]


def _check_canvas(width, height):
    if type(width) is not int or type(height) is not int or width < 1 or height < 1:
        raise SheetError("A sheet needs a positive width and height.")
    if width * height > MAX_CANVAS_PIXELS:
        raise SheetError("The painter edits sheets of up to 4,194,304 pixels, such as 2048 × 2048.")


def _check_frame_size(frame_size):
    if (not isinstance(frame_size, (tuple, list)) or len(frame_size) != 2
            or type(frame_size[0]) is not int or type(frame_size[1]) is not int
            or frame_size[0] < 1 or frame_size[1] < 1):
        raise SheetError("Frame size must be a positive (width, height) pair of integers.")
    return frame_size[0], frame_size[1]


def sheet_spec(kind, width, height, *, frame_size=None):
    """Frame geometry for a sheet; irregular sizes are painted as one frame."""
    if kind not in KINDS:
        raise SheetError("Choose a portrait sheet, sprite sheet, tilesheet, furniture, prop, or temp_actor.")
    _check_canvas(width, height)
    if kind in _CUSTOM_FRAME_KINDS:
        if frame_size is not None:
            frame = _check_frame_size(frame_size)
        elif kind == "temp_actor" and width >= 64 and width % 4 == 0 and height >= (width // 2) and height % (width // 2) == 0:
            frame = (width // 4, width // 2)
        else:
            frame = (width, height)
    elif kind in ("tilesheet", "furniture"):
        frame = (16, 16)
    elif kind == "portrait":
        frame = (width // 2, width // 2)
    else:
        frame = (width // 4, width // 2)
    regular = frame[0] > 0 and frame[1] > 0 and width % frame[0] == 0 and height % frame[1] == 0 and height >= frame[1]
    if not regular:
        frame = (width, height)
    return SheetSpec(kind, width, frame[0], frame[1], regular)


def new_sheet_size(kind, *, romanceable=False, columns=None, rows=None, frame_size=None):
    """A blank sheet matching the export template or custom frame layout for ``kind``."""
    if kind == "portrait":
        return 128, 192
    if kind == "sprite":
        return 64, 416 if romanceable else 128
    if kind == "tilesheet":
        cols = 16 if columns is None else columns
        row_count = 16 if rows is None else rows
        if type(cols) is not int or type(row_count) is not int or cols < 1 or row_count < 1:
            raise SheetError("Tilesheet columns and rows must be positive integers.")
        size = cols * 16, row_count * 16
        _check_canvas(*size)
        if max(size) > MAX_TILESHEET_SIDE:
            raise SheetError("Tilesheets can be up to 2048 pixels on each side.")
        return size
    if kind in _CUSTOM_FRAME_KINDS:
        default_frame = (16, 16) if kind == "prop" else (16, 32)
        fw, fh = _check_frame_size(frame_size) if frame_size is not None else default_frame
        cols = (1 if kind == "prop" else 4) if columns is None else columns
        row_count = 1 if rows is None else rows
        if type(cols) is not int or type(row_count) is not int or cols < 1 or row_count < 1:
            raise SheetError("Sheet frame columns and rows must be positive integers.")
        size = cols * fw, row_count * fh
        _check_canvas(*size)
        return size
    raise SheetError("Choose a portrait sheet, sprite sheet, tilesheet, prop, or temp_actor.")


def encode_png(image, *, max_bytes=None):
    """Encode an RGBA PNG, refusing results larger than the target accepts."""
    buffer = io.BytesIO()
    rgba = image if image.mode == "RGBA" else image.convert("RGBA")
    rgba.save(buffer, format="PNG", optimize=True)
    payload = buffer.getvalue()
    if max_bytes is not None and len(payload) > max_bytes:
        limit = f"{max_bytes / (1024 * 1024):.0f} MB" if max_bytes >= 1024 * 1024 else f"{max_bytes} bytes"
        raise SheetError(f"The flattened PNG is larger than {limit}. Simplify noisy areas or use fewer colors.")
    return payload


def open_png(payload):
    """Decode a still PNG into RGBA pixels within the painter's limits."""
    try:
        with Image.open(io.BytesIO(payload)) as image:
            if image.format != "PNG":
                raise SheetError("Choose a PNG image.")
            if getattr(image, "n_frames", 1) != 1:
                raise SheetError("Choose a still PNG, not an animated one.")
            _check_canvas(*image.size)
            return image.convert("RGBA")
    except SheetError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise SheetError(f"The PNG could not be read: {exc}") from exc
