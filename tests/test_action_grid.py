"""Interaction contracts for the action gallery, using only generated artwork."""
from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from meetcute.artwork_grid import ArtworkGrid
from meetcute.theme import apply_theme
from meetcute_core.artwork_context import ArtworkClip, build_artwork_context
from meetcute_core.artwork_review import load_review_sheet
from tests.qt_support import QtTestCase


class ActionGridTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "grid.png"
        with Image.new("RGBA", (64, 480)) as image:
            for i in range(60):
                if i == 23:
                    continue
                x, y = (i % 4) * 16, (i // 4) * 32
                image.paste((4 * i, 40, 80, 255), (x, y, x + 16, y + 32))
            image.save(path)
        self.sheet = load_review_sheet(path, "sprite", "Sample")
        context = build_artwork_context(self.sheet)
        self.ctx = replace(
            context, groups={**context.groups, 48: "Wedding", 49: "Wedding", 50: "Wedding", 51: "Sleep"},
            clips=context.clips + (
                ArtworkClip("Drink", (16, 17, 16, 18), (500, 215, 150, 510), action_id="sip"),
                ArtworkClip("Drink", (17, 18, 35, 17), (300,) * 4, action_id="gulp"),
                ArtworkClip("Fishing", (40, 42), (500, 500), action_id="rod", span=2),
                ArtworkClip("Vanity", tuple(range(52, 60)), (250,) * 8, action_id="vanity"),
                ArtworkClip("Very long action name " * 8, (3, 4, 5), (120,) * 3, action_id="extra"),
            ))
        self.grid = g = ArtworkGrid()
        self.addCleanup(g.deleteLater)
        self.addCleanup(g.close)
        g.resize(520, 490)
        pixmap = QPixmap()
        pixmap.loadFromData(self.sheet.png, "PNG")
        g.setup(self.sheet, self.ctx, pixmap, 0)
        g.selected.connect(g.select)
        g.show()
        self.app.processEvents()

    def click(self, box, mods=Qt.KeyboardModifier.NoModifier):
        g = self.grid
        g.verticalScrollBar().setValue(box.center().y() - g.viewport().height() // 2)
        point = box.center() - QPoint(g.horizontalScrollBar().value(), g.verticalScrollBar().value())
        self.assertTrue(g.viewport().rect().contains(point))
        QTest.mouseClick(g.viewport(), Qt.MouseButton.LeftButton, mods, pos=point)

    def test_one_header_per_action_through_zoom_and_resizing(self):
        g = self.grid
        g.auto_gallery_zoom = False
        for width in (320, 480, 720, 1000):
            for zoom in (2, 3, 5):
                with (self.subTest(width=width, zoom=zoom),
                      patch("meetcute.skin.easy_read_enabled", return_value=(zoom == 5))):
                    g.gallery_zoom = zoom
                    g.resize(width, 475)
                    self.app.processEvents()
                    g.reflow()
                    labels = [c.name for c in g.captions]
                    self.assertIn("Wedding", labels)
                    self.assertIn("Sleep", labels)
                    self.assertEqual(labels.count("Vanity"), 1)
                    self.assertEqual([k for _, k, _ in g.players].count("vanity"), 1)
                    self.assertEqual([k for _, k in g.reviewers].count("vanity"), 1)
                    self.assertEqual(set(g.rects), set(range(60)))
                    self.assertEqual(g.horizontalScrollBar().maximum(), 0)
                    boxes = [c.rect for c in g.captions]
                    boxes += [box for box, *_ in g.players + g.reviewers]
                    boxes += [tile.rect for tile in g._tiles]
                    for index, box in enumerate(boxes):
                        self.assertGreaterEqual(box.left(), 0)
                        self.assertLess(box.right(), g.viewport().width())
                        self.assertFalse(any(box.intersects(other) for other in boxes[:index]))
                    g.action_id = "vanity"
                    g.reveal(59, center=True)
                    self.assertTrue(g.viewport().rect().contains(g.frame_rect(59)))
                    self.assertFalse(g.grab().isNull())

    def test_same_name_shared_cell_preserves_the_clicked_action(self):
        g = self.grid
        plays, reviews, picks = [], [], []
        g.play.connect(plays.append)
        g.review.connect(reviews.append)
        g.selected.connect(lambda i: picks.append((i, g.action_id)))
        self.assertEqual([c.name for c in g.captions if c.name.startswith("Drink")],
                         ["Drink · 1", "Drink · 2"])
        self.assertNotEqual(g.occurrences["sip", 17], g.occurrences["gulp", 17])
        for key in ("gulp", "sip"):
            box = g.occurrences[key, 17]
            self.click(box)
            self.assertEqual(picks[-1], (17, key))
            self.assertEqual(g.frame_rect(17), box.translated(0, -g.verticalScrollBar().value()))
            self.click(next(b for b, k, _ in g.players if k == key))
            self.click(next(b for b, k in g.reviewers if k == key))
            self.assertEqual(plays[-1], key)
            self.assertEqual(reviews[-1], key)
        QTest.keyClick(g, Qt.Key.Key_Right)
        self.assertEqual(picks[-1], (18, "sip"))
        QTest.keyClick(g, Qt.Key.Key_R, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(reviews, ["gulp", "sip", "sip"])
        g.allow_review = False
        self.assertFalse(g.reviewers)

    def test_filter_includes_both_halves_but_counts_only_matching_cells(self):
        g = self.grid
        g.filter_indices = {41}
        g.reflow()
        self.assertEqual(list(g.rects), [41])
        self.assertEqual(g.occurrences["rod", 40], g.occurrences["rod", 41])
        self.assertEqual(g.occurrences["rod", 42], g.occurrences["rod", 43])
        self.assertEqual(g.rows, [[41]])
        self.click(g.occurrences["rod", 41])
        self.assertEqual((g.selected_index, g.action_id), (41, "rod"))
        # Both colors are painted with no seam or artificial background.
        image = g.viewport().grab().toImage()
        p = g.frame_rect(41).center()
        for delta, i in ((-10, 40), (10, 41)):
            self.assertEqual(image.pixelColor(p.x() + delta, p.y()).red(), i * 4)
        g.sheet_view = True
        g.reflow()
        self.assertEqual(g.frame_rect(40).right() + 1, g.frame_rect(41).left())
        self.assertEqual(len(g.rects), 60)
        g.reveal(41)
        self.assertFalse(g.grab().isNull())

    def test_scoped_review_keeps_context_without_other_shared_actions(self):
        g = self.grid
        g.action_scope = "gulp"
        g.filter_indices = {17}
        g.reflow()
        self.assertEqual(list(g.rects), [17])
        self.assertEqual(set(g.occurrences), {("gulp", i) for i in (17, 18, 35)})
        self.assertEqual([k for _, k, _ in g.players], ["gulp"])

    def test_collapsed_section_expands_on_jump_to_shared_pose_or_empty_slot(self):
        g = self.grid
        self.assertIn("Empty slots", g.collapsed)
        self.assertIn(23, g.rects)
        self.click(g.sections["Activities"])
        self.assertNotIn(("extra", 4), g.occurrences)
        self.assertEqual(len(g.rects), 60)
        g.action_id = "extra"
        g.select(4, scroll=False)
        self.assertIn(("extra", 4), g.occurrences)
        self.assertTrue(g.viewport().rect().contains(g.frame_rect(4)))
        g.action_id = self.ctx.by_cell[23][0].id
        g.reveal(23)
        self.assertNotIn("Empty slots", g.collapsed)
        self.assertTrue(g.viewport().rect().contains(g.frame_rect(23)))

    def test_pick_multiple_joined_and_nonadjacent_poses(self):
        g = self.grid
        picks = []
        g.picks_changed.connect(lambda: picks.append(set(g.picked)))
        ctrl, shift = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
        self.click(g.occurrences["rod", 40], ctrl)
        self.assertEqual(picks[-1], {40, 41})
        self.click(g.occurrences["rod", 42], shift)
        self.assertEqual(picks[-1], {40, 41, 42, 43})
        self.click(g.occurrences["sip", 17], ctrl)
        self.assertEqual(picks[-1], {17, 40, 41, 42, 43})
        self.click(g.occurrences["gulp", 17], ctrl)
        self.assertEqual(picks[-1], {40, 41, 42, 43})
        QTest.keyClick(g, Qt.Key.Key_Escape)
        self.assertEqual(picks[-1], set())
        g.pick_mode = True
        QTest.keyClick(g, Qt.Key.Key_Space)
        self.assertEqual(picks[-1], {17})
        self.click(g.occurrences["gulp", 35])
        self.assertEqual(picks[-1], {17, 35})

    def test_keyboard_navigation_to_folded_scene_and_back_to_source(self):
        from meetcute_core.sprite_actions import SpriteAction
        g = self.grid
        scene = SpriteAction("scene", "A visit", "Events", ((5,), (16,)))
        ctx = replace(self.ctx, reference_actions=(scene,))
        g.setup(self.sheet, ctx, g.pixmap, 0)
        self.assertIn("Events", g.collapsed)
        self.assertNotIn(("scene", 5), g.occurrences)
        ctrl = Qt.KeyboardModifier.ControlModifier
        for _ in range(3):
            QTest.keyClick(g, Qt.Key.Key_Down, ctrl)
        self.assertEqual((g.action_id, g.selected_index), ("scene", 5))
        self.assertNotIn("Events", g.collapsed)
        self.assertTrue(g.viewport().rect().contains(g.frame_rect(5)))
        g.sheet_view = True
        g.reflow()
        g.reveal(5)
        self.click(g.rects[5])
        self.assertEqual(g.action_id, "scene")
        g.sheet_view = False
        g.reflow()
        QTest.keyClick(g, Qt.Key.Key_Left, ctrl)
        self.assertIn("Events", g.collapsed)
        QTest.keyClick(g, Qt.Key.Key_Right, ctrl)
        self.assertNotIn("Events", g.collapsed)

    def test_unassigned_filter_does_not_show_unrelated_neighbors(self):
        g = self.grid
        g.filter_indices = {24}
        g.reflow()
        self.assertEqual([t.cells for t in g._tiles], [(24,)])
        self.assertEqual(g.rows, [[24]])
