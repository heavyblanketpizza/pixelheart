"""Turn a generated sheet, decorative object, pair of finishes or event asset into game pixels."""
from __future__ import annotations

import io
import warnings

from PIL import Image, ImageChops

from meetcute_core.artwork import MAX_ARTWORK_BYTES, MAX_ARTWORK_PIXELS
from meetcute_core.pixel_sheets import SheetError, encode_png, new_sheet_size, sheet_spec


# In a square image eight 16×32 characters fit across four rows. Each half-row
# goes into one game row. Unrequested extra animation slots stay transparent.
_ROMANCE_ROWS = (0, 1, 2, 3, 7, 8, 11, 12)
_FORMATS = ("PNG", "JPEG", "WEBP")
HOME_SIZES = {"residence": (48, 48), "furniture": (32, 32)}
EVENT_ARTWORK_KINDS = ("event_outfit_sprite", "event_outfit_portrait", "event_prop", "event_temp_actor")
ITEM_ARTWORK_KINDS = ("custom_item",)
ARTWORK_KINDS = ("portrait", "sprite", *HOME_SIZES, *EVENT_ARTWORK_KINDS, *ITEM_ARTWORK_KINDS)
_PALETTE_SIZE = 64


def _check_options(kind: str, romanceable: bool) -> None:
    if kind not in ARTWORK_KINDS or type(romanceable) is not bool:
        raise SheetError("Choose a supported artwork kind and a valid romance setting.")


def _validated_frame_size(frame_size: tuple[int, int] | None, default: tuple[int, int], *, limit: int = 512) -> tuple[int, int]:
    if frame_size is None:
        return default
    if (
        not isinstance(frame_size, (tuple, list))
        or len(frame_size) != 2
        or type(frame_size[0]) is not int
        or type(frame_size[1]) is not int
        or not (1 <= frame_size[0] <= limit and 1 <= frame_size[1] <= limit)
    ):
        raise SheetError(f"Frame dimensions must be two integers from 1 to {limit}.")
    return (frame_size[0], frame_size[1])


def _ratio_for_frame(fw: int, fh: int) -> str:
    if fh >= fw * 1.5:
        return "1:2"
    if fh >= fw * 1.25:
        return "2:3"
    return "1:1"


