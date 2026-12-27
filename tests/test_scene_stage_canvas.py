"""Local scene art stays read-only while placement keeps exact game tiles."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from copy import deepcopy

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from meetcute.skin import COLORS
from meetcute.stage_canvas import StageCanvas
from tests.qt_support import QtTestCase


def sheet(colors=("#ee3344", "#33aa55", "#4466ee", "#ddbb33"), factor=1):
    image = QImage(int(64 * factor), int(128 * factor), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    for row, color in enumerate(colors):
        painter.fillRect(0, int(row * 32 * factor), int(16 * factor), int(32 * factor), QColor(color))
    painter.end()
    return image


class SceneStageCanvasTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.canvas = StageCanvas()
        self.canvas.resize(700, 410)
        self.actors = [dict(id="npc", name="$npc", x=10, y=10, facing=2),
                       dict(id="farmer", name="farmer", x=12, y=10, facing=3)]
        self.canvas.load(self.actors, {"$npc": "Rowan", "farmer": "Farmer"}, fit=True)
        self.canvas.show()
        self.app.processEvents()

    def tearDown(self):
        self.canvas.close()
        self.canvas.deleteLater()
        self.app.processEvents()

    def test_facing_uses_the_standard_idle_row_at_original_and_enlarged_resolution(self):
        for factor in (1, 1.5, 2):
            with self.subTest(factor=factor):
                self.canvas.set_scene_preview(sprites={"$npc": sheet(factor=factor)})
                for facing, expected in ((0, "#4466ee"), (1, "#33aa55"), (2, "#ee3344"), (3, "#ddbb33")):
                    actor = {**self.actors[0], "facing": facing}
                    frame = self.canvas.sprite_frame(actor)
                    self.assertEqual((frame.width(), frame.height()), (16 * factor, 32 * factor))
                    self.assertEqual(frame.pixelColor(2, 2).name(), expected)

    def test_preview_and_enlarged_copy_never_mutate_source_art_or_cast(self):
        background = QImage(320, 240, QImage.Format.Format_ARGB32_Premultiplied)
        background.fill(QColor("#223344"))
        sprites = {"$npc": sheet()}
        foreground = background.copy()
        foreground.fill(QColor("#667788"))
        original = deepcopy(self.actors)
        self.canvas.set_scene_preview(background, (20, 15), sprites, "A supplied garden", "Local art", "male", "garden-v1", foreground)
        self.canvas.set_grid_visible(True)
        self.canvas.set_zoom(1.5)
        other = StageCanvas()
        try:
            other.load(self.actors)
            other.copy_preview_from(self.canvas)
            self.assertEqual(other.map_size, (20, 15))
            self.assertEqual(other.bounds, self.canvas.bounds)
            self.assertEqual(other.zoom_factor, 1.5)
            self.assertEqual(other.farmer_gender, "male")
            self.assertTrue(other.grid_visible)
            self.assertEqual(other.source_note, "Local art")
            foreground.fill(QColor("#ffffff"))
            self.assertEqual(other.foreground.pixelColor(0, 0).name(), "#667788")
            self.canvas.foreground.fill(QColor("#000000"))
            self.assertEqual(other.foreground.pixelColor(0, 0).name(), "#667788")
            background.fill(QColor("#000000"))
            sprites["$npc"].fill(QColor("#ffffff"))
            self.assertEqual(self.canvas.background.pixelColor(0, 0).name(), "#223344")
            self.canvas.background.fill(QColor("#123456"))
            self.assertEqual(other.background.pixelColor(0, 0).name(), "#223344")
            self.assertEqual(other.sprite_frame(self.actors[0]).pixelColor(2, 2).name(), "#ee3344")
            self.assertEqual(self.actors, original)
        finally:
            other.deleteLater()

    def test_missing_assets_are_explicit_and_never_invent_people_or_scenery(self):
        self.assertFalse(self.canvas.grid_visible)
        self.assertIn("map unavailable", self.canvas.preview_note)
        self.assertTrue(self.canvas.background.isNull())
        self.assertTrue(self.canvas.foreground.isNull())
        self.assertTrue(self.canvas.sprite_frame(self.actors[0]).isNull())
        self.assertTrue(self.canvas.sprite_frame(self.actors[1]).isNull())
        before = deepcopy(self.canvas.actors)
        self.canvas.set_scene_preview(farmer_gender="male")
        self.assertTrue(self.canvas.sprite_frame(self.actors[1]).isNull())
        self.assertEqual(self.canvas.actors, before)
        rendered = self.canvas.grab().toImage()
        self.assertEqual(rendered.pixelColor(10, 120).name(), COLORS["canvas_bg"])
        self.assertEqual(rendered.pixelColor(620, 330).name(), COLORS["canvas_bg"])
        self.assertEqual(self.canvas.actor_at(self.canvas.marker_rect(0).center()), 0)
        self.assertIn("named position markers", self.canvas.accessibleDescription())

    def test_invalid_sprite_sheet_uses_a_named_marker(self):
        for width, height in ((65, 128), (64, 127), (3, 6)):
            with self.subTest(size=(width, height)):
                invalid = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
                invalid.fill(QColor("#ff0000"))
                self.canvas.set_scene_preview(sprites={"$npc": invalid})
                self.assertTrue(self.canvas.sprite_frame(self.actors[0]).isNull())
                self.assertEqual(self.canvas.actor_at(self.canvas.marker_rect(0).center()), 0)

    def test_camera_uses_full_width_and_zoom_preserves_tile_coordinates(self):
        before = deepcopy(self.canvas.actors)
        for width in (460, 1000):
            self.canvas.resize(width, 410)
            for zoom in (0.5, 1, 2):
                self.canvas.set_zoom(zoom)
                left, top, scale, ox, oy = self.canvas.geometry_grid()
                self.assertEqual(ox, 0)
                self.assertEqual(self.canvas.scene_rect().width(), width)
                for actor in self.actors:
                    point = self.canvas.tile_point(actor["x"], actor["y"])
                    self.assertEqual(self.canvas.tile_at(point), (actor["x"], actor["y"]))
                    target = self.canvas.actor_rect(self.actors.index(actor))
                    self.assertAlmostEqual(target.bottom(), point.y() + scale / 2)
        self.canvas.fit()
        self.assertEqual(self.canvas.zoom_factor, 1)
        self.assertEqual(self.canvas.actors, before)
        self.assertIsNone(self.canvas.tile_at(QPointF(20, 10)))

    def test_clicking_a_sprite_head_selects_its_actor_without_relocating_it(self):
        self.canvas.set_scene_preview(sprites={"$npc": sheet(), "farmer": sheet()})
        selected, moved = [], []
        self.canvas.actorSelected.connect(selected.append)
        self.canvas.actorMoved.connect(lambda *args: moved.append(args))
        self.canvas.select_actor(1)
        body = self.canvas.actor_rect(0)
        head = QPointF(body.center().x(), body.top() + body.height() * .2)
        self.assertNotEqual(self.canvas.tile_at(head), (10, 10))
        QTest.mouseClick(self.canvas, Qt.MouseButton.LeftButton, pos=head.toPoint())
        self.assertEqual(selected, [0])
        self.assertEqual(moved, [])
        self.assertEqual(self.canvas.actors, self.actors)

    def test_sprite_body_drag_preserves_grab_offset_and_emits_one_gesture(self):
        self.canvas.set_scene_preview(sprites={"$npc": sheet(), "farmer": sheet()})
        phases, moved = [], []
        self.canvas.gestureStarted.connect(lambda: phases.append("start"))
        self.canvas.gestureFinished.connect(lambda: phases.append("finish"))
        self.canvas.actorMoved.connect(lambda *args: moved.append(args))
        body = self.canvas.actor_rect(0)
        start = QPointF(body.center().x(), body.top() + 5).toPoint()
        scale = self.canvas.geometry_grid()[2]
        end = QPointF(start) + QPointF(scale * 2, scale)
        QTest.mousePress(self.canvas, Qt.MouseButton.LeftButton, pos=start)
        move = QMouseEvent(QEvent.Type.MouseMove, end, end, Qt.MouseButton.NoButton,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.canvas, move)
        QTest.mouseRelease(self.canvas, Qt.MouseButton.LeftButton, pos=end.toPoint())
        self.assertEqual((self.canvas.actors[0]["x"], self.canvas.actors[0]["y"]), (12, 11))
        self.assertEqual(moved, [(0, 12, 11)])
        self.assertEqual(phases, ["start", "finish"])
        QTest.keyClick(self.canvas, Qt.Key.Key_Left)
        self.assertEqual(self.canvas.actors[0]["x"], 11)

    def test_foreground_actor_is_painted_and_hit_tested_after_the_actor_behind(self):
        actors = [dict(name="front", x=10, y=11, facing=2), dict(name="back", x=10, y=10, facing=2)]
        self.canvas.load(actors, fit=True)
        self.canvas.set_scene_preview(sprites={"front": sheet(("#33aa55",) * 4), "back": sheet(("#4466ee",) * 4)})
        self.assertEqual(self.canvas.paint_order(), [1, 0])
        overlap = self.canvas.actor_rect(0).intersected(self.canvas.actor_rect(1)).center()
        self.assertEqual(self.canvas.actor_at(overlap), 0)
        rendered = self.canvas.grab().toImage()
        self.assertEqual(rendered.pixelColor(overlap.toPoint()).name(), "#33aa55")

    def test_missing_art_marker_is_hit_tested_above_overlapping_real_art(self):
        actors = [dict(name="missing", x=10, y=10, facing=2), dict(name="real", x=10, y=11, facing=2)]
        self.canvas.load(actors, {"missing": "Missing artwork"}, fit=True)
        self.canvas.set_scene_preview(sprites={"real": sheet()})
        position = self.canvas.tile_point(10, 10)
        self.assertTrue(self.canvas.actor_rect(1).contains(position))
        self.assertEqual(self.canvas.actor_at(position), 0)

    def test_local_map_renders_at_its_real_coordinates(self):
        background = QImage(512, 512, QImage.Format.Format_ARGB32_Premultiplied)
        background.fill(QColor("#123456"))
        before = deepcopy(self.canvas.actors)
        self.canvas.set_scene_preview(background, (32, 32), location_label="Forest", source_note="Private local map")
        self.assertIn("Forest", self.canvas.preview_note)
        self.assertNotIn("preview backdrop", self.canvas.preview_note)
        rendered = self.canvas.grab().toImage()
        point = self.canvas.tile_point(8, 8)
        self.assertEqual(rendered.pixelColor(point.toPoint()).name(), "#123456")
        self.assertEqual(self.canvas.actors, before)

    def test_fit_map_reveals_a_small_location_even_when_the_cast_is_elsewhere(self):
        actors = [dict(name="$npc", x=32, y=62, facing=2), dict(name="farmer", x=34, y=62, facing=3)]
        self.canvas.load(actors, fit=True)
        background = QImage(128, 96, QImage.Format.Format_ARGB32_Premultiplied)
        background.fill(QColor("#456789"))
        self.canvas.set_scene_preview(background, (8, 6), location_label="A small room")
        self.canvas.set_zoom(3)
        moved = []
        self.canvas.actorMoved.connect(lambda *args: moved.append(args))
        self.assertFalse(self.canvas.scene_rect().contains(self.canvas.tile_point(0, 0)))
        self.canvas.fit_map()
        self.assertEqual(self.canvas.bounds, (0, 0, 8, 6))
        self.assertEqual(self.canvas.zoom_factor, 1)
        for tile in ((0, 0), (7, 0), (0, 5), (7, 5)):
            point = self.canvas.tile_point(*tile)
            self.assertTrue(self.canvas.scene_rect().contains(point))
            self.assertEqual(self.canvas.tile_at(point), tile)
        self.assertEqual(self.canvas.actors, actors)
        self.assertEqual(moved, [])
        self.canvas.fit()
        self.assertTrue(self.canvas.scene_rect().contains(self.canvas.tile_point(32, 62)))

    def test_fit_map_without_geometry_frames_actors_instead_of_inventing_a_map(self):
        before = deepcopy(self.canvas.actors)
        fitted = self.canvas.bounds
        self.canvas.pan_by(QPointF(200, 300))
        self.canvas.set_zoom(2)
        self.canvas.fit_map()
        self.assertEqual(self.canvas.bounds, fitted)
        self.assertEqual(self.canvas.actors, before)
        self.assertTrue(self.canvas.background.isNull())
        self.assertEqual(self.canvas.zoom_factor, 1)
        self.canvas.set_scene_preview(map_size=(8, 6))
        self.canvas.fit_map()
        self.assertEqual(self.canvas.bounds, (0, 0, 8, 6))
        self.assertTrue(self.canvas.background.isNull())

    def test_pointer_anchored_wheel_zoom_changes_only_the_view(self):
        before = deepcopy(self.canvas.actors)
        edits, views = [], []
        self.canvas.actorMoved.connect(lambda *args: edits.append(args))
        self.canvas.gestureStarted.connect(lambda: edits.append("start"))
        self.canvas.viewChanged.connect(lambda: views.append(self.canvas.zoom_factor))
        position = QPointF(450, 120)
        world_before = self.canvas.world_at(position)
        wheel = QWheelEvent(position, position, QPoint(), QPoint(0, 120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(self.canvas, wheel)
        world_after = self.canvas.world_at(position)
        self.assertAlmostEqual(world_before.x(), world_after.x())
        self.assertAlmostEqual(world_before.y(), world_after.y())
        self.assertAlmostEqual(self.canvas.zoom_factor, 1.2)
        self.assertEqual(self.canvas.actors, before)
        self.assertEqual(edits, [])
        self.assertEqual(len(views), 1)

    def test_middle_and_space_drag_pan_without_actor_or_history_changes(self):
        original = deepcopy(self.canvas.actors)
        edits = []
        self.canvas.actorMoved.connect(lambda *args: edits.append(args))
        self.canvas.gestureStarted.connect(lambda: edits.append("start"))
        self.canvas.gestureFinished.connect(lambda: edits.append("finish"))
        for use_space in (False, True):
            with self.subTest(space=use_space):
                self.canvas.fit()
                before = self.canvas.tile_point(10, 10)
                start, end = QPointF(300, 190), QPointF(364, 222)
                button = Qt.MouseButton.LeftButton if use_space else Qt.MouseButton.MiddleButton
                if use_space:
                    QTest.keyPress(self.canvas, Qt.Key.Key_Space)
                QTest.mousePress(self.canvas, button, pos=start.toPoint())
                self.assertTrue(self.canvas.panning)
                move = QMouseEvent(QEvent.Type.MouseMove, end, end, Qt.MouseButton.NoButton,
                                   button, Qt.KeyboardModifier.NoModifier)
                QApplication.sendEvent(self.canvas, move)
                QTest.mouseRelease(self.canvas, button, pos=end.toPoint())
                if use_space:
                    QTest.keyRelease(self.canvas, Qt.Key.Key_Space)
                after = self.canvas.tile_point(10, 10)
                self.assertEqual(after - before, end - start)
                self.assertFalse(self.canvas.panning)
                self.assertFalse(self.canvas.dragging)
                self.assertEqual(self.canvas.actors, original)
                self.assertEqual(edits, [])

    def test_focus_loss_clears_pan_mode(self):
        QTest.keyPress(self.canvas, Qt.Key.Key_Space)
        QTest.mousePress(self.canvas, Qt.MouseButton.LeftButton, pos=QPoint(300, 190))
        QApplication.sendEvent(self.canvas, QEvent(QEvent.Type.FocusOut))
        self.assertFalse(self.canvas.panning)
        self.assertFalse(self.canvas._space_pressed)
        self.assertEqual(self.canvas.cursor().shape(), Qt.CursorShape.ArrowCursor)

    def test_foreground_map_layer_occludes_art_but_keeps_cast_editable(self):
        background = QImage(320, 320, QImage.Format.Format_ARGB32_Premultiplied)
        background.fill(QColor("#123456"))
        foreground = background.copy()
        foreground.fill(Qt.GlobalColor.transparent)
        painter = QPainter(foreground)

        painter.fillRect(10 * 16, 9 * 16, 16, 16, QColor("#765432"))
        painter.end()
        self.canvas.set_scene_preview(background, (20, 20), {"$npc": sheet()}, foreground=foreground)
        self.canvas.set_facing_markers(False)
        head = self.canvas.tile_point(10, 9)
        foot = self.canvas.tile_point(10, 10)
        rendered = self.canvas.grab().toImage()
        self.assertEqual(rendered.pixelColor(head.toPoint()).name(), "#765432")
        self.assertEqual(rendered.pixelColor(foot.toPoint()).name(), "#ee3344")
        self.assertEqual(self.canvas.actor_at(head), 0)

    def test_expanded_canvas_keeps_readable_native_pixel_scale(self):
        self.canvas.resize(2400, 1600)
        self.canvas.fit()
        self.assertEqual(self.canvas.geometry_grid()[2], 64)
        self.assertEqual(self.canvas.height(), 1600)
        self.assertEqual(self.canvas.scene_rect().width(), 2400)

    def test_default_cast_framing_shows_context_and_survives_compact_resize(self):
        self.canvas.set_scene_preview(sprites={"$npc": sheet(), "farmer": sheet()})
        self.canvas.set_header_visible(False)
        self.canvas.resize(639, 588)
        self.canvas.fit()
        self.assertGreaterEqual(self.canvas.bounds[2], 18)
        self.assertGreaterEqual(self.canvas.bounds[3], 14)
        self.assertEqual(self.canvas.geometry_grid()[2], 32)
        self.canvas.setMinimumHeight(0)
        self.canvas.resize(480, 150)
        for index in range(len(self.actors)):
            self.assertTrue(self.canvas.scene_rect().contains(self.canvas.actor_rect(index)))
        self.assertEqual(self.canvas.actors, self.actors)

    def test_missing_art_names_remain_separate_at_overview_scale(self):
        self.canvas.resize(480, 300)
        first, second = self.canvas.marker_rect(0), self.canvas.marker_rect(1)
        self.assertFalse(first.intersects(second))
        for index in (0, 1):
            self.assertEqual(self.canvas.actor_at(self.canvas.marker_rect(index).center()), index)
            actor = self.actors[index]
            self.assertEqual(self.canvas.actor_at(self.canvas.tile_point(actor["x"], actor["y"])), index)

    def test_map_clamping_edge_drag_keyerror_guard_and_camera_guide(self):
        background = QImage(128, 96, QImage.Format.Format_ARGB32_Premultiplied)
        background.fill(QColor("#335577"))
        self.canvas.set_scene_preview(background, (8, 6), {"$npc": sheet(), "farmer": sheet()}, "Small room")
        self.canvas.load([dict(id="npc", name="$npc", x=2, y=2, facing=2)], {"$npc": "Rowan"}, fit=True)
        self.canvas.fit_map()
        # Moving past map bounds clamps inside (0..7, 0..5).
        self.canvas.move_selected(20, 14)
        self.assertEqual((self.canvas.actors[0]["x"], self.canvas.actors[0]["y"]), (7, 5))
        # Clicking in the void margin outside map_size clamps instead of placing in void.
        outside = self.canvas.tile_point(12, 9)
        if self.canvas.scene_rect().contains(outside):
            self.assertEqual(self.canvas.tile_at(outside), (7, 5))
        # Edge drag with _drag_offset pushing anchor past scene_rect() continues moving cleanly.
        self.canvas.move_selected(3, 3)
        body = self.canvas.actor_rect(0)
        head = QPointF(body.center().x(), body.top() + 2).toPoint()
        QTest.mousePress(self.canvas, Qt.MouseButton.LeftButton, pos=head)
        bottom_edge = QPointF(self.canvas.tile_point(6, 5).x(), self.canvas.scene_rect().bottom() - 2)
        move = QMouseEvent(QEvent.Type.MouseMove, bottom_edge, bottom_edge, Qt.MouseButton.NoButton,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.canvas, move)
        QTest.mouseRelease(self.canvas, Qt.MouseButton.LeftButton, pos=bottom_edge.toPoint())
        self.assertGreater(self.canvas.actors[0]["y"], 3)
        self.assertLessEqual(self.canvas.actors[0]["y"], 5)
        # Missing x/y keys on an actor never raise KeyError on arrow key press.
        self.canvas.load([dict(id="bare", name="$npc", facing=2)], {"$npc": "Rowan"})
        QTest.keyClick(self.canvas, Qt.Key.Key_Right)
        self.assertEqual((self.canvas.actors[0]["x"], self.canvas.actors[0]["y"]), (1, 0))
        # Camera viewport guide copies cleanly and paints without error.
        self.canvas.set_camera_guide_visible(True)
        self.canvas.grab()
        other = StageCanvas()
        try:
            other.copy_preview_from(self.canvas)
            self.assertTrue(other.camera_guide_visible)
        finally:
            other.deleteLater()

    def test_route_map_panel_stale_title_bed_and_route_polish(self):
        from PIL import Image
        from meetcute.route_map import RouteMapPanel

        panel = RouteMapPanel()
        self.addCleanup(panel.deleteLater)
        panel.resize(700, 420)
        panel.show()

        def source(location):
            size = (120, 110) if location == "Town" else (12, 10)
            label_text = "Pelican Town" if location == "Town" else "Stardrop Saloon"
            return lambda: {
                "image": Image.new("RGBA", (size[0] * 16, size[1] * 16), (90, 130, 90, 255)),
                "foreground": None, "map_size": size, "label": label_text, "note": "Game map",
            }

        panel.set_map_source(source)
        stops = [
            {"time": "600", "location": "Town", "x": 32, "y": 62, "facing": "right"},
            {"time": "900", "location": "Town", "x": 32, "y": 62, "facing": "left"},
            {"time": "1200", "location": "Saloon", "x": 4, "y": 5, "facing": "up"},
            {"time": "1800", "location": "Town", "x": 40, "y": 64, "facing": "down"},
            {"time": "2200", "location": "bed", "x": 0, "y": 0, "facing": "down"},
        ]
        panel.show_route(stops, 0)
        self.wait_until(lambda: not panel.loading)
        self.assertEqual(panel.place_label.text(), "Pelican Town")
        # Large map (120x110) auto-zooms to stops at readable scale instead of shrinking to ~3px.
        self.assertGreaterEqual(panel.canvas.geometry_grid()[2], 10.0)
        # Only consecutive rows (0 -> 1) form a leg, NOT non-consecutive (1 -> 3 via Saloon).
        self.assertEqual(panel.canvas.consecutive_legs(), [(0, 1)])
        # Stacked stops at (32, 62) have non-overlapping badges.
        badges = panel.canvas.badge_rects()
        self.assertFalse(badges[0].intersects(badges[1]))
        # Active facing button is checked.
        self.assertTrue(panel.facing_buttons["right"].isChecked())
        self.assertFalse(panel.facing_buttons["left"].isChecked())
        # Clearing selection clears _location, background, note, and resets title; reselecting Town restores title!
        panel.show_route([], None)
        self.assertEqual(panel.place_label.text(), "Choose a stop")
        self.assertTrue(panel.canvas.background.isNull())
        self.assertEqual(panel.note.text(), "")
        panel.show_route(stops, 0)
        self.wait_until(lambda: not panel.loading)
        self.assertEqual(panel.place_label.text(), "Pelican Town")
        # Bed location shows friendly note instead of missing-map error.
        panel.show_route(stops, 4)
        self.assertFalse(panel.loading)
        self.assertEqual(panel.place_label.text(), "Bed")
        self.assertEqual(panel.note.text(), "Returns to their farmhouse bed at night.")
        # Zoom and fit controls work cleanly.
        panel.show_route(stops, 0)
        self.wait_until(lambda: not panel.loading)
        zoom_before = panel.canvas.zoom_factor
        panel.zoom_in_button.click()
        self.assertGreater(panel.canvas.zoom_factor, zoom_before)
        panel.zoom_out_button.click()
        self.assertAlmostEqual(panel.canvas.zoom_factor, zoom_before, places=2)
        panel.canvas.grab()

    def test_pickers_typed_match_custom_preservation_and_clock_snapping(self):
        from meetcute.actor_picker import ActorSelector
        from meetcute.location_picker import MapSelector
        from meetcute.schedule_time import EventTime

        selector = MapSelector("Town")
        self.addCleanup(selector.deleteLater)
        selector.show()
        self.app.processEvents()
        # Typed case-insensitive match commits on Return and editingFinished.
        selector.combo.lineEdit().selectAll()
        QTest.keyClicks(selector.combo.lineEdit(), "saloon")
        QTest.keyClick(selector.combo.lineEdit(), Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(selector.value(), "Saloon")
        selector.combo.lineEdit().selectAll()
        QTest.keyClicks(selector.combo.lineEdit(), "pelican town")
        selector.combo.lineEdit().editingFinished.emit()
        self.app.processEvents()
        self.assertEqual(selector.value(), "Town")
        # Selecting Custom / mod location updates value to the custom input cleanly.
        selector.combo.setCurrentIndex(selector.custom_index)
        self.assertEqual(selector.value(), "")
        selector.custom.setText("Author.Mod_Hut")
        self.assertEqual(selector.value(), "Author.Mod_Hut")
        # ActorSelector with cast_only=True guards index < 0 safely and points tooltip at the Cast tab.
        actor = ActorSelector(cast_only=True)
        self.addCleanup(actor.deleteLater)
        self.assertEqual(actor.custom_index, -1)
        self.assertIn("the Cast tab", actor.combo.toolTip())
        self.assertNotIn("Set the stage", actor.combo.toolTip())
        actor.combo.setCurrentIndex(-1)
        self.assertTrue(actor.custom.isHidden())
        # EventTime snaps loaded non-10-minute values cleanly.
        clock = EventTime()
        self.addCleanup(clock.deleteLater)
        for initial, steps, expected in ((615, 1, 620), (615, -1, 610), (655, 1, 700), (655, -1, 650)):
            clock.setValue(initial)
            clock.stepBy(steps)
            self.assertEqual(clock.value(), expected)

    def test_zoomed_out_grid_snaps_to_world_stride_multiples_across_pan(self):
        self.canvas.set_grid_visible(True)
        self.canvas.set_camera_guide_visible(True)
        self.canvas.set_zoom(0.25)
        left, _top, scale, ox, _oy = self.canvas.geometry_grid()
        stride = max(1, int(-(-(10 / scale) // 1)))
        self.assertGreater(stride, 1)
        # Render before and after panning by 1 tile; grid lines stay locked to stride multiples in world space.
        probe_y = int(self.canvas.scene_rect().bottom() - 8)
        bg = QColor(COLORS["canvas_bg"]).rgb()

        def grid_world_columns():
            img = self.canvas.grab().toImage()
            l_now, _t_now, s_now, ox_now, _oy_now = self.canvas.geometry_grid()
            cols = set()
            for px in range(int(ox_now) + 2, img.width() - 2):
                if img.pixel(px, probe_y) != bg:
                    world_x = (px - ox_now) / s_now + l_now
                    cols.add(round(world_x))
            return cols

        cols_before = grid_world_columns()
        self.assertTrue(cols_before)
        self.assertTrue(all(col % stride == 0 for col in cols_before), f"Unsnapped columns: {cols_before}, stride={stride}")
        self.canvas.pan_by(QPointF(scale, 0))
        cols_after = grid_world_columns()
        self.assertTrue(cols_after)
        self.assertTrue(all(col % stride == 0 for col in cols_after), f"Unsnapped after pan: {cols_after}, stride={stride}")

    def test_unfocused_empty_tile_click_focuses_without_teleporting_actor_and_clears_space_pan(self):
        from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QWidget
        host = QWidget()
        self.addCleanup(host.deleteLater)
        layout = QHBoxLayout(host)
        edit = QLineEdit()
        canvas = StageCanvas()
        canvas.load(self.actors, {"$npc": "Rowan", "farmer": "Farmer"}, fit=True)
        layout.addWidget(edit)
        layout.addWidget(canvas)
        host.resize(900, 420)
        host.show()
        edit.setFocus()
        self.app.processEvents()
        self.assertFalse(canvas.hasFocus())
        moved = []
        canvas.actorMoved.connect(lambda *args: moved.append(args))
        empty_tile = canvas.tile_point(4, 4).toPoint()
        self.assertIsNone(canvas.actor_at(QPointF(empty_tile)))
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=empty_tile)
        self.app.processEvents()
        self.assertTrue(canvas.hasFocus())
        self.assertEqual(moved, [])
        self.assertEqual((canvas.actors[0]["x"], canvas.actors[0]["y"]), (10, 10))
        # Second click while already focused DOES move the selected actor.
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=empty_tile)
        self.app.processEvents()
        self.assertEqual((canvas.actors[0]["x"], canvas.actors[0]["y"]), (4, 4))
        # Space pan clears cleanly on WindowDeactivate.
        QTest.keyPress(canvas, Qt.Key.Key_Space)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=empty_tile)
        self.assertTrue(canvas.panning)
        QApplication.sendEvent(canvas, QEvent(QEvent.Type.WindowDeactivate))
        self.assertFalse(canvas.panning)
        self.assertFalse(canvas._space_pressed)
        host.close()

    def test_empty_cast_renders_centered_empty_state_panel_and_default_staging_badges_never_overlap(self):
        self.canvas.load([], {}, fit=True)
        panel = self.canvas.empty_state_rect()
        self.assertFalse(panel.isEmpty())
        self.assertTrue(self.canvas.scene_rect().contains(panel))
        self.assertAlmostEqual(panel.center().x(), self.canvas.scene_rect().center().x(), delta=1.0)
        self.canvas.grab()
        # Default initial staging: NPC at (32, 62) facing down, Farmer at (32, 64) facing up.
        default_cast = [
            dict(id="npc", name="$npc", x=32, y=62, facing=2),
            dict(id="farmer", name="farmer", x=32, y=64, facing=0),
        ]
        self.canvas.load(default_cast, {"$npc": "Clara", "farmer": "Farmer"}, fit=True)
        for zoom in (0.35, 0.6, 1.0):
            self.canvas.set_zoom(zoom)
            first = self.canvas.marker_rect(0)
            second = self.canvas.marker_rect(1)
            self.assertFalse(first.intersects(second), f"Badges overlapped at zoom={zoom}: {first} vs {second}")
            self.assertEqual(self.canvas.actor_at(first.center()), 0)
            self.assertEqual(self.canvas.actor_at(second.center()), 1)
        self.canvas.grab()

    def test_studio_stage_inspector_and_playback_inside_main_window(self):
        from meetcute.app import MainWindow
        from meetcute.theme import apply_theme
        from meetcute_core.projects import new_project
        from meetcute_core.story import new_beat, new_event

        apply_theme(self.app, content_root=None)
        window = MainWindow(auto_download_icons=False, preload_story=False)
        self.addCleanup(window.deleteLater)
        document = new_project()
        event = new_event(document["character"], "first_meeting")
        event["story"]["actors"].append({"id": "abi", "name": "Abigail", "x": 34, "y": 62, "facing": 3})
        choice = new_beat("choice")
        choice["text"] = "Walk together?"
        choice["choices"][0].update(label="Yes!", text="First box.#$b#Second box.", friendship=40)
        choice["choices"][1].update(label="Later", text="Box A.#$b#Box B.", friendship=-10)
        event["story"]["beats"] = [
            {"id": "b1", "kind": "dialogue", "actor": "$npc", "text": "Line one.#$b#Line two.", "x": 0, "y": 0, "facing": 2, "duration": 500, "amount": 25, "emote": 20},
            {"id": "b2", "kind": "dialogue", "actor": "farmer", "text": "You hear the river.", "x": 0, "y": 0, "facing": 2, "duration": 500, "amount": 25, "emote": 20},
            {"id": "b3", "kind": "move", "actor": "$npc", "text": "", "x": 2, "y": 0, "facing": 1, "duration": 500, "amount": 25, "emote": 20},
            choice,
            {"id": "b5", "kind": "dialogue", "actor": "Abigail", "text": "Hi!", "x": 0, "y": 0, "facing": 2, "duration": 500, "amount": 25, "emote": 20},
        ]
        document["character"]["events"] = [event]
        window.load_document(document)
        window.resize(1360, 820)
        window.show()
        window.open_section("story")
        self.app.processEvents()
        self.app.processEvents()

        story = window.story
        story.set_current_step(3)
        self.app.processEvents()
        self.assertEqual(story.layout_mode, "wide")
        self.assertTrue(story.canvas.isVisible())
        self.assertTrue(story.beat_strip.isVisible())
        self.assertTrue(story.inspector.isVisible())
        self.assertTrue(window.page_header.isHidden())
        self.assertEqual(len(story.current_event().scenes[0].actors), 3)
        self.assertEqual(len(story.current_event().scenes[0].beats), 5)
        story.playback.set_cursor(0, 0, 0)
        self.assertIsNotNone(story.playback.current_frame())
        story.playback.step_next()
        self.assertEqual(story.playback.current_frame().beat_index, 1)
        window.dirty = False
        window.close()


class StageCanvasV2AndPlaybackTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_sample_event(self):
        from meetcute_core.event_assets import EventAssetPack, PropAsset, TempActorSheet
        from meetcute_core.story import (
            ActorPlacement,
            AmbientMood,
            Beat,
            BranchOption,
            CameraAction,
            CameraStart,
            ChoiceAnchor,
            ChoiceBranch,
            DialogueAnchor,
            EventTrigger,
            MapRef,
            PropAction,
            SceneCut,
            SpriteAction,
            StoryEvent,
            WalkAction,
            Waypoint,
        )

        assets = EventAssetPack(
            props=(PropAsset(id="p_mug", slug="mug", name="Mug", frame_width=16, frame_height=16),),
            temp_actors=(
                TempActorSheet(
                    id="ta_cat",
                    slug="cat",
                    name="Cat",
                    display_name="Mochi",
                    frame_width=32,
                    frame_height=32,
                ),
            ),
        )
        ev = StoryEvent(
            id="ev_canvas_v2",
            name="Studio V2 Test",
            trigger_location="Beach",
            trigger=EventTrigger(min_hearts=4, weathers=("rainy",)),
            scenes=(
                SceneCut(
                    id="c0",
                    name="Pier",
                    map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    camera_start=CameraStart(mode="tile", x=10, y=10, clamp=True),
                    ambient_mood=AmbientMood(lighting_mode="natural"),
                    actors=(
                        ActorPlacement(id="a1", actor_id="$npc", x=10, y=10, facing=2),
                        ActorPlacement(id="a2", actor_id="farmer", x=12, y=10, facing=3),
                    ),
                    beats=(
                        Beat(
                            id="b0",
                            cues=(
                                SpriteAction(id="sp0", mode="pose", actor="$npc", frame=17),
                                SpriteAction(id="sp1", mode="pose", actor="farmer", frame=101),
                                PropAction(id="pr0", mode="spawn_prop", instance_id="mug1", prop_asset_id="p_mug", x=11.0, y=10.0),
                                PropAction(id="ta0", mode="spawn_temp_actor", temp_actor_id="ta_cat", instance_name="mochi", x=14.0, y=10.0),
                                CameraAction(id="cam0", mode="pan_to_tile", x=14, y=10, duration_ms=1000),
                            ),
                            anchor=DialogueAnchor(actor="$npc", text="Watch the waves!$h"),
                        ),
                        Beat(
                            id="b1",
                            anchor=WalkAction(
                                id="w1",
                                blocking=True,
                                actor="$npc",
                                waypoints=(Waypoint(x=12, y=10),),
                                final_facing=1,
                            ),
                        ),
                        Beat(
                            id="b2",
                            anchor=ChoiceAnchor(
                                mode="branch",
                                prompt="Stay a while?",
                                branch_options=(
                                    BranchOption(id="o0", label="Yes, gladly", branch_id="br_yes"),
                                    BranchOption(id="o1", label="Maybe later", branch_id="br_no"),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
            branches={
                "br_yes": ChoiceBranch(
                    id="br_yes",
                    name="Yes",
                    segments=(Beat(id="by0", anchor=DialogueAnchor(actor="$npc", text="I am so glad!")),),
                ),
                "br_no": ChoiceBranch(
                    id="br_no",
                    name="No",
                    segments=(Beat(id="bn0", anchor=DialogueAnchor(actor="$npc", text="See you soon.")),),
                ),
            },
        )
        return ev, assets

    def test_v2_select_tool_first_click_works_empty_deselects_and_shift_drag_uncapped_offset(self):
        from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QWidget
        from meetcute_core.stage_sim import evaluate_scene_at

        ev, assets = self._make_sample_event()
        frame = evaluate_scene_at(ev, assets, 0, 0, elapsed_ms=0)

        host = QWidget()
        self.addCleanup(host.deleteLater)
        layout = QHBoxLayout(host)
        edit = QLineEdit()
        canvas = StageCanvas(studio_mode=True)
        # 5-row NPC sheet (includes row 4 = frames 16..19!)
        tall_sheet = QImage(64, 160, QImage.Format.Format_ARGB32_Premultiplied)
        tall_sheet.fill(Qt.GlobalColor.transparent)
        p = QPainter(tall_sheet)
        p.fillRect(16, 128, 16, 32, QColor("#22bb88"))  # frame 17!
        p.end()
        temp_sheet = QImage(64, 32, QImage.Format.Format_ARGB32_Premultiplied)
        temp_sheet.fill(QColor("#cc8833"))
        canvas.set_studio_assets(sprites={"$npc": tall_sheet}, temp_actor_sprites={"ta_cat": temp_sheet})
        canvas.set_stage_frame(frame, fit=True)
        layout.addWidget(edit)
        layout.addWidget(canvas, 1)
        host.resize(960, 520)
        host.show()
        edit.setFocus()
        self.app.processEvents()

        # Frame 17 on row 4 crops cleanly & farmer pose 101 renders non-null preview!
        npc_frame = canvas.sprite_frame(canvas.actors[0])
        self.assertEqual((npc_frame.width(), npc_frame.height()), (16, 32))
        self.assertEqual(npc_frame.pixelColor(2, 2).name(), "#22bb88")
        farmer_frame = canvas.sprite_frame(canvas.actors[1])
        self.assertFalse(farmer_frame.isNull())
        self.assertEqual((farmer_frame.width(), farmer_frame.height()), (16, 32))

        selected_ids, moved, offsets, contexts = [], [], [], []
        canvas.actorSelectedById.connect(selected_ids.append)
        canvas.actorMoved.connect(lambda *a: moved.append(a))
        canvas.actorOffsetChanged.connect(lambda *a: offsets.append(a))
        canvas.tileContextRequested.connect(lambda *a: contexts.append(a))

        # 1. First click while UNFOCUSED selects actor immediately!
        self.assertFalse(canvas.hasFocus())
        npc_center = canvas.actor_rect(0).center().toPoint()
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=npc_center)
        self.assertTrue(canvas.hasFocus())
        self.assertEqual(canvas.selected, 0)
        self.assertIn("$npc", selected_ids)

        # 2. Clicking empty map DESELECTS and NEVER teleports!
        empty_pos = canvas.tile_point(4, 4).toPoint()
        self.assertIsNone(canvas.actor_at(QPointF(empty_pos)))
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=empty_pos)
        self.assertEqual(canvas.selected, -1)
        self.assertEqual(moved, [])
        self.assertEqual(selected_ids[-1], "")

        # 3. Shift+Drag adjusts uncapped sub-tile pixel offset (> 100px!)
        scale = canvas.geometry_grid()[2]
        start = canvas.actor_rect(0).center()
        end = start + QPointF(scale * 2.5, -scale * 3.0)  # +160px, -192px in Stardew px!
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos=start.toPoint())
        move = QMouseEvent(
            QEvent.Type.MouseMove, end, end, Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier,
        )
        QApplication.sendEvent(canvas, move)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos=end.toPoint())
        self.assertTrue(offsets)
        aid, dx_px, dy_px = offsets[-1]
        self.assertEqual(aid, "$npc")
        self.assertGreater(abs(dx_px), 100)
        self.assertGreater(abs(dy_px), 100)
        self.assertEqual(moved, [])

        # 4. Right-click emits tileContextRequested
        QTest.mouseClick(canvas, Qt.MouseButton.RightButton, pos=empty_pos)
        self.assertEqual(len(contexts), 1)
        self.assertEqual((contexts[0][0], contexts[0][1]), (4, 4))

        # Renders with dialogue overlay, rain lighting, collision overlay, and View through Camera cleanly
        canvas.set_collision_grid(bytes([1] * (20 * 15)))
        canvas.map_size = (20, 15)
        canvas.set_collision_overlay_visible(True)
        canvas.grab()
        canvas.set_camera_view(True)
        canvas.grab()
        host.close()

    def test_v2_walk_camera_prop_tools_and_async_tmx_map_loading(self):
        from pathlib import Path
        import tempfile
        from PIL import Image
        from meetcute_core.stage_sim import evaluate_scene_at, snap_camera_pan

        ev, assets = self._make_sample_event()
        frame = evaluate_scene_at(ev, assets, 0, 0, elapsed_ms=0)

        canvas = StageCanvas(studio_mode=True)
        self.addCleanup(canvas.deleteLater)
        canvas.resize(760, 480)
        canvas.set_stage_frame(frame, fit=True)
        canvas.show()
        self.app.processEvents()

        # Async QThreadPool load of a real temporary .tmx map with Front layer & Buildings collision!
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sheet_png = root / "tiles.png"
            img = Image.new("RGBA", (32, 16), (60, 140, 70, 255))
            for x in range(16, 32):
                for y in range(16):
                    img.putpixel((x, y), (140, 70, 50, 255))
            img.save(sheet_png)
            tmx = root / "cut.tmx"
            tmx.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<map version="1.10" orientation="orthogonal" renderorder="right-down" '
                'width="4" height="4" tilewidth="16" tileheight="16" infinite="0">\n'
                ' <properties><property name="Outdoors" value="T"/></properties>\n'
                ' <tileset firstgid="1" name="t" tilewidth="16" tileheight="16" tilecount="2" columns="2">\n'
                '  <image source="tiles.png" width="32" height="16"/>\n'
                ' </tileset>\n'
                ' <layer id="1" name="Back" width="4" height="4"><data encoding="csv">'
                '1,1,1,1,1,1,1,1,1,1,1,1,1,1,1,1</data></layer>\n'
                ' <layer id="2" name="Buildings" width="4" height="4"><data encoding="csv">'
                '0,2,0,0,0,0,0,0,0,0,0,0,0,0,0,0</data></layer>\n'
                ' <layer id="3" name="Front" width="4" height="4"><data encoding="csv">'
                '0,0,2,0,0,0,0,0,0,0,0,0,0,0,0,0</data></layer>\n'
                '</map>\n',
                encoding="utf-8",
            )
            doc = {
                "character": {"id": "c1", "internal_name": "Luna"},
                "event_assets": {
                    "cutscene_maps": [
                        {"id": "cm1", "slug": "cut_set", "name": "Cut Set", "tmx_ref": "cut.tmx"}
                    ]
                },
            }
            loaded_locs = []
            canvas.mapLoaded.connect(loaded_locs.append)
            canvas.load_map_async(doc, root / "character.json", "cm1")
            self.wait_until(lambda: not canvas.map_loading)
            self.assertEqual(loaded_locs, ["cm1"])
            self.assertEqual(canvas.map_size, (4, 4))
            self.assertFalse(canvas.background.isNull())
            self.assertFalse(canvas.foreground.isNull())
            self.assertIsNotNone(canvas.collision_grid)
            self.assertEqual(canvas.is_tile_blocked(1, 0), 1)  # Buildings tile at (1, 0)
            self.assertEqual(canvas.is_tile_blocked(0, 0), 0)

        # Reset map_size so test tiles (10..15) are valid for tool checks
        canvas.map_size = (24, 20)
        canvas.collision_grid = bytes([0] * (24 * 20))
        canvas.fit()

        # Walk tool: click diagonal tile -> orthogonal Manhattan waypoints + facing dial click!
        walks = []
        canvas.walkPathEdited.connect(lambda *a: walks.append(a))
        canvas.select_actor(0)
        canvas.set_tool("walk")
        target_pt = canvas.tile_point(13, 12).toPoint()
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=target_pt)
        self.assertTrue(walks)
        aid, wps, fface = walks[-1]
        self.assertEqual(aid, "$npc")
        self.assertEqual([(w.x, w.y) for w in wps], [(13, 10), (13, 12)])
        # Paint to build facing dial hit rects, then click UP (0) arrow on dial
        canvas.grab()
        self.assertIn(0, canvas._facing_dial_rects)
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=canvas._facing_dial_rects[0].center().toPoint())
        self.assertEqual(walks[-1][2], 0)

        # Camera tool: snap click + Shift+Click pan snapped to exact integer slope + drag pan handle!
        cam_events = []
        canvas.cameraChanged.connect(cam_events.append)
        canvas.set_tool("camera")
        canvas.grab()
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=canvas.tile_point(8, 8).toPoint())
        self.assertEqual(cam_events[-1]["mode"], "snap_tile")
        self.assertEqual((cam_events[-1]["x"], cam_events[-1]["y"]), (8, 8))
        canvas.grab()
        QTest.mouseClick(
            canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos=canvas.tile_point(15, 11).toPoint()
        )
        self.assertEqual(cam_events[-1]["mode"], "pan_to_tile")
        evx, evy, eex, eey = snap_camera_pan(8.0, 8.0, 15.0, 11.0, cam_events[-1]["duration_ms"])
        self.assertEqual(cam_events[-1]["pan_velocity"], (evx, evy))
        self.assertAlmostEqual(cam_events[-1]["x"], eex, places=4)
        # Drag pan end handle interactively
        canvas.grab()
        handle_center = canvas._camera_pan_handle.center()
        drag_to = canvas.tile_point(16, 12)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle_center.toPoint())
        move_pan = QMouseEvent(
            QEvent.Type.MouseMove, drag_to, drag_to, Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(canvas, move_pan)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=drag_to.toPoint())
        self.assertEqual(cam_events[-1]["mode"], "pan_to_tile")

        # Prop tool: click to stamp prop + drag existing prop
        props_placed = []
        canvas.propPlaced.connect(lambda *a: props_placed.append(a))
        canvas.set_tool("prop")
        canvas.set_active_prop_stamp({"mode": "fx_preset", "preset": "floating_heart"})
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=canvas.tile_point(6, 6).toPoint())
        self.assertEqual(props_placed[-1][0], 6.0)
        self.assertEqual(props_placed[-1][1], 6.0)
        self.assertEqual(props_placed[-1][2]["preset"], "floating_heart")

    def test_playback_controller_and_clickable_canvas_choices(self):
        from meetcute.events.stage_playback import StagePlaybackController

        ev, assets = self._make_sample_event()
        canvas = StageCanvas(studio_mode=True)
        self.addCleanup(canvas.deleteLater)
        canvas.resize(760, 480)
        canvas.show()

        controller = StagePlaybackController(canvas, fps=30)
        controller.bind_canvas(canvas)

        frames, cursors, cam_views, choices_prompted = [], [], [], []
        controller.frameChanged.connect(frames.append)
        controller.cursorChanged.connect(lambda *a: cursors.append(a))
        controller.cameraViewChanged.connect(cam_views.append)
        controller.choicePrompted.connect(choices_prompted.append)

        controller.set_event(ev, assets, farmer_name="Robin")
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[-1].beat_index, 0)

        # Speed & Camera View toggle
        controller.set_speed(2.0)
        self.assertEqual(controller.speed(), 2.0)
        controller.set_camera_view(True)
        self.assertTrue(canvas.camera_view)
        self.assertEqual(cam_views, [True])
        controller.set_camera_view(False)

        # Play + deterministic ticks advance through Dialogue (b0) -> Walk (b1) -> pause on Choice (b2)!
        controller.play()
        self.assertTrue(controller.is_playing())
        controller.toggle_play()
        self.assertFalse(controller.is_playing())
        controller.play_from_current()
        self.assertTrue(controller.is_playing())

        # Advance 4000ms (x2.0 = 8000ms) -> reaches Choice b2 and pauses automatically!
        controller.tick(4000)
        self.assertFalse(controller.is_playing())
        self.assertTrue(controller.waiting_for_choice)
        self.assertEqual(controller.beat_index, 2)
        self.assertTrue(choices_prompted)

        # Render canvas so choice_button_rects() populates, then CLICK Option 0 directly on StageCanvas!
        canvas.grab()
        choice_rects = canvas.choice_button_rects()
        self.assertEqual(len(choice_rects), 2)
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=choice_rects[0].center().toPoint())
        self.app.processEvents()

        # Clicking option 0 entered br_yes and resumed playback!
        self.assertEqual(controller.current_frame().dialogue.raw_text, "I am so glad!")
        self.assertEqual(controller.current_frame().branch_stack, ("br_yes",))

        # Rewind back to choice and pick Option 1!
        controller.rewind_to_choice()
        self.assertTrue(controller.waiting_for_choice)
        controller.choose_option(1)
        self.assertEqual(controller.current_frame().dialogue.raw_text, "See you soon.")
        self.assertEqual(controller.current_frame().branch_stack, ("br_no",))

        # step_prev / step_next / restart
        controller.restart(autoplay=False)
        self.assertEqual((controller.cut_index, controller.beat_index), (0, 0))
        self.assertFalse(controller.is_playing())
        controller.step_next()
        self.assertEqual(controller.beat_index, 1)
        controller.step_prev()
        self.assertEqual(controller.beat_index, 0)

    def test_fit_to_frame_centers_off_origin_cast_and_playback_passes_npc_name(self):
        from meetcute.events.stage_playback import StagePlaybackController
        from meetcute_core.event_assets import EventAssetPack
        from meetcute_core.story import (
            ActorPlacement,
            Beat,
            CameraStart,
            DialogueAnchor,
            MapRef,
            SceneCut,
            StoryEvent,
        )

        ev = StoryEvent(
            id="ev_pier_fit",
            name="Pier Framing",
            trigger_location="Beach",
            scenes=(
                SceneCut(
                    id="c_pier",
                    name="Beach Pier",
                    map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    camera_start=CameraStart(mode="tile", x=22, y=28, clamp=True),
                    actors=(
                        ActorPlacement(id="a_npc", actor_id="$npc", x=21, y=28, facing=1),
                        ActorPlacement(id="a_farm", actor_id="farmer", x=24, y=28, facing=3),
                    ),
                    beats=(
                        Beat(
                            id="b_hi",
                            anchor=DialogueAnchor(actor="$npc", text="Meet me on the pier!$h"),
                        ),
                    ),
                ),
            ),
        )
        canvas = StageCanvas(studio_mode=True)
        self.addCleanup(canvas.deleteLater)
        canvas.resize(520, 380)
        canvas.map_size = (104, 50)
        canvas.show()

        controller = StagePlaybackController(canvas, fps=30)
        controller.bind_canvas(canvas)
        frame = controller.set_event(ev, EventAssetPack(), farmer_name="Robin", npc_name="Abigail")
        self.assertIsNotNone(frame)
        self.assertIsNotNone(frame.dialogue)
        self.assertEqual(frame.dialogue.display_name, "Abigail")
        npc_actor = next(a for a in frame.actors if a.actor_id == "$npc")
        self.assertEqual(npc_actor.display_name, "Abigail")

        canvas.fit_to_frame(frame)
        bx, by, bw, bh = canvas.bounds
        self.assertNotEqual((bx, by), (0.0, 0.0))
        self.assertTrue(bx <= 21.5 <= bx + bw and by <= 28.5 <= by + bh)
        self.assertTrue(bx <= 24.5 <= bx + bw and by <= 28.5 <= by + bh)

    def test_stylized_farmer_fallback_camera_pan_mode_and_smooth_prop_drag(self):
        from meetcute_core.stage_sim import evaluate_scene_at, snap_camera_pan

        ev, assets = self._make_sample_event()
        frame = evaluate_scene_at(ev, assets, 0, 0, elapsed_ms=0)

        canvas = StageCanvas(studio_mode=True)
        self.addCleanup(canvas.deleteLater)
        canvas.resize(760, 480)
        canvas.map_size = (24, 20)
        canvas.set_stage_frame(frame, fit=True)
        canvas.show()
        self.app.processEvents()

        # H1: Stylized 16x32 pixel Farmer fallback renders non-null across all 4 facings when SD unmounted
        for gender in ("female", "male"):
            canvas.set_scene_preview(farmer_gender=gender)
            for facing in (0, 1, 2, 3):
                img = canvas.sprite_frame({"name": "farmer", "facing": facing})
                self.assertFalse(img.isNull(), f"Farmer fallback null for {gender} facing={facing}")
                self.assertEqual((img.width(), img.height()), (16, 32))
                has_opaque = any(
                    img.pixelColor(x, y).alpha() > 0
                    for x in range(img.width())
                    for y in range(img.height())
                )
                self.assertTrue(has_opaque, f"Farmer fallback transparent for {gender} facing={facing}")

        # H9: Explicit set_camera_pan_mode(True) drags/clicks pan destination WITHOUT secret Shift+Click
        cam_events = []
        pan_toggles = []
        canvas.cameraChanged.connect(cam_events.append)
        canvas.cameraPanModeChanged.connect(pan_toggles.append)
        canvas.set_tool("camera")
        canvas.set_camera_pan_mode(True)
        self.assertTrue(canvas.camera_pan_mode)
        self.assertEqual(pan_toggles, [True])
        canvas.grab()
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=canvas.tile_point(15, 11).toPoint())
        self.assertTrue(cam_events)
        self.assertEqual(cam_events[-1]["mode"], "pan_to_tile")
        evx, evy, eex, eey = snap_camera_pan(10.0, 10.0, 15.0, 11.0, cam_events[-1]["duration_ms"])
        self.assertEqual(cam_events[-1]["pan_velocity"], (evx, evy))
        self.assertAlmostEqual(cam_events[-1]["x"], eex, places=4)

        canvas.set_camera_pan_mode(False)
        self.assertFalse(canvas.camera_pan_mode)
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=canvas.tile_point(9, 9).toPoint())
        self.assertEqual(cam_events[-1]["mode"], "snap_tile")

        # B4: Dragging existing prop emits moved=True cleanly (never spawning a new prop stamp)
        prop_events = []
        canvas.propPlaced.connect(lambda *args: prop_events.append(args))
        canvas.set_tool("prop")
        canvas.set_active_prop_stamp({"mode": "fx_preset", "preset": "lantern_glow", "label": "Lantern Glow"})
        self.assertEqual(canvas.active_prop_stamp()["preset"], "lantern_glow")
        mug_pos = canvas.tile_point(11.0, 10.0)
        dest_pos = canvas.tile_point(13.0, 10.0)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=mug_pos.toPoint())
        drag = QMouseEvent(
            QEvent.Type.MouseMove, dest_pos, dest_pos, Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(canvas, drag)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=dest_pos.toPoint())
        self.assertTrue(prop_events)
        self.assertEqual(prop_events[-1][2], {"instance_id": "mug1", "moved": True})

        # Clicking empty tile stamps the actual armed stamp (lantern_glow, not sparkles)
        empty_pos = canvas.tile_point(6.0, 6.0)
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=empty_pos.toPoint())
        self.assertEqual(prop_events[-1][2]["preset"], "lantern_glow")
        self.assertNotIn("moved", prop_events[-1][2])
        canvas.grab()

    def test_cinema_mode_converts_heart_tokens_and_fits_compact_636px_without_clipping(self):
        from meetcute_core.event_assets import EventAssetPack
        from meetcute_core.stage_sim import evaluate_scene_at
        from meetcute_core.story import (
            ActorPlacement,
            Beat,
            DialogueAnchor,
            EventTrigger,
            MapRef,
            SceneCut,
            StoryEvent,
        )

        heart = chr(0x2665)
        ev = StoryEvent(
            id="ev_cinema_heart",
            name="Pier Toast",
            trigger_location="Beach",
            trigger=EventTrigger(min_hearts=4, weathers=("rainy",)),
            scenes=(
                SceneCut(
                    id="c0",
                    name="Beach Pier",
                    map_ref=MapRef(kind="vanilla", target_id="Beach"),
                    actors=(
                        ActorPlacement(id="a1", actor_id="$npc", x=21, y=28, facing=1),
                        ActorPlacement(id="a2", actor_id="farmer", x=24, y=28, facing=3),
                    ),
                    beats=(
                        Beat(
                            id="b0",
                            anchor=DialogueAnchor(
                                actor="$npc",
                                text="Ah, @ — right on time! Does this emerald silk catch the pier lantern glow?<$h#$b#Only 3 < 5 stars tonight.<$l",
                            ),
                        ),
                    ),
                ),
            ),
        )
        frame = evaluate_scene_at(ev, EventAssetPack(), 0, 0, elapsed_ms=0, farmer_name="Farmer", npc_name="Maren")
        self.assertIsNotNone(frame.dialogue)
        page0_text = "\n".join(frame.dialogue.pages[0])
        self.assertIn(f"glow? {heart}", page0_text)
        self.assertNotIn("<", page0_text)
        page1_text = "\n".join(frame.dialogue.pages[1])
        self.assertIn("3 < 5", page1_text)
        self.assertIn(f"tonight. {heart}", page1_text)

        # Compact 636px Step 5 Cinema Mode heights (600x215 and 614x150): zero clipping of line 3 or speaker name
        canvas = StageCanvas(studio_mode=True)
        self.addCleanup(canvas.deleteLater)
        self.assertLessEqual(canvas.minimumHeight(), 120)
        canvas.set_header_visible(False)
        canvas.set_dialogue_overlay_visible(True)
        portrait = QImage(128, 128, QImage.Format.Format_ARGB32_Premultiplied)
        portrait.fill(QColor("#336655"))
        canvas.set_studio_assets(portraits={"$npc": portrait})
        canvas.set_stage_frame(frame, fit=True)
        for target_w, target_h in ((600, 215), (614, 150)):
            canvas.resize(target_w, target_h)
            canvas.show()
            self.app.processEvents()
            canvas.grab()

            vp = canvas.scene_rect()
            self.assertEqual(canvas.height(), target_h)
            self.assertFalse(canvas._dialogue_outer_rect.isEmpty())
            self.assertGreaterEqual(canvas._dialogue_outer_rect.top(), vp.top())
            self.assertLessEqual(canvas._dialogue_outer_rect.bottom(), vp.bottom())
            self.assertGreaterEqual(canvas._dialogue_text_rect.height(), 60.0)
            self.assertLessEqual(canvas._dialogue_text_rect.bottom(), canvas._dialogue_outer_rect.bottom())
            self.assertFalse(canvas._dialogue_name_rect.isEmpty())
            self.assertGreaterEqual(canvas._dialogue_name_rect.height(), 14.0)
            self.assertLessEqual(canvas._dialogue_name_rect.bottom(), canvas._dialogue_outer_rect.bottom())
            self.assertLessEqual(canvas._dialogue_name_rect.bottom(), vp.bottom())



