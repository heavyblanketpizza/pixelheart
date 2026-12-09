import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, PngImagePlugin

from meetcute_core.artwork import (
    MAX_ARTWORK_BYTES,
    ArtworkValidationError,
    inspect_artwork,
    prepare_artwork,
)


class ArtworkTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.source = self.directory / "original.png"
        self.destination = self.directory / "prepared.png"

    def make_png(self, size=(128, 192), color=(240, 110, 160, 255)):
        with Image.new("RGBA", size, color) as image:
            image.save(self.source)
        return self.source

    def prepare(self, kind="portrait", **options):
        return prepare_artwork(self.source, self.destination, kind, **options)

    def test_inspection_returns_file_bytes_and_dimensions_without_requiring_a_sheet(self):
        self.make_png((64, 64))
        original = self.source.read_bytes()
        self.assertEqual(inspect_artwork(str(self.source)), {
            "size": len(original), "width": 64, "height": 64, "format": "PNG",
        })
        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(self.destination.exists())

    def test_correctly_sized_artwork_preserves_exact_bytes_and_metadata(self):
        info = PngImagePlugin.PngInfo()
        info.add_text("Author", "Original artist")
        with Image.new("RGBA", (128, 256), (1, 2, 3, 0)) as image:
            image.save(self.source, pnginfo=info, compress_level=0)
        original = self.source.read_bytes()
        result = self.prepare(target_height=256)
        self.assertEqual(result, self.destination)
        self.assertEqual(self.destination.read_bytes(), original)
        self.assertEqual(self.source.read_bytes(), original)

    def test_uniform_downsize_preserves_every_frame_and_source(self):


        colors = [(255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255),
                  (255, 255, 0, 255), (255, 0, 255, 255), (0, 255, 255, 255)]
        with Image.new("RGBA", (130, 195)) as image:
            for index, color in enumerate(colors):
                left, top = index % 2 * 65, index // 2 * 65
                image.paste(color, (left, top, left + 65, top + 65))
            image.save(self.source)
        original = self.source.read_bytes()
        self.prepare()
        self.assertEqual(self.source.read_bytes(), original)
        with Image.open(self.destination) as image:
            self.assertEqual(image.size, (128, 192))
            for index, color in enumerate(colors):
                left, top = index % 2 * 64, index // 2 * 64
                with image.crop((left, top, left + 64, top + 64)) as frame:
                    self.assertEqual(frame.getcolors(), [(64 * 64, color)])

    def test_simple_resize_preserves_palette_transparency_and_hard_edges(self):
        with Image.new("P", (256, 384), 0) as image:
            image.putpalette([0, 0, 0, 240, 50, 100] + [0] * 762)
            image.paste(1, (128, 0, 256, 128))
            image.save(self.source, transparency=0)
        self.prepare()
        with Image.open(self.destination) as image:
            self.assertEqual(image.mode, "P")
            self.assertEqual(image.info["transparency"], 0)
            self.assertEqual(image.convert("RGBA").getpixel((63, 0)), (0, 0, 0, 0))
            self.assertEqual(image.convert("RGBA").getpixel((64, 0)), (240, 50, 100, 255))

    def test_pixelation_averages_a_grid_and_preserves_frame_boundaries(self):
        with Image.new("RGBA", (64, 128), (0, 0, 0, 0)) as image:
            for frame in range(16):
                left, top = frame % 4 * 16, frame // 4 * 32
                for y in range(top, top + 32):
                    for x in range(left, left + 16):
                        image.putpixel((x, y), (frame * 12, 200 if (x + y) % 2 else 0, 40, 255))
            image.save(self.source)
        original = self.source.read_bytes()
        self.prepare("sprite", pixelate=8)
        self.assertEqual(self.source.read_bytes(), original)
        with Image.open(self.destination) as image:
            for frame in range(16):
                left, top = frame % 4 * 16, frame // 4 * 32
                with image.crop((left, top, left + 16, top + 32)) as tile:
                    self.assertEqual(tile.getcolors(), [(16 * 32, (frame * 12, 100, 40, 255))])

    def test_pixelation_keeps_fully_transparent_frames_transparent(self):
        self.make_png(color=(100, 0, 200, 0))
        self.prepare(pixelate=4)
        with Image.open(self.destination) as image:
            self.assertEqual(image.getchannel("A").getextrema(), (0, 0))

    def test_variable_rows_default_to_proportional_height(self):
        for kind, source, expected in (
            ("portrait", (256, 640), (128, 320)),
            ("sprite", (128, 896), (64, 448)),
        ):
            with self.subTest(kind=kind):
                self.make_png(source)
                self.prepare(kind)
                with Image.open(self.destination) as image:
                    self.assertEqual(image.size, expected)

    def test_romance_requires_additional_frames(self):
        self.make_png((64, 128))
        with self.assertRaisesRegex(ArtworkValidationError, "416"):
            self.prepare("sprite", romanceable=True)
        self.assertFalse(self.destination.exists())
        self.make_png((128, 832))
        self.prepare("sprite", romanceable=True, target_height=416)
        with Image.open(self.destination) as image:
            self.assertEqual(image.size, (64, 416))

    def test_target_cannot_stretch_or_discard_existing_rows(self):
        self.make_png((256, 512))
        with self.assertRaisesRegex(ArtworkValidationError, "scales proportionally to 128×256"):
            self.prepare(target_height=192)
        self.assertFalse(self.destination.exists())

    def test_invalid_layouts_and_upscaling_are_rejected(self):
        cases = [
            ("portrait", (64, 96), "Upscaling"),
            ("portrait", (128, 128), "at least 192"),
            ("portrait", (256, 383), "aspect ratio"),
            ("portrait", (129, 258), "whole-pixel frame boundaries"),
            ("sprite", (64, 144), "rows of 32"),
            ("sprite", (65, 130), "whole-pixel frame boundaries"),
        ]
        for kind, size, message in cases:
            with self.subTest(kind=kind, size=size):
                self.make_png(size)
                with self.assertRaisesRegex(ArtworkValidationError, message):
                    self.prepare(kind)
                self.assertFalse(self.destination.exists())

    def test_invalid_options_are_actionable(self):
        self.make_png()
        for pixelate in (0, -1, 3, 16, True, 2.0, "2", None):
            with self.subTest(pixelate=pixelate):
                with self.assertRaisesRegex(ArtworkValidationError, "pixelation factor"):
                    self.prepare(pixelate=pixelate)
        for target_height in (0, 128, 193, True, 192.0, "192"):
            with self.subTest(target_height=target_height):
                with self.assertRaisesRegex(ArtworkValidationError, "target"):
                    self.prepare(target_height=target_height)
        with self.assertRaisesRegex(ArtworkValidationError, "portrait or sprite"):
            self.prepare("avatar")
        with self.assertRaisesRegex(ArtworkValidationError, "true or false"):
            self.prepare(romanceable="false")

    def test_original_path_symlink_and_hardlink_cannot_be_destinations(self):
        self.make_png()
        original = self.source.read_bytes()
        alias = self.directory / "alias.png"
        alias.symlink_to(self.source)
        hardlink = self.directory / "hardlink.png"
        os.link(self.source, hardlink)
        for destination in (self.source, alias, hardlink):
            with self.subTest(destination=destination):
                with self.assertRaisesRegex(ArtworkValidationError, "separate file"):
                    prepare_artwork(self.source, destination, "portrait", pixelate=2)
                self.assertEqual(self.source.read_bytes(), original)

    def test_non_png_and_corrupt_files_are_rejected(self):
        with Image.new("RGB", (128, 192)) as image:
            image.save(self.source, format="JPEG")
        with self.assertRaisesRegex(ArtworkValidationError, "Only PNG"):
            inspect_artwork(self.source)
        for payload in (b"not an image", b"\x89PNG\r\n\x1a\n"):
            self.source.write_bytes(payload)
            with self.assertRaisesRegex(ArtworkValidationError, "cannot be read"):
                inspect_artwork(self.source)
        self.make_png()
        self.source.write_bytes(self.source.read_bytes()[:-20])
        with self.assertRaises(ArtworkValidationError):
            self.prepare()
        self.assertFalse(self.destination.exists())

    def test_container_verification_is_followed_by_actual_pixel_decoding(self):
        self.make_png()
        with patch("PIL.PngImagePlugin.PngImageFile.load", side_effect=OSError("bad pixel data")):
            with self.assertRaisesRegex(ArtworkValidationError, "bad pixel data"):
                inspect_artwork(self.source)

    def test_animated_png_is_rejected(self):
        with Image.new("RGBA", (128, 192), "red") as first, Image.new("RGBA", (128, 192), "blue") as second:
            first.save(self.source, save_all=True, append_images=[second], duration=100, loop=0)
        with self.assertRaisesRegex(ArtworkValidationError, "static PNG"):
            inspect_artwork(self.source)

    def test_byte_and_pixel_limits_are_enforced_before_processing(self):
        with self.source.open("wb") as file:
            file.seek(MAX_ARTWORK_BYTES)
            file.write(b"x")
        with self.assertRaisesRegex(ArtworkValidationError, "5 MB"):
            inspect_artwork(self.source)
        with Image.new("1", (2049, 2048)) as image:
            image.save(self.source)
        with self.assertRaisesRegex(ArtworkValidationError, "4,194,304-pixel"):
            inspect_artwork(self.source)

    def test_pillow_decompression_warning_is_rejected(self):
        self.make_png()
        with patch.object(Image, "MAX_IMAGE_PIXELS", 20_000):
            with self.assertRaisesRegex(ArtworkValidationError, "safe image size"):
                inspect_artwork(self.source)

    def test_missing_nonfile_and_invalid_paths_have_actionable_errors(self):
        for path in (self.source, self.directory, None, "image\x00.png"):
            with self.subTest(path=path):
                with self.assertRaises(ArtworkValidationError):
                    inspect_artwork(path)
        self.make_png()
        with self.assertRaisesRegex(ArtworkValidationError, "destination file path"):
            prepare_artwork(self.source, "image\x00.png", "portrait")

    def test_failed_validation_preserves_existing_prepared_copy(self):
        self.make_png((128, 128))
        self.destination.write_bytes(b"previous prepared artwork")
        with self.assertRaises(ArtworkValidationError):
            self.prepare()
        self.assertEqual(self.destination.read_bytes(), b"previous prepared artwork")

    def test_failed_replacement_preserves_previous_copy_and_cleans_temporary_file(self):
        self.make_png()
        self.destination.write_bytes(b"previous prepared artwork")
        with patch("meetcute_core.artwork.os.replace", side_effect=PermissionError("read-only destination")):
            with self.assertRaisesRegex(ArtworkValidationError, "writable destination"):
                self.prepare()
        self.assertEqual(self.destination.read_bytes(), b"previous prepared artwork")
        self.assertEqual(list(self.directory.glob(".meetcute-*")), [])

    def test_output_parent_directories_are_created(self):
        self.make_png()
        destination = self.directory / "prepared" / "portraits.png"
        self.assertEqual(prepare_artwork(self.source, destination, "portrait"), destination)
        self.assertEqual(destination.read_bytes(), self.source.read_bytes())

    def test_pixel_painter_onion_dedup_input_reset_mirror_opacity_colors_icons_swatch_preview_and_fold(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QEvent, QPointF, QSize, Qt
        from PySide6.QtGui import QColor
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from meetcute.pixel_painter import PixelPainterDialog
        from meetcute.pixel_panels import pixel_icon
        from meetcute.theme import apply_theme
        from meetcute_core.pixel_document import PixelError
        from meetcute_core.pixel_layers import blank_painting

        app = QApplication.instance() or QApplication([])
        apply_theme(app, content_root=None)

        # 1. pixel_icon builds both 1x and 2x DPR pixmaps.
        icon = pixel_icon("pencil")
        pm1 = icon.pixmap(QSize(24, 24), 1.0)
        pm2 = icon.pixmap(QSize(24, 24), 2.0)
        self.assertEqual((pm1.width(), pm1.height()), (24, 24))
        self.assertEqual((pm2.width(), pm2.height()), (48, 48))

        # 2. 2-column portrait sheet deduplicates onion_frames() to (other, None).
        portrait_doc = blank_painting("portrait", 128, 192)
        portrait_dlg = PixelPainterDialog(portrait_doc, kind="portrait", title="Paint portrait")
        self.addCleanup(portrait_dlg.deleteLater)
        portrait_dlg.canvas.set_active_frame(0)
        self.assertEqual(portrait_dlg.canvas.onion_frames(), (1, None))
        portrait_dlg.canvas.set_active_frame(1)
        self.assertEqual(portrait_dlg.canvas.onion_frames(), (0, None))
        portrait_dlg.done(0)

        # 3. Sprite painter checks: input reset, mirror axis guide, add_reference failure,
        #    non-drag opacity sheet color refresh, change_rows frame label, ColorPanel sync/replace,
        #    SwatchButton StrongFocus + Space/Enter, PreviewPanel hideEvent pause, and 780px fold!
        doc = blank_painting("sprite", 64, 128)
        dialog = PixelPainterDialog(doc, kind="sprite", title="Paint sprite")
        self.addCleanup(dialog.deleteLater)
        dialog.resize(1280, 780)
        dialog.show()
        app.processEvents()
        app.processEvents()

        # Right sidebar fits Layers (Layer 1 + Opacity + controls) cleanly above the fold at 780px!
        self.assertEqual(dialog.side_scroll.verticalScrollBar().maximum(), 0)
        vp = dialog.side_scroll.viewport()
        self.assertLessEqual(
            dialog.layer_panel.mapTo(vp, dialog.layer_panel.rect().bottomLeft()).y(),
            vp.height(),
        )
        # color_count sits on its own wrapping row above All layers and Replace.
        self.assertTrue(dialog.color_panel.color_count.wordWrap())
        self.assertLess(
            dialog.color_panel.color_count.y(),
            dialog.color_panel.all_layers.y(),
        )

        # Mirror guide paints without error when enabled.
        dialog.actions["mirror"].setChecked(True)
        dialog.canvas.grab()
        dialog.actions["mirror"].setChecked(False)

        # PixelCanvas resets _pan_from, _pan_button, _stroke_button on focusOut/hide/UngrabMouse/WindowDeactivate.
        for evt_type in (QEvent.Type.FocusOut, QEvent.Type.Hide, QEvent.Type.UngrabMouse, QEvent.Type.WindowDeactivate):
            dialog.canvas._pan_from = QPointF(10, 10)
            dialog.canvas._pan_button = Qt.MouseButton.MiddleButton
            dialog.canvas._stroke_button = Qt.MouseButton.LeftButton
            QApplication.sendEvent(dialog.canvas, QEvent(evt_type))
            self.assertIsNone(dialog.canvas._pan_from)
            self.assertIsNone(dialog.canvas._pan_button)
            self.assertIsNone(dialog.canvas._stroke_button)

        # add_reference checks return value and preserves error notice when document.add_reference raises PixelError.
        with patch.object(doc, "add_reference", side_effect=PixelError("Layer limit reached")):
            dialog.add_reference("Ref", lambda: (Image.new("RGBA", (64, 128), (10, 20, 30, 255)), "Ref"))
        self.assertIn("Layer limit reached", dialog.notice.text())
        self.assertNotIn("Added Ref", dialog.notice.text())

        # ColorPanel syncs sheet_swatches.current in refresh_colors(), updates primary on replace_color(),
        # and refreshes sheet colors when opacity changes without dragging (not isSliderDown()).
        from PySide6.QtCore import QPoint
        red = (220, 40, 40, 255)
        blue = (40, 60, 220, 255)
        dialog.color_panel.set_color("primary", red)
        self.assertEqual(dialog.color_panel.sheet_swatches.current, red)
        zoom = dialog.canvas.zoom
        QTest.mouseClick(dialog.canvas, Qt.MouseButton.LeftButton, pos=QPoint(zoom // 2, zoom // 2))
        with patch("meetcute.pixel_panels.QColorDialog.getColor", return_value=QColor(*blue)):
            dialog.color_panel.replace_color()
        self.assertEqual(dialog.tools.primary, blue)
        self.assertEqual(dialog.color_panel.sheet_swatches.current, blue)
        with patch.object(dialog.color_panel, "refresh_sheet", wraps=dialog.color_panel.refresh_sheet) as refreshed:
            self.assertFalse(dialog.layer_panel.opacity.isSliderDown())
            dialog.layer_panel.opacity.setValue(50)
            QTest.qWait(200)
            self.assertEqual(refreshed.call_count, 1)

        # change_rows calls frame_changed(self.canvas.active_frame).
        with patch.object(dialog, "frame_changed", wraps=dialog.frame_changed) as fc:
            dialog.change_rows(1)
            fc.assert_called_with(dialog.canvas.active_frame)

        # SwatchButton supports StrongFocus + Space and Enter activation.
        primary_btn = dialog.color_panel.primary
        self.assertEqual(primary_btn.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        clicks = []
        primary_btn.clicked.connect(lambda: clicks.append(True))
        primary_btn.setFocus()
        app.processEvents()
        with patch.object(dialog.color_panel, "choose"):
            QTest.keyClick(primary_btn, Qt.Key.Key_Space)
            QTest.keyClick(primary_btn, Qt.Key.Key_Return)
        self.assertEqual(len(clicks), 2)

        # PreviewPanel.timer pauses in hideEvent.
        self.assertTrue(dialog.preview.timer.isActive())
        dialog.preview.hide()
        self.assertFalse(dialog.preview.timer.isActive())

        doc.mark_saved()
        dialog.done(0)


if __name__ == "__main__":
    unittest.main()
