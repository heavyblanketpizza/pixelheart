"""Behavioral tests for the collapsible sidebar, studio topbar jump menu, and completion seals."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QRect, QSettings, QSize, Qt
from PySide6.QtGui import QImage, QKeySequence, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyleOptionViewItem

from meetcute.app import (
    MainWindow,
    NEXT_ROLE,
    NavigationDelegate,
    PROGRESS_ROLE,
    SECTION_INDEX,
    SECTIONS,
    SIDEBAR_VISIBLE_KEY,
    _saved_sidebar_visible,
)
from meetcute.theme import apply_theme
from tests.qt_support import QtTestCase


def _diff_pixels(first: QImage, second: QImage) -> int:
    a = first.convertToFormat(QImage.Format.Format_ARGB32)
    b = second.convertToFormat(QImage.Format.Format_ARGB32)
    assert a.size() == b.size()
    a_bytes = bytes(a.constBits())
    b_bytes = bytes(b.constBits())
    return sum(
        1
        for offset in range(0, len(a_bytes), 4)
        if a_bytes[offset:offset + 4] != b_bytes[offset:offset + 4]
    )


class SidebarToggleTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app, content_root=None)

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = QSettings(str(self.folder / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("meetcute.game_import.game_import_settings", return_value=self.settings))
        self.enterContext(patch("meetcute.interior_editor.game_import_settings", return_value=self.settings))
        self.library = self.folder / "MEETC#TE"
        self.projects = self.folder / "projects"
        self.enterContext(patch.dict(os.environ, {
            "MEETCUTE_LIBRARY": str(self.library),
            "MEETCUTE_PROJECTS": str(self.projects),
        }))

    def make_window(self, **options):
        window = MainWindow(auto_download_icons=False, **options)

        def cleanup():
            window.autosave.timer.stop()
            window.dirty = False
            window.close()
            window.deleteLater()
            self.app.processEvents()

        self.addCleanup(cleanup)
        return window

    def settle(self):
        for _ in range(4):
            self.app.processEvents()

    def test_default_visible_streamlined_sidebar_chrome_and_topbar_icons(self):
        window = self.make_window()
        window.resize(1020, 700)
        window.show()
        self.settle()

        self.assertTrue(window.sidebar_visible())
        self.assertFalse(window.sidebar.isHidden())
        self.assertEqual(window.sidebar.objectName(), "sidebar")
        self.assertEqual(window.sidebar.width(), 244)
        self.assertTrue(window.sidebar_action.isChecked())
        self.assertTrue(window.section_jump_button.isHidden())
        self.assertEqual(window.sidebar_toggle_button.objectName(), "sidebarToggle")
        self.assertEqual(window.sidebar_toggle_button.minimumSize(), window.sidebar_toggle_button.maximumSize())
        self.assertIn(window.sidebar_toggle_button.width(), (30, 32))
        self.assertEqual(window.sidebar_toggle_button.width(), window.sidebar_toggle_button.height())
        self.assertEqual(window.sidebar_toggle_button.iconSize(), QSize(18, 18))
        self.assertFalse(window.sidebar_toggle_button.icon().isNull())
        ctrl_b = QKeySequence("Ctrl+B").toString(QKeySequence.SequenceFormat.NativeText)
        self.assertEqual(window.sidebar_toggle_button.toolTip(), f"Hide sidebar ({ctrl_b})")
        self.assertFalse(window.designer_toggle_button.icon().isNull())
        self.assertEqual(window.designer_toggle_button.iconSize(), QSize(16, 16))
        self.assertEqual(window.sidebar_toggle_button.height(), 32)
        self.assertEqual(window.designer_toggle_button.height(), 32)
        self.assertEqual(window.save_button.height(), 32)
        self.assertEqual(window.sidebar_toggle_button.focusPolicy(), Qt.FocusPolicy.TabFocus)
        self.assertEqual(window.section_jump_button.focusPolicy(), Qt.FocusPolicy.TabFocus)
        self.assertEqual(window.game_status_button.focusPolicy(), Qt.FocusPolicy.TabFocus)
        self.assertEqual(window.brand_header.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        self.assertEqual(window.character_badge.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        self.assertEqual(window.navigation.item(0).sizeHint().height(), 36)

        # Compact horizontal sidebar actions fit cleanly and character badge stays direct child of sidebar
        self.assertEqual(window.new_button.text(), "+ New")
        self.assertEqual(window.new_button.objectName(), "sidebarCompact")
        self.assertEqual(window.open_button.text(), "Open…")
        self.assertEqual(window.open_button.objectName(), "sidebarCompact")
        self.assertGreaterEqual(window.new_button.width(), window.new_button.sizeHint().width())
        self.assertGreaterEqual(window.open_button.width(), window.open_button.sizeHint().width())
        self.assertEqual(window.new_button.geometry().y(), window.open_button.geometry().y())
        self.assertIs(window.character_badge.parentWidget(), window.sidebar)
        self.assertEqual(window.character_badge.objectName(), "panel")
        self.assertEqual(window.sidebar_character_hearts.text(), "0/8 ♥")

        # &View menu preserves existing actions and inserts &Show sidebar right after &AI designer
        view_menu = next(a.menu() for a in window.menuBar().actions() if a.text() == "&View")
        view_texts = [a.text() for a in view_menu.actions() if not a.isSeparator()]
        self.assertEqual(
            view_texts,
            ["&Find Stardew Valley…", "&AI designer", "&Show sidebar", "Set up AI designer…", "&Easier-to-read text"],
        )

    def test_toggle_via_button_method_action_and_ctrl_b_shortcut(self):
        window = self.make_window()
        window.resize(1020, 700)
        window.show()
        self.settle()

        # 1. Topbar toggle button collapses
        window.sidebar_toggle_button.click()
        self.settle()
        self.assertFalse(window.sidebar_visible())
        self.assertTrue(window.sidebar.isHidden())
        self.assertFalse(window.sidebar_action.isChecked())
        self.assertFalse(window.section_jump_button.isHidden())
        self.assertEqual(window.section_jump_button.height(), 32)
        ctrl_b = QKeySequence("Ctrl+B").toString(QKeySequence.SequenceFormat.NativeText)
        self.assertEqual(window.sidebar_toggle_button.toolTip(), f"Show sidebar ({ctrl_b})")

        # 2. toggle_sidebar() restores
        window.toggle_sidebar()
        self.settle()
        self.assertTrue(window.sidebar_visible())
        self.assertFalse(window.sidebar.isHidden())
        self.assertTrue(window.sidebar_action.isChecked())
        self.assertTrue(window.section_jump_button.isHidden())

        # 3. View -> Show sidebar action collapses
        window.sidebar_action.trigger()
        self.settle()
        self.assertFalse(window.sidebar_visible())
        self.assertTrue(window.sidebar.isHidden())

        # 4. Ctrl+B shortcut restores and collapses again
        window.activateWindow()
        self.settle()
        QTest.keySequence(window, QKeySequence("Ctrl+B"))
        self.settle()
        self.assertTrue(window.sidebar_visible())
        self.assertFalse(window.sidebar.isHidden())

        QTest.keySequence(window, QKeySequence("Ctrl+B"))
        self.settle()
        self.assertFalse(window.sidebar_visible())
        self.assertTrue(window.sidebar.isHidden())

    def test_sidebar_visibility_persists_across_window_instances_and_respects_remember_flag(self):
        first = self.make_window()
        first.set_sidebar_visible(False, remember=False)
        self.assertFalse(first.sidebar_visible())
        self.assertIsNone(self.settings.value(SIDEBAR_VISIBLE_KEY))

        first.set_sidebar_visible(False, remember=True)
        self.assertFalse(_saved_sidebar_visible())

        reopened = self.make_window()
        reopened.show()
        self.settle()
        self.assertFalse(reopened.sidebar_visible())
        self.assertTrue(reopened.sidebar.isHidden())
        self.assertFalse(reopened.sidebar_action.isChecked())
        self.assertFalse(reopened.section_jump_button.isHidden())
        self.assertIsNot(QApplication.focusWidget(), reopened.navigation)

        reopened.set_sidebar_visible(True, remember=True)
        third = self.make_window()
        self.assertTrue(third.sidebar_visible())
        self.assertFalse(third.sidebar.isHidden())
        self.assertTrue(third.sidebar_action.isChecked())

    def test_resilience_against_simplenamespace_mocked_settings(self):
        for raw_value in ("", "/tmp/some-folder", "true"):
            with self.subTest(raw_value=raw_value):
                fake = SimpleNamespace(value=lambda *_, v=raw_value: v)
                with patch("meetcute.game_import.game_import_settings", return_value=fake):
                    self.assertTrue(_saved_sidebar_visible())
                    window = self.make_window()
                    self.assertTrue(window.sidebar_visible())
                    # Toggling must not crash when setValue/sync are absent
                    window.toggle_sidebar()
                    self.assertFalse(window.sidebar_visible())
                    window.toggle_sidebar()
                    self.assertTrue(window.sidebar_visible())

        for false_value in (False, "false", "FALSE", "0", "no", "off"):
            with self.subTest(false_value=false_value):
                fake = SimpleNamespace(value=lambda *_, v=false_value: v)
                with patch("meetcute.game_import.game_import_settings", return_value=fake):
                    self.assertFalse(_saved_sidebar_visible())

        with patch("meetcute.game_import.game_import_settings", return_value=SimpleNamespace()):
            self.assertTrue(_saved_sidebar_visible())

    def test_section_jump_button_breadcrumb_menu_navigation_and_all_characters(self):
        window = self.make_window()
        window.identity.fields["name"].setText("Second NPC")
        window.update_title()
        window.show()
        self.settle()

        # Visible sidebar: full breadcrumb, jump button hidden
        self.assertEqual(window.breadcrumb.text(), "SECOND NPC  /  OVERVIEW")
        self.assertTrue(window.section_jump_button.isHidden())

        # Collapsed sidebar: shortened breadcrumb still contains character name, jump button visible
        window.set_sidebar_visible(False)
        self.settle()
        self.assertEqual(window.breadcrumb.text(), "SECOND NPC  /")
        self.assertIn("SECOND NPC", window.breadcrumb.text())
        self.assertFalse(window.section_jump_button.isHidden())
        self.assertEqual(window.section_jump_button.text(), "Overview")
        self.assertFalse(window.section_jump_button.icon().isNull())

        # Populate menu via aboutToShow and verify all 9 sections + separator + All characters
        window.section_jump_menu.aboutToShow.emit()
        actions = window.section_jump_menu.actions()
        non_sep = [action for action in actions if not action.isSeparator()]
        self.assertEqual(len(non_sep), len(SECTIONS) + 1)
        self.assertTrue(any(action.isSeparator() for action in actions))
        self.assertEqual(non_sep[0].text(), "Overview ✓")
        self.assertEqual(non_sep[-1].text(), "← All characters")
        for action in non_sep[:-1]:
            self.assertFalse(action.icon().isNull(), action.text())

        # Triggering Artwork jumps there and escapes '&' cleanly for Qt button text
        artwork_action = next(action for action in non_sep if action.data() == "artwork")
        artwork_action.trigger()
        self.settle()
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["artwork"])
        self.assertEqual(window.section_jump_button.text(), "Portraits && sprites")
        self.assertEqual(window.breadcrumb.text(), "SECOND NPC  /")

        # Re-populating marks the new active section with ✓
        window.section_jump_menu.aboutToShow.emit()
        updated = [action for action in window.section_jump_menu.actions() if not action.isSeparator()]
        self.assertEqual(updated[0].text(), "Overview")
        artwork_updated = next(action for action in updated if action.data() == "artwork")
        self.assertEqual(artwork_updated.text(), "Portraits && sprites ✓")

        # Triggering "← All characters" returns to Welcome screen
        window.dirty = False
        updated[-1].trigger()
        self.settle()
        self.assertFalse(window.workspace_active())
        self.assertIs(window.root_stack.currentWidget(), window.welcome)

    def test_sidebar_action_disabled_on_welcome_screen_and_enabled_in_workspace(self):
        window = self.make_window(show_welcome=True)
        window.show()
        self.settle()

        self.assertFalse(window.workspace_active())
        self.assertFalse(window.sidebar_action.isEnabled())
        window.toggle_sidebar()
        self.assertTrue(window.sidebar_visible())

        window.show_workspace()
        self.settle()
        self.assertTrue(window.workspace_active())
        self.assertTrue(window.sidebar_action.isEnabled())

        window.set_sidebar_visible(False)
        window.show_home()
        self.settle()
        self.assertFalse(window.sidebar_action.isEnabled())

        # Re-entering workspace with collapsed sidebar must not focus hidden navigation
        window.show_workspace()
        self.settle()
        self.assertTrue(window.sidebar_action.isEnabled())
        self.assertTrue(window.sidebar.isHidden())
        self.assertIsNot(QApplication.focusWidget(), window.navigation)

    def test_collapsing_sidebar_grants_extra_workspace_width_at_minimum_size(self):
        window = self.make_window()
        window.resize(1020, 700)
        window.show()
        self.settle()

        expanded_stack_width = window.stack.width()
        self.assertFalse(window.sidebar.isHidden())
        self.assertEqual(window.sidebar.width(), 244)

        window.set_sidebar_visible(False)
        self.settle()
        collapsed_stack_width = window.stack.width()
        self.assertGreaterEqual(collapsed_stack_width - expanded_stack_width, 230)

        # Jump button sits right beside the breadcrumb and stays visible even with a long character name
        self.assertLessEqual(
            window.section_jump_button.geometry().left() - window.breadcrumb.geometry().right(),
            16,
        )
        window.identity.fields["name"].setText("A" * 60)
        window.update_title()
        self.settle()
        self.assertEqual(window.width(), 1020)
        self.assertGreaterEqual(window.section_jump_button.width(), window.section_jump_button.sizeHint().width())
        self.assertLessEqual(window.save_button.geometry().right(), window.width())

        window.set_sidebar_visible(True)
        self.settle()
        self.assertEqual(window.stack.width(), expanded_stack_width)

    def test_navigation_delegate_renders_distinct_completion_seals_for_done_next_and_todo(self):
        window = self.make_window()
        window.show()
        self.settle()

        # Initially identity is the upcoming step (next), gifts is todo, overview has no seal
        self.assertIsNone(window.navigation.item(SECTION_INDEX["overview"]).data(PROGRESS_ROLE))
        self.assertIs(window.navigation.item(SECTION_INDEX["overview"]).data(NEXT_ROLE), False)
        self.assertIs(window.navigation.item(SECTION_INDEX["identity"]).data(PROGRESS_ROLE), False)
        self.assertIs(window.navigation.item(SECTION_INDEX["identity"]).data(NEXT_ROLE), True)
        self.assertIs(window.navigation.item(SECTION_INDEX["gifts"]).data(PROGRESS_ROLE), False)
        self.assertIs(window.navigation.item(SECTION_INDEX["gifts"]).data(NEXT_ROLE), False)

        # Naming the character makes identity done and advances next to dialogue
        window.identity.fields["name"].setText("Mira")
        window.refresh_progress()
        self.assertIs(window.navigation.item(SECTION_INDEX["identity"]).data(PROGRESS_ROLE), True)
        self.assertIs(window.navigation.item(SECTION_INDEX["identity"]).data(NEXT_ROLE), False)
        self.assertIs(window.navigation.item(SECTION_INDEX["dialogue"]).data(PROGRESS_ROLE), False)
        self.assertIs(window.navigation.item(SECTION_INDEX["dialogue"]).data(NEXT_ROLE), True)
        self.assertIs(window.navigation.item(SECTION_INDEX["gifts"]).data(PROGRESS_ROLE), False)
        self.assertIs(window.navigation.item(SECTION_INDEX["gifts"]).data(NEXT_ROLE), False)

        delegate = window.navigation.itemDelegate()
        self.assertIsInstance(delegate, NavigationDelegate)
        model = window.navigation.model()

        def render_seal_patch(section_key: str, dpr: float = 1.0) -> QImage:
            scale = int(round(dpr))
            image = QImage(220 * scale, 34 * scale, QImage.Format.Format_ARGB32_Premultiplied)
            image.setDevicePixelRatio(dpr)
            image.fill(Qt.GlobalColor.transparent)
            option = QStyleOptionViewItem()
            option.rect = QRect(0, 0, 220, 34)
            option.widget = window.navigation
            option.font = window.navigation.font()
            painter = QPainter(image)
            delegate.paint(painter, option, model.index(SECTION_INDEX[section_key], 0))
            painter.end()
            # Crop strictly to the right-margin seal box so label text differences don't confound the comparison
            return image.copy(190 * scale, 0, 30 * scale, 34 * scale)

        def ink_span(image: QImage) -> tuple[int, int]:
            coords = [
                (x, y)
                for y in range(image.height())
                for x in range(image.width())
                if image.pixelColor(x, y).alpha() > 0
            ]
            xs = [x for x, _ in coords]
            ys = [y for _, y in coords]
            return (max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)

        overview_patch = render_seal_patch("overview")
        done_patch = render_seal_patch("identity")
        next_patch = render_seal_patch("dialogue")
        todo_patch = render_seal_patch("gifts")

        # Overview renders no seal; done, next, and todo render three visually distinct seals
        blank = QImage(30, 34, QImage.Format.Format_ARGB32_Premultiplied)
        blank.fill(Qt.GlobalColor.transparent)
        self.assertEqual(_diff_pixels(overview_patch, blank), 0)
        self.assertGreater(_diff_pixels(done_patch, blank), 30)
        self.assertGreater(_diff_pixels(next_patch, blank), 30)
        self.assertGreater(_diff_pixels(todo_patch, blank), 20)
        self.assertGreater(_diff_pixels(done_patch, next_patch), 20)
        self.assertGreater(_diff_pixels(done_patch, todo_patch), 20)
        self.assertGreater(_diff_pixels(next_patch, todo_patch), 20)

        # At 2x Retina, NavigationDelegate paints seals at identical logical span (exact 2x physical pixels)
        for section_key, patch_1x in (("identity", done_patch), ("dialogue", next_patch), ("gifts", todo_patch)):
            patch_2x = render_seal_patch(section_key, dpr=2.0)
            w1, h1 = ink_span(patch_1x)
            w2, h2 = ink_span(patch_2x)
            self.assertEqual((w2, h2), (w1 * 2, h1 * 2), section_key)

        # Theme / easy-read refresh keeps icons intact and scales sidebar nav row heights
        window.toggle_easy_read(True)
        self.assertFalse(window.sidebar_toggle_button.icon().isNull())
        self.assertFalse(window.designer_toggle_button.icon().isNull())
        self.assertFalse(window.section_jump_button.icon().isNull())
        self.assertEqual(window.navigation.item(0).sizeHint().height(), 38)
        window.toggle_easy_read(False)
        self.assertEqual(window.navigation.item(0).sizeHint().height(), 36)

    def test_long_character_names_elide_breadcrumb_and_sidebar_name_with_tooltips(self):
        from PySide6.QtWidgets import QLabel

        window = self.make_window()
        window.resize(1020, 700)
        window.show()
        self.settle()

        long_name = "Bartholomew Maximillian Featherston of Pelican Town"
        window.open_section("artwork")
        window.identity.fields["name"].setText(long_name)
        window.update_title()
        self.settle()

        # Breadcrumb preserves full text() and tooltip while painting elided prefix + intact section suffix
        expected_full = f"{long_name.upper()}  /  PORTRAITS & SPRITES"
        self.assertEqual(window.breadcrumb.text(), expected_full)
        self.assertEqual(window.breadcrumb.toolTip(), expected_full)
        shown_crumb = window.breadcrumb.displayed_text()
        self.assertTrue(shown_crumb.endswith("  /  PORTRAITS & SPRITES"), shown_crumb)
        self.assertIn("…", shown_crumb)
        self.assertLessEqual(
            window.breadcrumb.fontMetrics().horizontalAdvance(shown_crumb),
            window.breadcrumb.contentsRect().width(),
        )

        # Painted breadcrumb pixels match a reference QLabel displaying the elided prefix + suffix
        ref = QLabel(shown_crumb)
        ref.setTextFormat(Qt.TextFormat.PlainText)
        ref.setObjectName("breadcrumb")
        ref.setAlignment(window.breadcrumb.alignment())
        ref.resize(window.breadcrumb.size())
        self.addCleanup(ref.deleteLater)
        ref.show()
        self.settle()
        self.assertEqual(_diff_pixels(window.breadcrumb.grab().toImage(), ref.grab().toImage()), 0)

        # Ultra-narrow fallback elides cleanly when even the section suffix cannot fit
        narrow = window.breadcrumb.displayed_text(width=60)
        self.assertTrue(narrow.endswith("…"), narrow)
        self.assertLessEqual(window.breadcrumb.fontMetrics().horizontalAdvance(narrow), 60)

        # Sidebar character name preserves exact full text(), sets full tooltip, and elides without overflow
        self.assertEqual(window.sidebar_character_name.text(), long_name)
        self.assertEqual(window.sidebar_character_name.toolTip(), long_name)
        shown_sidebar = window.sidebar_character_name.displayed_text()
        self.assertTrue(shown_sidebar.endswith("…"), shown_sidebar)
        self.assertLessEqual(
            window.sidebar_character_name.fontMetrics().horizontalAdvance(shown_sidebar),
            window.sidebar_character_name.contentsRect().width(),
        )
        self.assertLessEqual(window.character_badge.width(), window.sidebar.width())
        self.assertLessEqual(
            window.sidebar_character_name.geometry().right(),
            window.character_badge.rect().right(),
        )

        # refresh_progress keeps tooltip synchronized with full name
        window.refresh_progress()
        self.assertEqual(window.sidebar_character_name.text(), long_name)
        self.assertEqual(window.sidebar_character_name.toolTip(), long_name)

    def test_breadcrumb_at_1024px_and_keyboard_activation_on_clickable_frames(self):
        window = self.make_window()
        window.resize(1024, 720)
        window.identity.fields["name"].setText("Clara")
        window.update_title()
        window.show()
        self.settle()

        self.assertEqual(window.breadcrumb.displayed_text(), "CLARA  /  OVERVIEW")
        window.open_section("dialogue")
        self.settle()
        self.assertEqual(window.breadcrumb.displayed_text(), "CLARA  /  CONVERSATIONS")

        # Keyboard Enter/Space on character_badge jumps back to overview
        window.character_badge.setFocus()
        self.settle()
        QTest.keyClick(window.character_badge, Qt.Key.Key_Space)
        self.settle()
        self.assertEqual(window.navigation.currentRow(), SECTION_INDEX["overview"])

        # Keyboard Return on brand_header returns to welcome screen
        window.dirty = False
        window.brand_header.setFocus()
        self.settle()
        QTest.keyClick(window.brand_header, Qt.Key.Key_Return)
        self.settle()
        self.assertFalse(window.workspace_active())


if __name__ == "__main__":
    unittest.main()
