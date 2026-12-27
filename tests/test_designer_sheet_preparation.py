"""Offline fixtures for the designer's sheet prompts and image normalization."""
import io
import unittest

from PIL import Image, PngImagePlugin

from meetcute_core.pixel_sheets import SheetError, encode_png, open_png
from meetcute_designer.artwork import artwork_request, prepare_artwork


def frame_color(index):
    return 20 + index * 4, 125, 25, 255


def grid(columns, rows, *, portrait=False, background=(0, 0, 0, 0)):
    width, height = (64, 64) if portrait else (16, 32)
    image = Image.new("RGBA", (width * columns, height * rows), background)
    for index in range(columns * rows):
        left = (index % columns) * width
        top = (index // columns) * height
        image.paste(frame_color(index), (left + 4, top + 4, left + width - 4, top + height - 1))
    return image


def gradient(image):
    """A high-color fixture with soft edges, like an illustration at provider resolution."""
    image.putdata([(x % 256, y % 256, (x + y) % 256, image.getpixel((x, y))[3])
                   for y in range(image.height) for x in range(image.width)])
    return image.resize((image.width * 3, image.height * 3), Image.Resampling.BILINEAR)


class ArtworkPromptTests(unittest.TestCase):
    def test_prompts_match_each_layout(self):
        for kind, romance, ratio, phrases in (
            ("portrait", False, "2:3", ("2 columns", "neutral, happy", "sad, unique", "love, angry")),
            ("sprite", False, "1:2", ("4 columns", "down (toward viewer), right, up (away), left")),
            ("sprite", True, "1:1", ("8 columns", "4 rows", "left-facing kiss", "wedding clothes")),
            ("residence", False, "1:1", ("16×48 wallpaper", "32×32 square", "seamless floor")),
            ("furniture", False, "1:1", ("32×32 sprite", "decorative furniture")),
        ):
            with self.subTest(kind=kind, romance=romance):
                prompt, actual = artwork_request(kind, "A tailor with round glasses", romanceable=romance)
                self.assertEqual(actual, ratio)
                self.assertIn("A tailor with round glasses", prompt)
                for phrase in phrases:
                    self.assertIn(phrase, prompt)

    def test_rejects_invalid_request_before_generation(self):
        for kind, description in (("tilesheet", "House"), ("portrait", "   "), ("sprite", None)):
            with self.assertRaises(SheetError):
                artwork_request(kind, description, romanceable=False)


class ArtworkPreparationTests(unittest.TestCase):
    def test_pixelation_hardens_edges_and_reduces_colors_once_across_the_whole_image(self):
        for kind, image, size in (
            ("portrait", grid(2, 3, portrait=True), (128, 192)),
            ("sprite", grid(4, 4), (64, 128)),
            ("sprite", grid(8, 4), (64, 416)),
            ("furniture", grid(2, 1), (32, 32)),
            ("residence", Image.new("RGBA", (48, 48), "white"), (48, 48)),
        ):
            with self.subTest(kind=kind, size=size):
                romance = size[1] == 416
                payload = encode_png(gradient(image))
                png = prepare_artwork(payload, kind, romanceable=romance)
                with open_png(png) as result:
                    self.assertEqual(result.size, size)
                    visible = {p for p in result.get_flattened_data() if p[3]}
                    self.assertGreater(len(visible), 1)
                    self.assertLessEqual(len(visible), 64)
                    self.assertEqual({p[3] for p in visible}, {255})
                    if kind != "residence":
                        self.assertEqual(result.getpixel((0, 0)), (0, 0, 0, 0))
                self.assertEqual(prepare_artwork(png, kind, romanceable=romance), png)

    def test_pixelation_averages_each_cell_after_keying_without_pink_spill(self):
        image = Image.new("RGB", (64, 64), (255, 0, 255))
        image.paste((0, 100, 40), (12, 12, 52, 52))
        image.putpixel((12, 12), (255, 0, 255))
        image.putpixel((14, 14), (0, 200, 40))
        with open_png(prepare_artwork(encode_png(image), "furniture", romanceable=False)) as result:
            self.assertEqual(result.getpixel((0, 0)), (0, 0, 0, 0))
            red, green, blue, alpha = result.getpixel((6, 6))
            self.assertEqual((red, alpha), (0, 255))
            # Premultiplied alpha can round the remaining channels by one.
            self.assertAlmostEqual(green, 100, delta=1)
            self.assertAlmostEqual(blue, 40, delta=1)
            self.assertEqual(result.getpixel((7, 7)), (0, 125, 40, 255))

    def test_residence_keeps_opaque_magenta_and_repeats_the_floor_without_wall_bleed(self):
        image = Image.new("RGB", (1024, 1024), "teal")
        image.paste("magenta", (0, 0, 341, 1024))
        image.paste("black", (341, 683, 1024, 1024))
        with open_png(prepare_artwork(encode_png(image), "residence", romanceable=False)) as result:
            self.assertEqual(result.crop((0, 0, 16, 48)).getcolors(), [(768, (255, 0, 255, 255))])
            self.assertEqual(result.crop((16, 0, 48, 48)).getcolors(), [(1536, (0, 128, 128, 255))])

    def test_rejects_unusable_home_art(self):
        for kind, color in (("furniture", "white"), ("furniture", 0), ("residence", 0)):
            payload = encode_png(Image.new("RGBA", (48, 48), color))
            with self.subTest(kind=kind, color=color), self.assertRaises(SheetError):
                prepare_artwork(payload, kind, romanceable=False)

    def test_portrait_downscales_to_exact_rgba_and_discards_metadata(self):
        image = grid(2, 3, portrait=True)
        image.putpixel((12, 23), (255, 0, 255, 255))  # Real alpha. Magenta clothing survives.
        notes = PngImagePlugin.PngInfo()
        notes.add_text("Comment", "Private model prompt")
        raw = io.BytesIO()
        image.resize((1024, 1536), Image.Resampling.NEAREST).save(raw, "PNG", pnginfo=notes)
        png = prepare_artwork(raw.getvalue(), "portrait", romanceable=True)
        with open_png(png) as sheet:
            self.assertEqual(sheet.size, (128, 192))
            self.assertEqual(sheet.tobytes(), image.tobytes())
            self.assertNotIn("Comment", sheet.info)

    def test_jpeg_chroma_key_and_nine_by_sixteen_walk(self):
        image = grid(4, 4, background=(253, 2, 251, 255))
        raw = io.BytesIO()
        image.convert("RGB").resize((576, 1024), Image.Resampling.NEAREST).save(raw, "JPEG")
        with open_png(prepare_artwork(raw.getvalue(), "sprite", romanceable=False)) as sheet:
            self.assertEqual(sheet.size, (64, 128))
            for index in range(16):
                x, y = index % 4 * 16, index // 4 * 32
                self.assertEqual(sheet.getpixel((x, y))[3], 0)
                self.assertEqual(sheet.getpixel((x + 8, y + 15))[3], 255)
                self.assertAlmostEqual(sheet.getpixel((x + 8, y + 15))[0], frame_color(index)[0], delta=4)

    def test_walking_grid_accepts_both_openai_portrait_presets(self):
        image = grid(4, 4)
        for size in ((768, 1536), (1024, 1536)):
            payload = encode_png(image.resize(size, Image.Resampling.NEAREST))
            with open_png(prepare_artwork(payload, "sprite", romanceable=False)) as sheet:
                self.assertEqual(sheet.size, (64, 128))
                self.assertEqual(sheet.tobytes(), image.tobytes())

    def test_romance_repacking_keeps_walks_kiss_and_wedding_positions(self):
        image = grid(8, 4)
        raw = io.BytesIO()
        image.resize((1024, 1024), Image.Resampling.NEAREST).save(raw, "WEBP", lossless=True)
        with open_png(prepare_artwork(raw.getvalue(), "sprite", romanceable=True)) as sheet:
            self.assertEqual(sheet.size, (64, 416))
            for dest, src in [*zip(range(16), range(16)), (28, 16), (48, 28), (49, 29), (50, 30)]:
                self.assertEqual(sheet.getpixel((dest % 4 * 16 + 8, dest // 4 * 32 + 15)), frame_color(src))
            self.assertIsNone(sheet.crop((0, 128, 64, 224)).getbbox())

    def test_already_native_romance_sheet_is_untouched(self):
        image = grid(4, 13)
        for size in ((64, 416), (128, 832)):
            payload = encode_png(image.resize(size, Image.Resampling.NEAREST))
            with open_png(prepare_artwork(payload, "sprite", romanceable=True)) as sheet:
                self.assertEqual(sheet.tobytes(), image.tobytes())

    def test_missing_required_frames_block_output(self):
        for index in (0, 15, 28, 48, 49, 50):
            image = grid(4, 13)
            left, top = index % 4 * 16, index // 4 * 32
            image.paste((0, 0, 0, 0), (left, top, left + 16, top + 32))
            with self.assertRaisesRegex(SheetError, f"frame {index} is empty"):
                prepare_artwork(encode_png(image), "sprite", romanceable=True)

    def test_rejects_opaque_or_unsuitable_grids(self):
        for size, reason in (((128, 192), "background"), ((96, 144), "grid"), ((512, 128), "grid")):
            with self.assertRaisesRegex(SheetError, reason):
                prepare_artwork(encode_png(Image.new("RGB", size, "white")), "portrait", romanceable=False)

    def test_rejects_unsafe_malformed_and_animated_results(self):
        animated = io.BytesIO()
        image = grid(4, 4)
        image.save(animated, "PNG", save_all=True, append_images=[image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)])
        oversized = io.BytesIO()
        Image.new("L", (2048, 2049)).save(oversized, "PNG")
        for payload in (b"", b"secret raw response", encode_png(image)[:60], animated.getvalue(),
                        oversized.getvalue(), bytes(16 * 1024 * 1024 + 1)):
            with self.assertRaises(SheetError) as error:
                prepare_artwork(payload, "sprite", romanceable=False)
            self.assertNotIn("secret", str(error.exception))


if __name__ == "__main__":
    unittest.main()