def artwork_request(
    kind: str,
    description: str,
    *,
    romanceable: bool = False,
    frame_size: tuple[int, int] | None = None,
) -> tuple[str, str]:
    """Describe the exact grid. The provider adds its own background instruction."""
    _check_options(kind, romanceable)
    if not isinstance(description, str) or not description.strip():
        raise SheetError("Describe the artwork to generate.")

    if kind in HOME_SIZES:
        layout = (
            "Draw a square texture atlas. Fill the left third with one 16×48 wallpaper strip "
            "that repeats horizontally, including upper trim, wall and baseboard in equal thirds. "
            "Fill the right two thirds with a seamless floor pattern viewed from above. "
            "Its top 32×32 square repeats vertically into the bottom 16 pixels. "
            "Cover every pixel. No scene, furniture, gutters or margins."
            if kind == "residence" else
            "Draw one complete decorative furniture object for a square 32×32 sprite. "
            "Show the front and a little of the top as seen in a top-down RPG. Center it "
            "horizontally, with its base at the bottom edge. Leave clear space around the "
            "silhouette. No room, floor, cast shadow, extra views or other objects."
        )
        return (
            f"Draw original pixel art for a farming RPG.\n{description.strip()}\n{layout} "
            "Use crisp square pixels and a small palette. No labels, text, grid lines or borders.",
            "1:1",
        )

    if kind == "custom_item":
        layout = (
            "Draw one complete standalone inventory item icon for a 16×16 pixel sprite. "
            "Show a crisp, readable silhouette in a cozy farming RPG style, centered with roughly "
            "1 pixel of breathing room on every edge. No border, slot frame, ground shadow, scenery, "
            "extra views or other objects."
        )
        return (
            f"Draw original pixel art for a farming RPG inventory item icon.\n{description.strip()}\n{layout} "
            "Use crisp square pixels and a small palette. No labels, text, grid lines or borders.",
            "1:1",
        )

    if kind == "event_prop":
        fw, fh = _validated_frame_size(frame_size, (16, 16))
        ratio = _ratio_for_frame(fw, fh)
        wide_note = " Center the wide silhouette vertically with clear padding above and below." if fw > fh else ""
        layout = (
            f"Draw one complete standalone cutscene prop object for a {fw}×{fh} pixel sprite. "
            "Show it in a cozy top-down farming RPG style, centered with clear space around the silhouette."
            f"{wide_note} No room, floor, ground shadow, extra views or other objects."
        )
        return (
            f"Draw original pixel art for a farming RPG cutscene prop.\n{description.strip()}\n{layout} "
            "Use crisp square pixels and a small palette. No labels, text, grid lines or borders.",
            ratio,
        )

    if kind == "event_temp_actor":
        fw, fh = _validated_frame_size(frame_size, (16, 32), limit=256)
        ratio = _ratio_for_frame(fw, fh)
        layout = (
            f"Full-body sprites for {fw}×{fh} cells. Center each figure, base aligned near the bottom. "
            "Exactly 4 columns and 4 rows. From top to bottom the four rows show facing down (toward viewer), "
            "right, up (away), left, with four walk/idle frames per row."
        )
        return (
            f"Draw one original pixel art directional sprite sheet for a farming RPG.\n{description.strip()}\n{layout}\n"
            "Use crisp, square pixels, strong silhouettes and a small shared palette. Keep identity, "
            "proportions and colors consistent. Divide the entire canvas into equal cells without gutters "
            "or outer margins. Keep one complete pose inside each cell with clear space around it. "
            "No text, labels, grid lines, scenery, shadows on the ground or decorative borders.",
            ratio,
        )

    if kind in ("portrait", "event_outfit_portrait"):
        ratio = "2:3"
        layout = (
            "Six head-and-shoulders portraits in exactly 2 columns and 3 rows of square 64×64 cells. "
            "Keep the head size, viewpoint, shoulders and eye line aligned. "
            "From left to right, draw neutral, happy in row 1, sad, unique (surprised) in row 2, "
            "and love, angry in row 3."
        )
        sheet_label = "portrait"
    else:
        layout = (
            "Full-body sprites for 16×32 cells. Center each body, feet on the same baseline near the "
            "bottom. Each four-frame walk shows standing, left foot forward, standing, right foot forward. "
        )
        if kind == "sprite" and romanceable:
            ratio = "1:1"
            layout += (
                "Exactly 8 columns and 4 rows, two groups of four sprites per row. "
                "In row 1 walk down (toward viewer), then walk right. In row 2 walk up (away), then walk left. "
                "In row 3 draw four kiss poses starting with a left-facing kiss, then four happy gestures. "
                "In row 4 show the character in wedding clothes in four celebratory poses, then standing facing the viewer, "
                "standing facing left, kissing left, and smiling facing the viewer. Draw the character alone."
            )
        else:
            ratio = "1:2"
            layout += (
                "Exactly 4 columns and 4 rows. From top to bottom the four rows show the character "
                "walking down (toward viewer), right, up (away), left."
            )
        sheet_label = "sprite"
    prompt = (
        f"Draw one original pixel art {sheet_label} sheet for a farming RPG. Depict this character.\n{description.strip()}\n"
        f"{layout}\n"
        "Use crisp, square pixels, strong silhouettes and a small shared palette. Keep identity, "
        "proportions and colors consistent. Divide the entire canvas into equal cells without gutters "
        "or outer margins. Keep one complete pose inside each cell with clear space around it. "
        "No text, labels, grid lines, scenery, shadows on the ground or decorative borders."
    )
    return prompt, ratio


def _decode(payload: bytes) -> Image.Image:
    if not isinstance(payload, bytes) or not payload:
        raise SheetError("The provider returned no image data.")
    if len(payload) > 16 * 1024 * 1024:
        raise SheetError("The generated image exceeds 16 MB. Choose a smaller output.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(payload), formats=_FORMATS) as source:
                if source.width * source.height > MAX_ARTWORK_PIXELS:
                    raise SheetError("The generated image exceeds 4,194,304 pixels. Choose a smaller output.")
                if getattr(source, "n_frames", 1) != 1 or getattr(source, "is_animated", False):
                    raise SheetError("The provider returned an animation. Request one still sheet.")
                source.verify()
            with Image.open(io.BytesIO(payload), formats=_FORMATS) as source:
                return source.convert("RGBA")
    except SheetError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, OSError,
            SyntaxError, TypeError, ValueError, OverflowError) as exc:
        raise SheetError("The generated image could not be read. Request a still PNG, JPEG or WebP.") from exc


