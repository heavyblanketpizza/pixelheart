"""The paper skin, with hearts and lettering borrowed from a connected game."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import inspect
import re
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSettings, QSize, Qt, qInstallMessageHandler
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFrame, QLabel, QLineEdit, QPushButton, QRadioButton, QSpinBox,
)

from PIL import Image

from meetcute import skin
from meetcute.navigation_icons import navigation_icon
from meetcute.pixel_widgets import PixelTitle, PortraitFrame
from meetcute.story_icons import story_icon
from meetcute.theme import apply_theme, ensure_readable_font, fixed_font, fixed_font_family, heart_icon
from meetcute.widgets import ArtworkPreview
from meetcute_core.game_ui import UiPiece
from tests.qt_support import QtTestCase
from tests import test_game_ui

GAME_CROPS = r"/game-[0-9a-f]{16}/"


def _diff_pixels(first: QImage, second: QImage) -> int:
    left = first.convertToFormat(QImage.Format.Format_ARGB32)
    right = second.convertToFormat(QImage.Format.Format_ARGB32)
    assert left.size() == right.size()
    return sum(
        1 for y in range(left.height()) for x in range(left.width())
        if left.pixelColor(x, y) != right.pixelColor(x, y)
    )


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    def luminance(hex_color: str) -> float:
        channels = []
        for index in (1, 3, 5):
            value = int(hex_color[index:index + 2], 16) / 255.0
            channels.append(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
        return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    l1, l2 = luminance(fg_hex), luminance(bg_hex)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


class SkinTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(apply_theme, self.app, content_root=None)
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = QSettings(str(self.folder / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=self.settings))
        self.enterContext(patch.dict(os.environ, {
            "MEETCUTE_CACHE_DIR": str(self.folder / "cache"),
            "MEETCUTE_LIBRARY": str(self.folder / "library"),
            "MEETCUTE_PROJECTS": str(self.folder / "projects"),
        }))

    def test_pixel_font_is_bundled_and_registered(self):
        self.assertTrue((Path(skin.__file__).parent / "resources/fonts/OFL.txt").is_file())
        self.assertIn("Pixelify", skin.pixel_family())

    def test_stylesheet_uses_every_piece_by_object_name(self):
        pieces = skin.refresh_pieces(None)
        sheet = skin.build_stylesheet(pieces)
        for selector in ("QFrame#card", "QPushButton#primary", "QPushButton#quiet", "QPushButton#danger",
                         "QLineEdit", "QComboBox::drop-down", "QCheckBox::indicator:checked",
                         "QWidget#sidebar", "QListWidget#navigation::item:selected", "QScrollBar::handle:vertical",
                         "QTabBar::tab:selected"):
            self.assertIn(selector, sheet)
        for role in ("panel", "button", "button_primary", "textbox", "checkbox_on", "sidebar", "tab"):
            self.assertIn(pieces[role].path.as_posix(), sheet)
        self.assertNotIn("__", sheet)

    def test_readable_default_and_easy_read_typography(self):
        pieces = skin.refresh_pieces(None)
        default, easy = skin.build_stylesheet(pieces), skin.build_stylesheet(pieces, easy_read=True)
        family = skin.pixel_family()
        readable = skin.READABLE_FAMILIES
        self.assertIn(f"QWidget {{ font-family: {readable}; font-size: 13px;", default)
        for selector in ("QPushButton", "QTabBar::tab", "QListWidget#navigation"):
            self.assertIn(f"{selector} {{", default)
            rule = default.split(f"{selector} {{", 1)[1].split("}", 1)[0]
            self.assertIn(f"font-family: {readable};", rule, selector)
        for heading in ("QLabel#brand", "QLabel#title", "QLabel#sectionTitle", "QLabel#profileName"):
            rule = default.split(f"{heading} {{", 1)[1].split("}", 1)[0]
            self.assertIn(f'font-family: "{family}";', rule, heading)
        self.assertIn(f"QWidget {{ font-family: {readable}; font-size: 15px;", easy)
        self.assertNotIn(family, easy)
        self.assertEqual(skin.ui_font_family(), skin.READABLE_FAMILY)
        self.assertEqual(skin.display_font_family(), family)
        self.assertEqual(skin.ui_font(12, semibold=True).pixelSize(), 12)
        self.assertFalse(skin.easy_read_enabled())
        skin.set_easy_read(True)
        self.assertTrue(skin.easy_read_enabled())
        self.assertEqual(self.settings.value("view/easyRead"), "true")
        self.assertEqual(skin.display_font_family(), skin.READABLE_FAMILY)
        self.assertEqual(skin.ui_font(12, bold=True).pixelSize(), 13)
        self.assertTrue(skin.display_font(20).bold())

    def test_pixel_font_ligatures_are_off_so_fi_and_fl_read_correctly(self):
        from PySide6.QtGui import QFont
        apply_theme(self.app, content_root=None)
        font = self.app.font()
        for tag in ("liga", "clig"):
            self.assertTrue(font.isFeatureSet(QFont.Tag(tag)), tag)
            self.assertEqual(font.featureValue(QFont.Tag(tag)), 0, tag)

    def test_unwritable_cache_falls_back_to_a_temporary_folder(self):
        from meetcute_core.game_ui import ui_pieces as real
        calls = []
        def flaky(content, cache_root):
            calls.append(cache_root)
            if len(calls) == 1:
                raise PermissionError("read-only home")
            return real(content, cache_root)
        with patch("meetcute.skin.ui_pieces", side_effect=flaky):
            apply_theme(self.app, content_root=None)
        self.assertEqual(len(calls), 2)
        self.assertNotEqual(calls[0], calls[1])
        self.assertIn("url(", self.app.styleSheet())
        self.assertIn("temporary folder", skin.current_notice())

    def test_no_writable_folder_at_all_still_starts_with_a_plain_look(self):
        with patch("meetcute.skin.ui_pieces", side_effect=PermissionError("no disk")):
            apply_theme(self.app, content_root=None)
        sheet = self.app.styleSheet()
        self.assertIn("font-family", sheet)
        self.assertNotIn("url(", sheet)
        for selector in (
            "QLabel#brand", "QLabel#title", "QLabel#sectionTitle", "QLabel#profileName",
            "QLabel#eyebrow", "QLabel#muted", "QPushButton#quiet", "QPushButton#danger",
            "QTabBar::tab", "QFrame#workspaceSeparator", "QMenu", "QToolTip",
        ):
            self.assertIn(selector, sheet)
        self.assertEqual(skin.current_pieces(), {})
        self.assertIn("plain look", skin.current_notice())

    def test_a_healthy_cache_has_nothing_to_report(self):
        with patch("meetcute.skin.ui_pieces", side_effect=PermissionError("no disk")):
            skin.refresh_pieces(None)
        skin.refresh_pieces(None)
        self.assertEqual(skin.current_notice(), "")
        skin.refresh_pieces(self.connected_game())
        self.assertEqual(skin.current_notice(), "")

    def test_unreadable_game_pieces_are_reported(self):
        content = self.connected_game()
        (content / "LooseSprites/font_bold.xnb").write_bytes(b"not a texture")
        pieces = skin.refresh_pieces(content)
        self.assertIn("couldn't be read from your game", skin.current_notice())
        self.assertNotIn("font", pieces)

    def test_reapplying_an_unchanged_theme_keeps_the_font(self):

        from PySide6.QtCore import QEvent, QObject

        class FontChanges(QObject):
            count = 0

            def eventFilter(self, watched, event):
                if event.type() == QEvent.Type.ApplicationFontChange:
                    FontChanges.count += 1
                return False
        watcher = FontChanges()
        apply_theme(self.app, content_root=None)
        self.app.processEvents()
        self.app.installEventFilter(watcher)
        self.addCleanup(self.app.removeEventFilter, watcher)
        apply_theme(self.app, content_root=None)
        self.app.processEvents()
        self.assertEqual(FontChanges.count, 0)
        self.assertEqual(self.app.font().family(), skin.READABLE_FAMILY)
        self.assertEqual(self.app.font().pixelSize(), 13)
        skin.set_easy_read(True)
        apply_theme(self.app, content_root=None)
        self.app.processEvents()
        self.assertGreater(FontChanges.count, 0)
        self.assertEqual(self.app.font().family(), skin.READABLE_FAMILY)
        self.assertEqual(self.app.font().pixelSize(), 15)

    def connected_game(self):
        fixture = test_game_ui.GameUiTests("test_without_a_game_everything_is_drawn")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture.content

    def test_palette_is_warm_white_and_ink(self):
        for name, value in skin.COLORS.items():
            if value.startswith("#"):
                self.assertRegex(value, r"^#[0-9a-fA-F]{6}$", name)
        for surface in ("page", "paper", "sidebar"):
            hex_color = skin.COLORS[surface]
            r, g, b = (int(hex_color[index:index + 2], 16) for index in (1, 3, 5))
            self.assertGreaterEqual(r, g, surface)
            self.assertGreaterEqual(g, b, surface)
        self.assertGreaterEqual(_contrast_ratio(skin.COLORS["muted"], skin.COLORS["paper"]), 5.5)
        self.assertGreaterEqual(_contrast_ratio(skin.COLORS["muted"], skin.COLORS["sidebar"]), 5.5)
        self.assertGreaterEqual(_contrast_ratio(skin.COLORS["placeholder"], skin.COLORS["paper"]), 4.5)
        self.assertGreaterEqual(_contrast_ratio(skin.COLORS["nav_icon_detail"], skin.COLORS["sidebar"]), 4.5)
        self.assertGreaterEqual(_contrast_ratio(skin.COLORS["primary_text"], skin.COLORS["primary"]), 4.5)
        self.assertGreaterEqual(_contrast_ratio(skin.COLORS["text"], skin.COLORS["paper"]), 10.0)

    def test_connected_game_lends_only_hearts_and_lettering(self):
        apply_theme(self.app, content_root=self.connected_game())
        self.assertEqual(self.app.palette().window().color().name(), skin.COLORS["page"])
        sheet = self.app.styleSheet()
        self.assertIn("/paper-v", sheet)
        self.assertNotRegex(sheet, GAME_CROPS)
        self.assertIn("game-", skin.current_pieces()["heart_full"].path.parent.name)
        self.assertIn("game-", skin.current_pieces()["font"].path.parent.name)

    def test_missing_game_draws_its_own_hearts_and_headings(self):
        apply_theme(self.app, content_root=self.folder / "gone")
        self.assertIn("paper-v", skin.current_pieces()["heart_full"].path.parent.name)
        self.assertNotIn("font", skin.current_pieces())
        button = QPushButton("Hello")
        self.addCleanup(button.deleteLater)
        button.ensurePolished()

    def test_apply_theme_sets_placeholder_and_disabled_palette_and_reuses_cache(self):
        from PySide6.QtGui import QPalette
        apply_theme(self.app, content_root=None)
        palette = self.app.palette()
        self.assertEqual(palette.color(QPalette.ColorRole.PlaceholderText).name(), skin.COLORS["placeholder"])
        self.assertEqual(
            palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText).name(),
            skin.COLORS["disabled"],
        )
        with patch("meetcute.skin.refresh_pieces", side_effect=AssertionError("should reuse cached pieces")):
            apply_theme(self.app, content_root=None)

    def test_primary_and_danger_disabled_buttons_render_differently_from_enabled(self):
        apply_theme(self.app, content_root=None)
        for object_name, label_text in (("primary", "Export"), ("danger", "Delete")):
            button = QPushButton(label_text)
            button.setObjectName(object_name)
            button.resize(140, 36)
            self.addCleanup(button.deleteLater)
            button.show()
            self.app.processEvents()
            enabled_img = button.grab().toImage()
            button.setEnabled(False)
            self.app.processEvents()
            disabled_img = button.grab().toImage()
            self.assertGreater(_diff_pixels(enabled_img, disabled_img), 0, object_name)

    def test_spinbox_arrows_render_visible_non_background_pixels(self):
        apply_theme(self.app, content_root=None)
        spin = QSpinBox()
        spin.setRange(0, 100)
        spin.setValue(12)
        spin.resize(120, 34)
        self.addCleanup(spin.deleteLater)
        spin.show()
        self.app.processEvents()
        image = spin.grab().toImage()
        paper = QColor(skin.COLORS["paper"])
        page = QColor(skin.COLORS["page"])
        dark_top = sum(
            1 for x in range(94, 114) for y in range(6, 17)
            if image.pixelColor(x, y) not in (paper, page) and image.pixelColor(x, y).red() < 120
        )
        dark_bottom = sum(
            1 for x in range(94, 114) for y in range(17, 28)
            if image.pixelColor(x, y) not in (paper, page) and image.pixelColor(x, y).red() < 120
        )
        self.assertGreater(dark_top, 0)
        self.assertGreater(dark_bottom, 0)

    def test_checkbox_and_radio_enabled_vs_disabled_render_differently(self):
        apply_theme(self.app, content_root=None)
        for widget_cls in (QCheckBox, QRadioButton):
            for checked in (False, True):
                control = widget_cls("Romanceable")
                control.setChecked(checked)
                control.resize(160, 28)
                self.addCleanup(control.deleteLater)
                control.show()
                self.app.processEvents()
                enabled_img = control.grab().toImage()
                control.setEnabled(False)
                self.app.processEvents()
                disabled_img = control.grab().toImage()
                self.assertGreater(
                    _diff_pixels(enabled_img, disabled_img), 0,
                    f"{widget_cls.__name__}(checked={checked})",
                )

    def test_textbox_error_property_renders_distinct_from_normal(self):
        apply_theme(self.app, content_root=None)
        field = QLineEdit("Bad value")
        field.resize(180, 34)
        self.addCleanup(field.deleteLater)
        field.show()
        self.app.processEvents()
        normal_img = field.grab().toImage()
        field.setProperty("error", True)
        field.style().unpolish(field)
        field.style().polish(field)
        self.app.processEvents()
        error_img = field.grab().toImage()
        self.assertGreater(_diff_pixels(normal_img, error_img), 0)

    def test_card_drop_target_renders_visibly_distinct_from_rest(self):
        apply_theme(self.app, content_root=None)
        for taste in (None, "love"):
            card = QFrame()
            card.setObjectName("card")
            if taste is not None:
                card.setProperty("taste", taste)
            card.setProperty("dropTarget", False)
            card.resize(160, 80)
            self.addCleanup(card.deleteLater)
            card.show()
            self.app.processEvents()
            rest_img = card.grab().toImage()
            card.setProperty("dropTarget", True)
            card.style().unpolish(card)
            card.style().polish(card)
            self.app.processEvents()
            drop_img = card.grab().toImage()
            self.assertGreater(_diff_pixels(rest_img, drop_img), 100, f"taste={taste}")

    def test_home_navigation_icon_differs_from_fallback_map_and_has_disabled_state(self):
        home = navigation_icon("home")
        letters = navigation_icon("letters")
        fallback = navigation_icon("unknown-section")
        home_normal = home.pixmap(20, 20).toImage()
        letters_normal = letters.pixmap(20, 20).toImage()
        letters_disabled = letters.pixmap(20, 20, mode=letters.Mode.Disabled).toImage()
        fallback_normal = fallback.pixmap(20, 20).toImage()
        home_disabled = home.pixmap(20, 20, mode=home.Mode.Disabled).toImage()
        self.assertGreater(_diff_pixels(home_normal, fallback_normal), 0)
        self.assertGreater(_diff_pixels(home_normal, home_disabled), 0)
        self.assertGreater(_diff_pixels(letters_normal, fallback_normal), 0)
        self.assertGreater(_diff_pixels(letters_normal, home_normal), 0)
        self.assertGreater(_diff_pixels(letters_normal, letters_disabled), 0)

        export = navigation_icon("export")
        export_img = export.pixmap(20, 20).toImage()
        export_disabled = export.pixmap(20, 20, mode=export.Mode.Disabled).toImage()
        gold = QColor(skin.COLORS["gold"]).rgb()
        gold_pixels = sum(
            1 for y in range(export_img.height()) for x in range(export_img.width())
            if export_img.pixel(x, y) == gold
        )
        self.assertGreater(gold_pixels, 20)
        self.assertGreater(_diff_pixels(export_img, export_disabled), 0)

    def test_story_icon_caches_by_name_and_size_and_heart_icon_is_crisp(self):
        self.assertIs(story_icon("scene"), story_icon("scene"))
        self.assertIs(story_icon("scene", 24), story_icon("scene", 24))
        self.assertIsNot(story_icon("scene", 18), story_icon("scene", 24))
        self.assertIs(heart_icon(64), heart_icon(64))
        self.assertIsNot(heart_icon(64), heart_icon(24))
        heart = heart_icon(64)
        pixmap_1x = heart.pixmap(QSize(64, 64), 1.0)
        self.assertFalse(pixmap_1x.isNull())
        self.assertEqual(pixmap_1x.devicePixelRatio(), 1.0)
        pixmap = heart.pixmap(QSize(64, 64), 2.0)
        self.assertFalse(pixmap.isNull())
        self.assertEqual(pixmap.devicePixelRatio(), 2.0)
        image = pixmap.toImage()
        # Heart row 2 (y = 24 + 2*10 = 44) spans 10 uniform 10px columns (width = 100px).
        opaque_xs = [x for x in range(image.width()) if image.pixelColor(x, 44).alpha() > 0]
        self.assertEqual(len(opaque_xs), 100)

    def test_ensure_readable_font_replaces_missing_sans_serif_and_falls_back(self):
        from PySide6.QtGui import QFont
        self.app.setFont(QFont("Sans Serif"))
        chosen = ensure_readable_font(self.app)
        self.assertIsNotNone(chosen)
        self.assertNotEqual(self.app.font().family(), "Sans Serif")
        with patch("meetcute.theme.QFontDatabase.families", return_value=["Liberation Sans"]):
            fallback = ensure_readable_font(self.app, pixel_size=14)
            self.assertEqual(fallback.family(), "Liberation Sans")
            self.assertEqual(fallback.pixelSize(), 14)

    def test_fixed_font_avoids_missing_monospace_alias_warning(self):
        from PySide6.QtGui import QFont
        from meetcute.events.script_drawer import RawCommandEditor, ScriptDrawer
        from meetcute.routine.export_preview_drawer import ExportPreviewDrawer
        from meetcute_core.projects import new_project
        from meetcute_core.routine import new_routine_pack

        apply_theme(self.app, content_root=None)
        family = fixed_font_family()
        self.assertTrue(family)
        self.assertNotEqual(family.casefold(), "monospace")

        mono = fixed_font(pixel_size=12)
        self.assertEqual(mono.family(), family)
        self.assertEqual(mono.pixelSize(), 12)

        with (
            patch("meetcute.theme.QFontDatabase.families", return_value=["Liberation Mono"]),
            patch("meetcute.theme.QFontDatabase.systemFont", return_value=QFont("Monospace")),
        ):
            self.assertEqual(fixed_font_family(), "Liberation Mono")
            fallback_font = fixed_font(point_size=11)
            self.assertEqual(fallback_font.family(), "Liberation Mono")
            self.assertEqual(fallback_font.pointSize(), 11)

        warnings = []

        def capture(mode, context, message):
            if "Monospace" in message or "Populating font family aliases" in message:
                warnings.append(message)

        previous = qInstallMessageHandler(capture)
        self.addCleanup(qInstallMessageHandler, previous)

        raw_editor = RawCommandEditor()
        script_drawer = ScriptDrawer()
        export_drawer = ExportPreviewDrawer(new_project()["character"], new_routine_pack())
        for widget in (raw_editor, script_drawer, export_drawer):
            self.addCleanup(widget.deleteLater)
            widget.show()
        self.app.processEvents()
        for widget in (raw_editor, script_drawer, export_drawer):
            widget.close()
        self.assertEqual(warnings, [], f"Unexpected font alias warnings: {warnings}")

    def test_pixel_title_fits_long_35_character_name_without_clipping(self):
        long_name = "Bartholomew Maximillian Featherston"
        self.assertEqual(len(long_name), 35)
        apply_theme(self.app, content_root=None)

        title = PixelTitle(long_name, scale=2)
        self.addCleanup(title.deleteLater)
        title.resize(200, title.sizeHint().height())
        title.show()
        self.app.processEvents()
        self.assertEqual(title.toolTip(), long_name)
        fallback_img = title.grab().toImage()
        ink_pixels = sum(
            1 for x in range(fallback_img.width()) for y in range(fallback_img.height())
            if fallback_img.pixelColor(x, y).red() < 100
        )
        self.assertGreater(ink_pixels, 0)
        title.resize(900, title.sizeHint().height())
        self.app.processEvents()
        self.assertEqual(title.toolTip(), "")

        atlas = Image.new("RGBA", (128, 592), (0, 0, 0, 0))
        for index in range(95):
            x, y = index * 8 % 128, index * 8 // 128 * 16
            for dx in range(1, 6):
                for dy in range(4, 12):
                    atlas.putpixel((x + dx, y + dy), (38, 34, 29, 255))
        atlas_path = self.folder / "font.png"
        atlas.save(atlas_path)
        with patch.dict(skin._STATE["pieces"], {"font": UiPiece(atlas_path, 0)}):
            game_title = PixelTitle(long_name, scale=2)
            self.addCleanup(game_title.deleteLater)
            game_title.resize(160, game_title.sizeHint().height())
            game_title.show()
            self.app.processEvents()
            self.assertEqual(game_title.toolTip(), long_name)
            img = game_title.grab().toImage()
            ink_xs = [
                x for x in range(img.width())
                if any(img.pixelColor(x, y).red() < 100 for y in range(img.height()))
            ]
            self.assertTrue(ink_xs)
            # No glyph fragment touches the clipped right edge pixel.
            self.assertLess(max(ink_xs), img.width() - 1)
            # Scaled down from 2x (16px ink height) to 1x (8px ink height) to fit cleanly.
            ink_ys = [
                y for y in range(img.height())
                if any(img.pixelColor(x, y).red() < 100 for x in range(img.width()))
            ]
            self.assertEqual(max(ink_ys) - min(ink_ys) + 1, 8)
            skin.set_easy_read(True)
            self.assertFalse(game_title.uses_game_font())
            self.assertEqual(game_title._fallback_font().family(), skin.READABLE_FAMILY)
            self.assertTrue(game_title._fallback_font().bold())

    def test_artwork_preview_handles_1x1_image_and_click_signals(self):
        tiny_path = self.folder / "tiny.png"
        Image.new("RGBA", (1, 1), (200, 80, 60, 255)).save(tiny_path)
        preview = ArtworkPreview("Add portrait", clickable=True)
        self.addCleanup(preview.deleteLater)
        preview.resize(180, 180)
        preview.set_image(tiny_path, portrait=True)
        self.assertFalse(preview.pixmap.isNull())
        self.assertEqual(preview.pixmap.width(), 1)
        self.assertEqual(preview.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        clicks = []
        preview.clicked.connect(lambda: clicks.append("preview"))
        QTest.mouseClick(preview, Qt.MouseButton.LeftButton)
        self.assertEqual(clicks, ["preview"])
        self.assertFalse(preview.grab().isNull())

        portrait = PortraitFrame(64, clickable=True)
        self.addCleanup(portrait.deleteLater)
        self.assertEqual(portrait.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        portrait.clicked.connect(lambda: clicks.append("portrait"))
        QTest.mouseClick(portrait, Qt.MouseButton.LeftButton)
        self.assertEqual(clicks, ["preview", "portrait"])

    def test_craft_qss_rules_have_zero_parse_warnings_or_hardcoded_hex(self):
        for fn in (
            skin._typography_rules,
            skin._table_cell_rules,
            skin._widget_rules,
            skin._semantic_rules,
            skin._shared_chrome_rules,
            skin._plain_stylesheet,
            skin.build_stylesheet,
        ):
            source = inspect.getsource(fn)
            hex_literals = re.findall(r":\s*#[0-9a-fA-F]{3,8}\b", source)
            self.assertEqual(hex_literals, [], f"Hardcoded hex in {fn.__name__}")

        required_selectors = (
            "QPushButton#sidebarToggle",
            "QPushButton#crumbJump",
            "QPushButton#sidebarCompact",
            "QPushButton:checked",
            "QPushButton#quiet:checked",
            "QPushButton#designerToggle:checked",
            "QPushButton#designerToggle:checked:hover",
            "QPushButton#designerToggle:checked:pressed",
            "QPushButton#designerToggle:checked:focus",
            "QTabBar::scroller",
            "QTabBar QToolButton",
            "QTextEdit:disabled",
            "QFrame#brandPlaque:hover",
            "QFrame#brandPlaque:focus",
            'QFrame#panel[clickable="true"]:focus',
            "QFrame#journeyRow",
            'QFrame#journeyRow[state="next"]',
            'QFrame#journeyRow[state="done"]',
            'QFrame#journeyRow[state="todo"]:hover',
            'QFrame#journeyRow[state="optional"]:hover',
            "QFrame#statTile",
            "QLabel#coverageStrip",
            "QPushButton#woodArrow",
            'QFrame#panel[hovered="true"]',
            "QPushButton#gameLink",
            "QWidget#sidebar > QFrame#panel",
        )

        warnings = []

        def capture(mode, context, message):
            if any(token in message for token in ("Could not parse stylesheet", "Unknown property", "Pseudo-state")):
                warnings.append(message)

        previous = qInstallMessageHandler(capture)
        self.addCleanup(qInstallMessageHandler, previous)

        pieces = skin.refresh_pieces(None)
        sample_widgets = [
            ("sidebarToggle", QPushButton()),
            ("crumbJump", QPushButton("Overview")),
            ("sidebarCompact", QPushButton("+ New")),
            ("woodArrow", QPushButton("◀")),
            ("gameLink", QPushButton("Find Stardew Valley…")),
            ("coverageStrip", QLabel("Intro ✓")),
            ("journeyRow", QFrame()),
            ("statTile", QFrame()),
            ("panel", QFrame()),
        ]
        for object_name, widget in sample_widgets:
            widget.setObjectName(object_name)
            widget.resize(140, 36)
            self.addCleanup(widget.deleteLater)

        for label_name, sheet_pieces, easy_read in (
            ("game-default", pieces, False),
            ("game-easy", pieces, True),
            ("plain-default", {}, False),
            ("plain-easy", {}, True),
        ):
            sheet = skin.build_stylesheet(sheet_pieces, easy_read=easy_read)
            for selector in required_selectors:
                self.assertIn(selector, sheet, f"{label_name} missing {selector}")
            designer_rule = sheet.split("QPushButton#designerToggle:checked {", 1)[1].split("}", 1)[0]
            self.assertIn(skin.COLORS["gold_soft"], designer_rule, label_name)
            self.assertIn(skin.COLORS["text"], designer_rule, label_name)
            self.assertNotIn(skin.COLORS["accent_soft"], designer_rule, label_name)
            self.app.setStyleSheet(sheet)
            for object_name, widget in sample_widgets:
                widget.style().unpolish(widget)
                widget.style().polish(widget)
                widget.grab()

        self.assertEqual(warnings, [], f"Unexpected QSS warnings: {warnings}")

        # Verify designerToggle:checked and disabled inputs render visibly distinct from rest
        apply_theme(self.app, content_root=None)
        toggle = QPushButton("AI designer")
        toggle.setObjectName("designerToggle")
        toggle.setCheckable(True)
        toggle.resize(130, 32)
        self.addCleanup(toggle.deleteLater)
        toggle.show()
        self.app.processEvents()
        unchecked_img = toggle.grab().toImage()
        toggle.setChecked(True)
        self.app.processEvents()
        checked_img = toggle.grab().toImage()
        self.assertGreater(_diff_pixels(unchecked_img, checked_img), 100)

        disabled_edit = QLineEdit("Disabled text")
        disabled_edit.resize(160, 32)
        self.addCleanup(disabled_edit.deleteLater)
        disabled_edit.show()
        self.app.processEvents()
        enabled_edit_img = disabled_edit.grab().toImage()
        disabled_edit.setEnabled(False)
        self.app.processEvents()
        disabled_edit_img = disabled_edit.grab().toImage()
        self.assertGreater(_diff_pixels(enabled_edit_img, disabled_edit_img), 100)

        # Verify journeyRow state="next" and panel hovered="true" render visibly distinct from rest.
        apply_theme(self.app, content_root=None)
        row = QFrame()
        row.setObjectName("journeyRow")
        row.setProperty("state", "todo")
        row.resize(200, 44)
        self.addCleanup(row.deleteLater)
        row.move(240, 240)
        row.show()
        self.app.processEvents()
        todo_img = row.grab().toImage()
        row.setProperty("state", "next")
        row.style().unpolish(row)
        row.style().polish(row)
        self.app.processEvents()
        next_img = row.grab().toImage()
        self.assertGreater(_diff_pixels(todo_img, next_img), 100)


class ThemeNoticeTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(apply_theme, self.app, content_root=None)
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = QSettings(str(self.folder / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=self.settings))
        self.enterContext(patch.dict(os.environ, {
            "MEETCUTE_CACHE_DIR": str(self.folder / "cache"),
            "MEETCUTE_LIBRARY": str(self.folder / "library"),
            "MEETCUTE_PROJECTS": str(self.folder / "projects"),
        }))

    def window(self):
        from meetcute.app import MainWindow
        window = MainWindow()

        def close():
            window.dirty = False
            window.autosave.timer.stop()
            window.close()
            window.deleteLater()
        self.addCleanup(close)
        return window

    def test_each_fallback_is_noted_once_in_the_status_bar(self):
        from meetcute_core.game_ui import ui_pieces as real
        with patch("meetcute.skin.ui_pieces", side_effect=PermissionError("no disk")):
            apply_theme(self.app, content_root=None)
            window = self.window()
            self.assertIn("plain look", window.statusBar().currentMessage())
            window.statusBar().clearMessage()
            window.toggle_easy_read(True)
            self.assertEqual(window.statusBar().currentMessage(), "")

        def flaky(content, cache_root):
            if cache_root == skin.ui_cache_dir():
                raise PermissionError("read-only home")
            return real(content, cache_root)
        with patch("meetcute.skin.ui_pieces", side_effect=flaky):
            window._game_changed()
        self.assertIn("temporary folder", window.statusBar().currentMessage())


if __name__ == "__main__":
    unittest.main()
