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

    def test_cast_editor_row_resize_default_villager_columns_remove_and_preview_toolbar_hiding(self):
        from meetcute.story_page import CastEditor
        editor = CastEditor()
        self.addCleanup(editor.deleteLater)
        editor.resize(620, 480)
        editor.show()
        self.app.processEvents()
        self.assertEqual(editor.table.columnWidth(1), 68)
        self.assertEqual(editor.table.columnWidth(2), 68)
        self.assertEqual(editor.table.columnWidth(3), 88)
        self.assertFalse(editor.remove_button.isEnabled())
        editor.load([dict(id="a", name="$npc", x=32, y=62, facing=2),
                     dict(id="b", name="farmer", x=32, y=64, facing=0)])
        self.assertFalse(editor.remove_button.isEnabled())
        editor.add()
        self.assertEqual(editor.records[-1]["name"], "Abigail")
        self.assertTrue(editor.remove_button.isEnabled())
        editor.add()
        self.assertEqual(editor.records[-1]["name"], "Alex")
        picker = editor.table.cellWidget(2, 0)
        picker.combo.setCurrentIndex(picker.custom_index)
        self.assertEqual(editor.table.rowHeight(2), 88)
        picker.combo.setCurrentIndex(picker.combo.findData("Abigail"))
        self.assertEqual(editor.table.rowHeight(2), 38)
        # Hiding preview hides farmer, expand_button, and view_button and keeps them hidden on resize.
        editor.toggle_preview()
        self.assertTrue(editor.preview_panel.isHidden())
        self.assertTrue(editor.farmer.isHidden())
        self.assertTrue(editor.expand_button.isHidden())
        self.assertTrue(editor.view_button.isHidden())
        editor.resize(400, 480)
        self.app.processEvents()
        self.assertTrue(editor.farmer.isHidden())
        self.assertTrue(editor.expand_button.isHidden())
        self.assertTrue(editor.view_button.isHidden())
        editor.resize(620, 480)
        self.app.processEvents()
        self.assertTrue(editor.farmer.isHidden())
        self.assertTrue(editor.expand_button.isHidden())
        self.assertTrue(editor.view_button.isHidden())
        editor.toggle_preview()
        self.assertFalse(editor.farmer.isHidden())
        self.assertFalse(editor.view_button.isHidden())

    def test_beats_editor_alignment_move_init_splitter_preservation_and_events_rehearsal_polish(self):
        from unittest.mock import patch
        from PIL import Image
        from meetcute.app import MainWindow
        from meetcute.theme import apply_theme
        from meetcute_core.projects import new_project
        from meetcute_core.story import new_beat, new_event

        apply_theme(self.app, content_root=None)
        with patch("meetcute.story_page.EventsPage.update_scene_preview"):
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

            events = window.events
            beats = events.beats
            # 1. Character label aligns cleanly with ActorSelector combobox (no huge vertical gap).
            actor_widget = beats.fields["actor"]
            actor_label = beats.form.labelForField(actor_widget)
            self.assertLessEqual(abs(actor_widget.combo.mapTo(beats.details, QPoint(0, 0)).y() - actor_label.y()), 6)
            # 2. Wide window allows scene_inspector to grow up to 520px and compact beat list ceiling >= 150px.
            self.assertEqual(events.scene_inspector.maximumWidth(), 520)
            self.assertGreaterEqual(beats.list.maximumHeight(), 150)
            # 3. User splitter drag is preserved across subsequent resizes.
            beats.split.setSizes([155, 220])
            beats.split.splitterMoved.emit(155, 1)
            before_sizes = beats.split.sizes()
            beats.resize(beats.width(), beats.height() + 20)
            self.app.processEvents()
            self.assertEqual(beats.split.sizes()[0], before_sizes[0])
            # 4. _refresh_beat_portraits does NOT fall back to $npc portrait for another villager.
            npc_portrait = Image.new("RGBA", (128, 192), "#229955")
            events._scene_assets = {"portraits": {"$npc": npc_portrait}}
            beats.list.setCurrentRow(1)
            beats.list.setCurrentRow(0)
            self.assertFalse(beats.emotion_bar.buttons["neutral"].icon().isNull())
            beats.list.setCurrentRow(4)  # Abigail has no portrait in _scene_assets
            self.assertTrue(beats.emotion_bar.buttons["neutral"].icon().isNull())
            # 5. focus_field("...beats.0.kind") focuses inspector type_button instead of hidden kind combo.
            beats.list.setCurrentRow(0)
            self.assertTrue(beats.fields["kind"].isHidden())
            events.focus_field("events.0.story.beats.0.kind")
            self.assertTrue(beats.type_button.hasFocus())
            # 6. Switching kind to "move" initializes x=2, y=0, facing=1 and syncs direction/steps.
            beats.fields["kind"].setCurrentIndex(beats.fields["kind"].findData("move"))
            self.assertEqual((beats.records[0]["x"], beats.records[0]["y"], beats.records[0]["facing"]), (2, 0, 1))
            self.assertEqual(beats.move_direction.currentData(), "right")
            self.assertEqual(beats.move_steps.value(), 2)
            # Restore beat 0 to dialogue for rehearsal assertions.
            beats.fields["kind"].setCurrentIndex(beats.fields["kind"].findData("dialogue"))
            # 7. update_preview defers update_playtest_status and rehearse while on Scene tab.
            events.phases.setCurrentIndex(events.SCENE)
            with patch.object(events, "update_playtest_status", wraps=events.update_playtest_status) as playtest, \
                    patch.object(events, "rehearse", wraps=events.rehearse) as rehearse_fn:
                events.update_preview(refresh_scene=False)
                playtest.assert_not_called()
                rehearse_fn.assert_not_called()
                events.phases.setCurrentIndex(events.REHEARSE)
                self.assertGreaterEqual(playtest.call_count, 1)
                self.assertGreaterEqual(rehearse_fn.call_count, 1)
            # 8. Rehearse layout: choice panel above rehearsal_box, page resets, farmer hides portrait bay,
            #    no duplicate dialogue text below box, natural move phrasing.
            rehearsal_layout = events.rehearsal_choice_panel.parentWidget().layout()
            self.assertLess(rehearsal_layout.indexOf(events.rehearsal_choice_panel),
                            rehearsal_layout.indexOf(events.rehearsal_box))
            events.restart_rehearsal()
            self.assertTrue(events.rehearsal_box.portrait_visible)
            self.assertTrue(events.rehearsal_text.isHidden())
            events.rehearsal_box.show_page(1)
            self.assertEqual(events.rehearsal_box.page, 1)
            events.restart_rehearsal()
            self.assertEqual(events.rehearsal_box.page, 0)
            events.rehearsal_box.show_page(1)
            events.step_rehearsal(1)  # farmer narration
            self.assertEqual(events.rehearsal_box.page, 0)
            self.assertFalse(events.rehearsal_box.portrait_visible)
            events.rehearsal_box.canvas.grab()
            events.step_rehearsal(1)  # move beat
            self.assertFalse(events.rehearsal_text.isHidden())
            self.assertIn("moves 2 tiles right", events.rehearsal_text.text())
            events.step_rehearsal(1)  # choice beat
            self.assertFalse(events.rehearsal_choice_panel.isHidden())
            self.assertTrue(events.rehearsal_text.isHidden())
            self.assertNotIn("First box.", events.choice_result.text())
            events.rehearsal_box.show_page(1)
            self.assertEqual(events.rehearsal_box.page, 1)
            events.rehearsal_choice_buttons[1].click()
            self.assertEqual(events.rehearsal_box.page, 0)
            window.dirty = False
            window.close()