def _clear_background(source: Image.Image) -> None:
    # Only key opaque responses. A real alpha channel allows magenta clothing.
    # Remove the key before averaging so it cannot bleed into the silhouette.
    if source.getchannel("A").getextrema()[0] >= 128:
        red, green, blue, alpha = source.split()
        magenta = ImageChops.darker(red, blue)
        excess = ImageChops.subtract(magenta, green)
        mask = ImageChops.darker(magenta.point(lambda v: 255 if v >= 175 else 0),
                                 excess.point(lambda v: 255 if v >= 125 else 0))
        source.putalpha(ImageChops.subtract(alpha, mask))


def _pixelate(source: Image.Image, size: tuple[int, int], kind: str) -> Image.Image:
    """Average each game pixel, then harden edges and share one palette across frames."""
    if kind != "residence":
        _clear_background(source)
    # BOX samples non-overlapping cells with premultiplied alpha. No interpolation
    # between adjacent frames and no second reduction of an already native sprite.
    grid = source.resize(size, Image.Resampling.BOX)
    if kind == "residence":
        # The game uses only the upper square of the flooring. Show its true repeat.
        grid.paste(grid.crop((16, 0, 48, 16)), (16, 32))

    pixels = grid.get_flattened_data()
    visible = [pixel[:3] for pixel in pixels if pixel[3] >= 128]
    if len(set(visible)) > _PALETTE_SIZE:
        # Exclude transparent padding from the color budget and avoid dither
        # that would move around from one animation frame to the next.
        samples = Image.new("RGB", (len(visible), 1))
        samples.putdata(visible)
        reduced = samples.quantize(colors=_PALETTE_SIZE, method=Image.Quantize.MEDIANCUT,
                                   dither=Image.Dither.NONE)
        visible = reduced.convert("RGB").get_flattened_data()
    colors = iter(visible)
    grid.putdata([(*next(colors), 255) if pixel[3] >= 128 else (0, 0, 0, 0) for pixel in pixels])
    grid.info.clear()
    return grid


