"""Hearts, titles and portrait frames drawn with game or original pieces."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QEvent, QPointF, QSize, Qt
from PySide6.QtGui import QColor, QEnterEvent, QImage
from PySide6.QtWidgets import QApplication, QSizePolicy

from meetcute import craft_icons, skin
from meetcute.pixel_widgets import HeartMeter, PixelTitle, PortraitFrame, StepMedallion
from meetcute.theme import apply_theme
from meetcute.widgets import ArtworkPreview
from meetcute_core.game_ui import UiPiece
from tests.qt_support import QtTestCase


def _diff_pixels(first: QImage, second: QImage) -> int:
    left = first.convertToFormat(QImage.Format.Format_ARGB32)
    right = second.convertToFormat(QImage.Format.Format_ARGB32)
    assert left.size() == right.size()
    return sum(
        1 for y in range(left.height()) for x in range(left.width())
        if left.pixelColor(x, y) != right.pixelColor(x, y)
    )


class PixelWidgetTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        skin.refresh_pieces(None)

    def test_heart_meter_reports_progress_for_screen_readers(self):
        meter = HeartMeter(8, 3)
        self.addCleanup(meter.deleteLater)
        self.assertEqual(meter.accessibleName(), "3 of 8 hearts")
        meter.set_value(9)
        self.assertEqual(meter.filled(), 8)
        self.assertEqual(meter.sizeHint().width(), 8 * 16)
        meter.grab()

    def test_title_draws_game_font_when_available_and_falls_back(self):
        title = PixelTitle("Hello")
        self.addCleanup(title.deleteLater)
        self.assertFalse(title.uses_game_font())
        fallback_width = title.sizeHint().width()
        atlas = Image.new("RGBA", (128, 592), (0, 0, 0, 0))
        for index in range(95):
            x, y = index * 8 % 128, index * 8 // 128 * 16
            for dx in range(1, 6):
                atlas.putpixel((x + dx, y + 8), (86, 22, 12, 255))
        path = self.folder / "font.png"
        atlas.save(path)
        with patch.dict(skin._STATE["pieces"], {"font": UiPiece(path, 0)}):
            title.setText("Hello there")
            self.assertTrue(title.uses_game_font())
            self.assertEqual(title.text(), "Hello there")
            self.assertEqual(title.accessibleName(), "Hello there")
            self.assertEqual(title.sizeHint().width(), (10 * 6 + 4) * 2)
            title.grab()
            title.setText("Café ♥")
            self.assertFalse(title.uses_game_font())
        self.assertGreater(fallback_width, 0)

    def test_portrait_frame_uses_first_frame_or_placeholder(self):
        frame = PortraitFrame(128)
        self.addCleanup(frame.deleteLater)
        self.assertFalse(frame.has_portrait())
        sheet = Image.new("RGBA", (128, 192), (10, 200, 10, 255))
        sheet.putpixel((70, 0), (255, 0, 0, 255))
        path = self.folder / "portrait.png"
        sheet.save(path)
        frame.set_portrait(path)
        self.assertTrue(frame.has_portrait())
        self.assertEqual(frame.portrait_pixmap().width(), 128)
        self.assertNotEqual(frame.portrait_pixmap().toImage().pixelColor(127, 0).red(), 255)
        frame.set_portrait(self.folder / "missing.png")
        self.assertFalse(frame.has_portrait())

    def test_craft_icons_sidebar_toggle_and_sparkle_render_distinct_states(self):
        open_icon = craft_icons.sidebar_toggle_icon(False, 18)
        closed_icon = craft_icons.sidebar_toggle_icon(True, 18)
        self.assertIs(open_icon, craft_icons.sidebar_toggle_icon(False, 18))
        open_img = open_icon.pixmap(18, 18).toImage()
        closed_img = closed_icon.pixmap(18, 18).toImage()
        disabled_img = open_icon.pixmap(18, 18, mode=open_icon.Mode.Disabled).toImage()
        self.assertGreater(_diff_pixels(open_img, closed_img), 0)
        self.assertGreater(_diff_pixels(open_img, disabled_img), 0)

        sparkle = craft_icons.sparkle_icon(16)
        pm_2x = sparkle.pixmap(QSize(16, 16), 2.0)
        self.assertFalse(pm_2x.isNull())
        self.assertEqual(pm_2x.devicePixelRatio(), 2.0)
        self.assertGreater(
            _diff_pixels(
                sparkle.pixmap(16, 16).toImage(),
                sparkle.pixmap(16, 16, mode=sparkle.Mode.Disabled).toImage(),
            ),
            0,
        )
        with patch.dict(skin.COLORS, {"gold": "#c9851e"}):
            self.assertIsNot(sparkle, craft_icons.sparkle_icon(16))

    def test_completion_seals_differ_across_done_next_and_todo(self):
        seals = {
            state: craft_icons.completion_seal_pixmap(state, 16, 2.0)
            for state in ("done", "next", "todo")
        }
        for state, pm in seals.items():
            self.assertFalse(pm.isNull(), state)
            self.assertEqual(pm.devicePixelRatio(), 2.0, state)
        states = list(seals)
        for index, left in enumerate(states):
            for right in states[index + 1:]:
                self.assertGreater(
                    _diff_pixels(seals[left].toImage(), seals[right].toImage()),
                    0,
                    f"{left} vs {right}",
                )

    def test_completion_seals_preserve_retina_logical_size_and_todo_contrast(self):
        def ink_bbox(image: QImage) -> tuple[int, int, int, int]:
            coords = [
                (x, y)
                for y in range(image.height())
                for x in range(image.width())
                if image.pixelColor(x, y).alpha() > 0
            ]
            xs = [x for x, _ in coords]
            ys = [y for _, y in coords]
            return (min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)

        def contrast_ratio(fg: QColor, bg_hex: str) -> float:
            bg = QColor(bg_hex)

            def luminance(color: QColor) -> float:
                channels = []
                for channel in (color.red(), color.green(), color.blue()):
                    value = channel / 255.0
                    channels.append(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
                return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]

            l1, l2 = luminance(fg), luminance(bg)
            return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)

        for state in ("done", "next", "todo"):
            pm_1x = craft_icons.completion_seal_pixmap(state, 16, 1.0)
            pm_2x = craft_icons.completion_seal_pixmap(state, 16, 2.0)
            self.assertEqual(pm_1x.size(), QSize(16, 16), state)
            self.assertEqual(pm_2x.size(), QSize(32, 32), state)
            self.assertEqual(pm_1x.deviceIndependentSize().toSize(), QSize(16, 16), state)
            self.assertEqual(pm_2x.deviceIndependentSize().toSize(), QSize(16, 16), state)

            img_1x = pm_1x.toImage().convertToFormat(QImage.Format.Format_ARGB32)
            img_2x = pm_2x.toImage().convertToFormat(QImage.Format.Format_ARGB32)
            _, _, w1, h1 = ink_bbox(img_1x)
            _, _, w2, h2 = ink_bbox(img_2x)
            self.assertEqual((w2, h2), (w1 * 2, h1 * 2), f"{state} shrank at 2x Retina")
            for y in range(16):
                for x in range(16):
                    expected = img_1x.pixelColor(x, y)
                    for dy in (0, 1):
                        for dx in (0, 1):
                            self.assertEqual(
                                img_2x.pixelColor(2 * x + dx, 2 * y + dy),
                                expected,
                                f"{state} pixel ({x},{y}) distorted at 2x",
                            )

        todo_img = craft_icons.completion_seal_pixmap("todo", 16, 1.0).toImage().convertToFormat(
            QImage.Format.Format_ARGB32
        )
        opaque_colors = {
            todo_img.pixelColor(x, y).name()
            for y in range(todo_img.height())
            for x in range(todo_img.width())
            if todo_img.pixelColor(x, y).alpha() > 0
        }
        self.assertEqual(
            opaque_colors,
            {skin.COLORS["nav_icon_detail"], skin.COLORS["highlight"]},
        )
        outline = QColor(skin.COLORS["nav_icon_detail"])
        self.assertGreaterEqual(contrast_ratio(outline, skin.COLORS["sidebar"]), 4.5)
        self.assertGreaterEqual(contrast_ratio(outline, skin.COLORS["paper"]), 4.5)

    def test_step_medallion_pixmaps_differ_across_sections_and_states(self):
        sections = ("identity", "dialogue", "schedule", "gifts", "story", "artwork", "home", "export")
        done_images = {}
        for section in sections:
            pm = craft_icons.step_medallion_pixmap(section, "done", 30, 1.0)
            self.assertFalse(pm.isNull(), section)
            self.assertEqual(pm.size(), QSize(30, 30), section)
            done_images[section] = pm.toImage()
        for index, left in enumerate(sections):
            for right in sections[index + 1:]:
                self.assertGreater(
                    _diff_pixels(done_images[left], done_images[right]),
                    0,
                    f"{left} vs {right}",
                )

        state_images = {
            state: craft_icons.step_medallion_pixmap("identity", state, 30, 2.0)
            for state in ("done", "next", "todo")
        }
        for state, pm in state_images.items():
            self.assertEqual(pm.devicePixelRatio(), 2.0, state)
            self.assertEqual(pm.size(), QSize(60, 60), state)
        for left, right in (("done", "next"), ("done", "todo"), ("next", "todo")):
            self.assertGreater(
                _diff_pixels(state_images[left].toImage(), state_images[right].toImage()),
                0,
                f"identity {left} vs {right}",
            )

    def test_taste_icons_and_season_emblems_differ_across_categories(self):
        tastes = ("love", "like", "dislike", "hate")
        taste_images = {}
        for taste in tastes:
            pm = craft_icons.taste_pixmap(taste, 14, 1.0)
            icon = craft_icons.taste_icon(taste, 14)
            self.assertFalse(pm.isNull(), taste)
            self.assertFalse(icon.pixmap(14, 14).isNull(), taste)
            taste_images[taste] = pm.toImage()
        for index, left in enumerate(tastes):
            for right in tastes[index + 1:]:
                self.assertGreater(_diff_pixels(taste_images[left], taste_images[right]), 0, f"{left} vs {right}")

        seasons = ("spring", "summer", "fall", "winter")
        season_images = {
            season: craft_icons.season_emblem_pixmap(season, 14, 1.0).toImage()
            for season in seasons
        }
        for index, left in enumerate(seasons):
            for right in seasons[index + 1:]:
                self.assertGreater(_diff_pixels(season_images[left], season_images[right]), 0, f"{left} vs {right}")

    def test_villager_placeholder_renders_crisp_non_empty_pixels_across_sizes(self):
        accent_red = QColor(skin.COLORS["accent"]).rgb()
        for size in (32, 64, 112, 160):
            for dpr in (1.0, 2.0):
                pm = craft_icons.villager_placeholder_pixmap(size, dpr)
                self.assertFalse(pm.isNull(), f"{size}@{dpr}")
                self.assertEqual(pm.devicePixelRatio(), dpr, f"{size}@{dpr}")
                self.assertEqual(pm.width(), int(round(size * dpr)), f"{size}@{dpr}")
                img = pm.toImage()
                unique = {
                    img.pixel(x, y)
                    for y in range(0, img.height(), max(1, int(dpr)))
                    for x in range(0, img.width(), max(1, int(dpr)))
                }
                self.assertGreaterEqual(len(unique), 5, f"{size}@{dpr}")
                self.assertNotIn(accent_red, unique, "placeholder should be villager bust, not red heart")

    def test_step_medallion_widget_tracks_state_value_size_and_repaints(self):
        medallion = StepMedallion("gifts", 30)
        self.addCleanup(medallion.deleteLater)
        self.assertEqual(medallion.sizeHint(), QSize(30, 30))
        self.assertEqual(medallion.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Fixed)
        self.assertEqual(medallion.sizePolicy().verticalPolicy(), QSizePolicy.Policy.Fixed)
        self.assertEqual(medallion.state(), "todo")
        self.assertEqual(medallion.filled(), 0)
        self.assertEqual(medallion.total(), 1)
        todo_img = medallion.grab().toImage()

        medallion.set_state("next")
        self.assertEqual(medallion.state(), "next")
        self.assertEqual(medallion.filled(), 0)
        next_img = medallion.grab().toImage()

        medallion.set_value(1)
        self.assertEqual(medallion.state(), "done")
        self.assertEqual(medallion.filled(), 1)
        done_img = medallion.grab().toImage()

        medallion.set_value(0)
        self.assertEqual(medallion.state(), "todo")
        self.assertEqual(medallion.filled(), 0)

        self.assertGreater(_diff_pixels(todo_img, next_img), 0)
        self.assertGreater(_diff_pixels(next_img, done_img), 0)
        self.assertGreater(_diff_pixels(todo_img, done_img), 0)

    def test_portrait_frame_shows_villager_placeholder_and_tracks_hover_when_clickable(self):
        apply_theme(self.app, content_root=None)
        frame = PortraitFrame(64, clickable=True)
        self.addCleanup(frame.deleteLater)
        frame.move(240, 240)
        frame.show()
        self.app.processEvents()

        self.assertFalse(frame.has_portrait())
        self.assertEqual(frame.image.pixmap().deviceIndependentSize().toSize(), QSize(64, 64))
        self.assertFalse(frame.property("hovered"))
        rest_img = frame.grab().toImage()

        self.app.sendEvent(frame, QEnterEvent(QPointF(10, 10), QPointF(250, 250), QPointF(250, 250)))
        self.app.processEvents()
        self.assertTrue(frame.property("hovered"))
        hover_img = frame.grab().toImage()
        self.assertGreater(_diff_pixels(rest_img, hover_img), 0)

        self.app.sendEvent(frame, QEvent(QEvent.Type.Leave))
        self.app.processEvents()
        self.assertFalse(frame.property("hovered"))

        static_frame = PortraitFrame(64, clickable=False)
        self.addCleanup(static_frame.deleteLater)
        static_frame.move(240, 240)
        static_frame.show()
        self.app.processEvents()
        self.app.sendEvent(static_frame, QEnterEvent(QPointF(10, 10), QPointF(250, 250), QPointF(250, 250)))
        self.app.processEvents()
        self.assertFalse(static_frame.property("hovered"))

    def test_artwork_preview_renders_distinct_portrait_and_sprite_placeholders_with_hover(self):
        portrait = ArtworkPreview("Add a portrait in Portraits & sprites", portrait=True, clickable=True)
        sprite = ArtworkPreview("Add a sprite sheet", portrait=False, clickable=True)
        self.addCleanup(portrait.deleteLater)
        self.addCleanup(sprite.deleteLater)
        portrait.resize(180, 180)
        sprite.resize(180, 180)
        portrait.move(240, 240)
        sprite.move(240, 240)
        portrait.show()
        sprite.show()
        self.app.processEvents()

        self.assertIn("Portraits & sprites", portrait.empty_text)
        rest_portrait = portrait.grab().toImage()
        rest_sprite = sprite.grab().toImage()
        self.assertGreater(_diff_pixels(rest_portrait, rest_sprite), 0)

        self.app.sendEvent(portrait, QEnterEvent(QPointF(10, 10), QPointF(250, 250), QPointF(250, 250)))
        self.app.processEvents()
        self.assertTrue(portrait.is_hovered())
        hover_portrait = portrait.grab().toImage()
        self.assertGreater(_diff_pixels(rest_portrait, hover_portrait), 0)

        self.app.sendEvent(portrait, QEvent(QEvent.Type.Leave))
        self.app.processEvents()
        self.assertFalse(portrait.is_hovered())

    def test_portrait_frame_dpr_scaling_short_sheet_clamping_and_cache(self):
        frame = PortraitFrame(64)
        self.addCleanup(frame.deleteLater)
        short_sheet = Image.new("RGBA", (128, 32), (30, 140, 210, 255))
        path = self.folder / "short_portrait.png"
        short_sheet.save(path)

        with patch.object(frame, "devicePixelRatioF", return_value=2.0):
            frame.set_portrait(path)
            pm = frame.portrait_pixmap()
            self.assertFalse(pm.isNull())
            self.assertEqual(pm.devicePixelRatio(), 2.0)
            self.assertEqual(pm.width(), 128)
            self.assertEqual(pm.height(), 64)
            # Second call hits cache and returns same QPixmap object
            frame.set_portrait(path)
            self.assertIs(frame.portrait_pixmap(), pm)

        # Switching DPR on StyleChange regenerates at 1x
        with patch.object(frame, "devicePixelRatioF", return_value=1.0):
            self.app.sendEvent(frame, QEvent(QEvent.Type.StyleChange))
            pm_1x = frame.portrait_pixmap()
            self.assertEqual(pm_1x.devicePixelRatio(), 1.0)
            self.assertEqual(pm_1x.width(), 64)

    def test_pixel_title_shadow_sizehint_stylechange_and_malformed_atlas_safety(self):
        title = PixelTitle("Clara", scale=2)
        self.addCleanup(title.deleteLater)
        with patch("meetcute.skin.easy_read_enabled", return_value=False):
            default_hint = title.sizeHint()
        with patch("meetcute.skin.easy_read_enabled", return_value=True):
            easy_hint = title.sizeHint()
        self.assertGreater(default_hint.height(), 0)
        self.assertGreater(easy_hint.height(), 0)
        self.app.sendEvent(title, QEvent(QEvent.Type.StyleChange))

        # Tiny malformed font atlas must never crash or fail bounds checks
        tiny_atlas = Image.new("RGBA", (16, 16), (40, 20, 10, 255))
        tiny_path = self.folder / "tiny_font.png"
        tiny_atlas.save(tiny_path)
        with patch.dict(skin._STATE["pieces"], {"font": UiPiece(tiny_path, 0)}):
            title.setText("XYZ")
            self.assertTrue(title.uses_game_font())
            self.assertFalse(title.grab().isNull())

    def test_artwork_preview_portrait_uses_parchment_mat_and_paints_gold_focus_ring(self):
        apply_theme(self.app, content_root=None)
        portrait_path = self.folder / "sheet.png"
        Image.new("RGBA", (128, 192), (70, 120, 190, 255)).save(portrait_path)

        preview = ArtworkPreview("Add portrait", portrait=True, clickable=True)
        self.addCleanup(preview.deleteLater)
        preview.resize(180, 180)
        preview.move(240, 240)
        preview.set_image(portrait_path, portrait=True)
        preview.show()
        self.app.processEvents()

        img = preview.grab().toImage()
        # Corner inside outer studio mat uses warm highlight, NOT checkerboard colors
        self.assertEqual(img.pixelColor(4, 4).name(), skin.COLORS["highlight"])
        # Centered 2x portrait (128x128 inside 180x180 -> x in [26..153]) has parchment mat around it
        self.assertEqual(img.pixelColor(24, 90).name(), skin.COLORS["dialogue_paper"])

        # Focusing paints a 2px gold focus ring at the border
        preview.clearFocus()
        self.app.processEvents()
        unfocused_img = preview.grab().toImage()
        preview.activateWindow()
        preview.setFocus(Qt.FocusReason.TabFocusReason)
        self.app.processEvents()
        focused_img = preview.grab().toImage()
        if preview.hasFocus():
            self.assertGreater(_diff_pixels(unfocused_img, focused_img), 0)
            self.assertEqual(focused_img.pixelColor(1, 1).name(), skin.COLORS["gold"])

        # Non-portrait sprite keeps checkerboard background
        sprite_path = self.folder / "sprite.png"
        Image.new("RGBA", (16, 32), (0, 0, 0, 0)).save(sprite_path)
        sprite = ArtworkPreview("Add sprite", portrait=False)
        self.addCleanup(sprite.deleteLater)
        sprite.resize(180, 180)
        sprite.move(240, 240)
        sprite.set_image(sprite_path, portrait=False)
        sprite.show()
        self.app.processEvents()
        sprite_img = sprite.grab().toImage()
        self.assertIn(sprite_img.pixelColor(4, 4).name(), (skin.COLORS["checker_a"], skin.COLORS["checker_b"]))
        self.assertNotEqual(sprite_img.pixelColor(4, 4), sprite_img.pixelColor(16, 4))


if __name__ == "__main__":
    unittest.main()