def prepare_artwork(
    payload: bytes,
    kind: str,
    *,
    romanceable: bool = False,
    frame_size: tuple[int, int] | None = None,
) -> bytes:
    """Pixelate and validate the provider response before preview or import."""
    _check_options(kind, romanceable)

    if kind == "custom_item":
        with _decode(payload) as source:
            if source.width < 16 or source.height < 16 or not 0.8 <= (source.width / source.height) <= 1.25:
                raise SheetError("The image does not fit the 16×16 item icon grid. Request a square icon in the specified layout.")
            grid = _pixelate(source, (16, 16), kind)
        with grid:
            low, high = grid.getchannel("A").getextrema()
            if (low, high) != (0, 255):
                raise SheetError("Request a single 16×16 item icon with a clear background.")
            return encode_png(grid, max_bytes=MAX_ARTWORK_BYTES)

    if kind == "event_prop":
        fw, fh = _validated_frame_size(frame_size, (16, 16))
        with _decode(payload) as source:
            relative_width = (source.width * fh) / (source.height * fw)
            max_rel = 1.35 if fh > fw else 1.25
            if source.width >= fw and source.height >= fh and 0.8 <= relative_width <= max_rel:
                grid = _pixelate(source, (fw, fh), kind)
            elif fw > fh and source.width >= fw and source.height >= fw and 0.8 <= (source.width / source.height) <= 1.25:
                square = _pixelate(source, (fw, fw), kind)
                top = (fw - fh) // 2
                grid = square.crop((0, top, fw, top + fh))
                square.close()
            else:
                raise SheetError(f"The image does not fit the {fw}×{fh} prop grid. Request the complete prop in the specified layout.")
        with grid:
            low, high = grid.getchannel("A").getextrema()
            if (low, high) != (0, 255):
                raise SheetError("Request a single prop object with a clear background.")
            return encode_png(grid, max_bytes=MAX_ARTWORK_BYTES)

    if kind == "event_temp_actor":
        fw, fh = _validated_frame_size(frame_size, (16, 32), limit=256)
        size = (fw * 4, fh * 4)
        with _decode(payload) as source:
            relative_width = (source.width * size[1]) / (source.height * size[0])
            max_rel = 1.35 if fh >= fw * 1.5 else 1.25
            if source.width < size[0] or source.height < size[1] or not 0.8 <= relative_width <= max_rel:
                raise SheetError(f"The image does not fit the {size[0]}×{size[1]} temp actor grid. Request the complete 4×4 sheet.")
            grid = _pixelate(source, size, kind)
        with grid, Image.new("RGBA", size) as sheet:
            sheet.paste(grid)
            alpha = sheet.getchannel("A")
            for index in range(16):
                col, row = index % 4, index // 4
                box = (col * fw, row * fh, (col + 1) * fw, (row + 1) * fh)
                low, high = alpha.crop(box).getextrema()
                if high < 128:
                    raise SheetError(f"Generated event_temp_actor frame {index} is empty. Request a sheet with every pose.")
                if low >= 128:
                    raise SheetError(f"Generated event_temp_actor frame {index} has no clear background. Request separated poses.")
            return encode_png(sheet, max_bytes=MAX_ARTWORK_BYTES)

    # Map event outfit sheets onto the proven non-romanceable sprite / portrait paths.
    effective_kind = (
        "sprite" if kind == "event_outfit_sprite"
        else "portrait" if kind == "event_outfit_portrait"
        else kind
    )
    effective_romance = False if kind in ("event_outfit_sprite", "event_outfit_portrait") else romanceable

    size = HOME_SIZES.get(effective_kind) or new_sheet_size(effective_kind, romanceable=effective_romance)
    with _decode(payload) as source:
        # Also accept a provider that returned the tall, game-ready romance layout.
        native_shape = source.width * size[1] == source.height * size[0]
        packed = effective_kind == "sprite" and effective_romance and not native_shape
        grid_size = (128, 128) if packed else size
        relative_width = (source.width * grid_size[1]) / (source.height * grid_size[0])
        # The walking grid can arrive at 9:16 (Gemini) or 2:3 (older OpenAI).
        max_relative_width = 1.35 if effective_kind == "sprite" and not effective_romance else 1.25
        if (source.width < grid_size[0] or source.height < grid_size[1]
                or not 0.8 <= relative_width <= max_relative_width):
            raise SheetError(f"The image does not fit the {kind} grid. Request the complete artwork in the specified layout.")
        grid = _pixelate(source, grid_size, effective_kind)

    if effective_kind in HOME_SIZES:
        with grid:
            low, high = grid.getchannel("A").getextrema()
            if effective_kind == "residence" and low == 0:
                raise SheetError("The wall or floor has gaps. Request opaque patterns that fill the canvas.")
            if effective_kind == "furniture" and (low, high) != (0, 255):
                raise SheetError("Request a single furniture object with a clear background.")
            return encode_png(grid, max_bytes=MAX_ARTWORK_BYTES)

    spec = sheet_spec(effective_kind, *size)
    with grid, Image.new("RGBA", size) as sheet:
        if packed:
            for index, row in enumerate(_ROMANCE_ROWS):
                x = index % 2 * size[0]
                y = index // 2 * spec.frame_height
                strip = grid.crop((x, y, x + size[0], y + spec.frame_height))
                sheet.paste(strip, (0, row * spec.frame_height))
        else:
            # A fresh canvas keeps provider metadata out of the project.
            sheet.paste(grid)
        required = list(range(6 if effective_kind == "portrait" else 16))
        if effective_kind == "sprite" and effective_romance:
            required.extend((28, 48, 49, 50))
        alpha = sheet.getchannel("A")
        for index in required:
            low, high = alpha.crop(spec.frame_box(index, sheet.height)).getextrema()
            if high < 128:
                raise SheetError(f"Generated {kind} frame {index} is empty. Request a sheet with every pose.")
            if low >= 128:
                raise SheetError(f"Generated {kind} frame {index} has no clear background. Request separated poses.")
        return encode_png(sheet, max_bytes=MAX_ARTWORK_BYTES)
