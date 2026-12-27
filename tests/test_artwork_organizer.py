"""Local, non-destructive sprite organization on generated sheets."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox

from meetcute.artwork_organizer import OrganizerDialog, _GroupDetails, _Timeline, _parse_ids
from meetcute.theme import apply_theme
from meetcute_core.artwork_context import ArtworkClip, artwork_review_key, build_artwork_context
from meetcute_core.artwork_review import load_review_sheet
from meetcute_core.sprite_actions import read_groups, store_groups
from tests.qt_support import QtTestCase


def _group(key, poses, section="Activities"):
    return {"name": key, "id": key, "section": section, "poses": poses}


class OrganizerTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "sprite.png"
        with Image.new("RGBA", (64, 480), (51, 125, 47, 255)) as png:
            png.putpixel((0, 128), (255, 0, 0, 255))
            png.save(self.path)
        self.sheet = load_review_sheet(self.path, "sprite")
        self.context = build_artwork_context(self.sheet)
        self.group = _group("Tea", [[16], [19], [21]])

    def dialog(self, *groups, action_id="", picked=None, context=None):
        context = replace(context or self.context, manual_groups=groups)
        view = OrganizerDialog(self.sheet, context, 16, action_id=action_id, picked=picked)
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.close)
        view.show()
        self.app.processEvents()
        return view

    @staticmethod
    def name(text):
        def fill(editor):
            editor.name.setText(text)
            return QDialog.DialogCode.Accepted
        return patch.object(_GroupDetails, "exec", fill)

    @staticmethod
    def menu(view, text):
        # Test action wiring without mouse tracking or an on-screen popup.
        with patch.object(QMenu, "popup"):
            view.more.click()
        menu = view.findChildren(QMenu, options=Qt.FindChildOption.FindDirectChildrenOnly)[-1]
        return next(action for action in menu.actions() if action.text() == text)

    def test_cell_ids_preserve_order_and_reject_invalid_spans(self):
        self.assertEqual(_parse_ids("#41, 16-18, #32 + #33, 5", self.sheet),
                         [[41], [16], [17], [18], [32, 33], [5]])
        for raw in ("#60", "-1", "32–30", "16,16", "19+20", "17+19", "32+33 33", "55-60", "bad"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                _parse_ids(raw, self.sheet)

    def test_picker_and_id_field_stay_in_sync(self):
        view = self.dialog(picked={16, 19})
        self.assertEqual(view.poses, [[16], [19]])
        for i in (16, 17):
            point = view.cells.visualItemRect(view.cells.item(i)).center()
            self.assertTrue(view.cells.viewport().rect().contains(point))
            QTest.mouseClick(view.cells.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(view.ids.text(), "19, 17")
        view.ids.selectAll()
        QTest.keyClicks(view.ids, "19+20")
        self.assertFalse(view.create.isEnabled())
        self.assertIn("row", view.hint.text())
        view.ids.selectAll()
        QTest.keyClicks(view.ids, "20-23")
        self.assertTrue(view.join.isEnabled())
        view.join.click()
        self.assertEqual(view.poses, [[20, 21], [22, 23]])
        self.assertEqual(view.tray.count(), 2)
        view.separate.click()
        self.assertEqual(view.tray.count(), 4)
        self.assertEqual(view.ids.text(), "20, 21, 22, 23")
        self.assertEqual({index.row() for index in view.cells.selectedIndexes()}, {20, 21, 22, 23})
        view.tray.setCurrentRow(1)
        QTest.keyClick(view.tray, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(view.ids.text(), "21, 20, 22, 23")
        self.assertEqual(view.poses, [[21], [20], [22], [23]])
        self.assertFalse(view.join.isEnabled())

    def test_create_edit_add_and_undo_roundtrip(self):
        original = deepcopy(self.group)
        view = self.dialog(self.group, picked={44, 47})
        self.assertFalse(view.save.isEnabled())
        with self.name("Gifts"):
            view.create.click()
        self.assertEqual(view.groups[-1]["poses"], [[44], [47]])
        self.assertTrue(view.save.isEnabled())
        key = view.groups[-1]["id"]
        with self.name("Surprise"):
            view.edit.click()
        self.assertEqual(view.groups[-1]["name"], "Surprise")
        self.assertEqual(view.groups[-1]["id"], key)
        view.listing.setCurrentRow(0)
        view.add.click()
        self.assertEqual(view.groups[0]["poses"], [[16], [19], [21], [44], [47]])
        view.undo.click()
        self.assertEqual(view.groups[0], original)
        view.redo.click()
        self.assertEqual(len(view.groups[0]["poses"]), 5)
        view.reject()
        self.assertEqual(self.group, original)

    def test_split_merge_move_and_remove_keep_memberships(self):
        unrelated = _group("Sit", [[36]], "Other poses")
        view = self.dialog(self.group, unrelated, picked={16, 21})
        with self.name("Pour"):
            self.menu(view, "Split selected poses…").trigger()
        self.assertEqual([g["poses"] for g in view.groups], [[[19]], [[16], [21]], [[36]]])
        self.assertEqual(view.listing.currentRow(), 1)
        self.assertFalse(view.down.isEnabled())
        view.up.click()
        self.assertEqual(view.groups[0]["name"], "Pour")
        self.menu(view, "Merge into this group").menu().actions()[0].trigger()
        self.assertEqual(view.groups[0]["poses"], [[16], [21], [19]])
        self.assertEqual(view.groups[1], unrelated)
        self.menu(view, "Remove selected poses").trigger()
        self.assertEqual(view.groups[0]["poses"], [[19]])
        self.menu(view, "Remove group").trigger()
        self.assertEqual(view.groups, [unrelated])
        view.undo.click()
        self.assertEqual(view.groups[0]["poses"], [[19]])

    def test_copy_artist_clip_to_private_timed_preview(self):
        artist = ArtworkClip("Fishing", (16, 18, 16), (510, 275, 630), span=2, action_id="fish")
        ctx = replace(self.context, clips=self.context.clips + (artist,))
        before = self.path.read_bytes()
        view = self.dialog(action_id="fish", context=ctx)
        self.assertEqual(view.poses, [[16, 17], [18, 19]])

        def inspect(dialog):
            self.assertEqual(dialog.sequence, [(16, 510), (18, 275), (16, 630)])
            self.assertFalse(dialog.frames.model().item(19).isEnabled())
            self.assertEqual(dialog.preview.pixmap().width(), 160)
            dialog.mirror.click()
            dialog.repeat.click()
            dialog.name.setText("Alternate cast")
            dialog.duplicate_step()
            dialog.duration.setValue(920)
            dialog.up.click()
            dialog.play.click()
            self.assertEqual(dialog.timer.interval(), 920)
            dialog.advance()
            self.assertEqual(dialog.timer.interval(), 510)
            dialog.advance()
            dialog.advance()
            dialog.advance()
            self.assertFalse(dialog.timer.isActive())
            return QDialog.DialogCode.Accepted

        with patch.object(_Timeline, "exec", inspect):
            view.animate.click()
        group = view.groups[0]
        self.assertEqual(group["frames"], [16, 16, 18, 16])
        self.assertEqual(group["durations"], [920, 510, 275, 630])
        self.assertEqual(group["poses"], [[16, 17], [18, 19]])
        self.assertEqual(group["mode"], "once")
        self.assertTrue(group["flip"])
        view.save.click()
        record = store_groups("sprite.png", self.sheet, view.groups)
        updated = replace(ctx, manual_groups=read_groups(record, self.sheet))
        self.assertEqual(updated.by_id["manual:" + group["id"]].preview.durations, (920, 510, 275, 630))
        self.assertEqual(updated.by_id["fish"].preview, artist)
        self.assertEqual(self.path.read_bytes(), before)
        for i in range(self.sheet.frame_count):
            self.assertEqual(artwork_review_key(self.sheet, ctx, i), artwork_review_key(self.sheet, updated, i))

    def test_timeline_cancellation_and_incomplete_records_are_safe(self):
        saved = dict(self.group, frames=[16, 19, 21], durations=[175, 200, 550], span=1)
        invalid = {"name": "Incomplete"}
        view = self.dialog(invalid, saved, action_id="manual:Tea")
        self.assertFalse(view.add.isEnabled())
        with patch.object(_Timeline, "exec", return_value=QDialog.DialogCode.Rejected):
            view.edit.click()
        self.assertFalse(view.save.isEnabled())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            self.menu(view, "Remove saved preview…").trigger()
        self.assertEqual(view.groups, [invalid, saved])
        self.assertFalse(view.up.isEnabled())
        self.assertFalse(view.save.isEnabled())

    def test_manual_timeline_needs_a_name_and_two_steps(self):
        view = self.dialog()
        dialog = _Timeline(view, dict(self.group, name="", frames=[16], durations=[100], span=1))
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.name.setText("Stretch")
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.duplicate_step()
        dialog.frames.setCurrentIndex(32)
        self.assertTrue(dialog.confirm.isEnabled())
        dialog.remove_step()
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.duplicate_step()
        dialog.name.setText("  ")
        self.assertFalse(dialog.confirm.isEnabled())

    def test_select_or_copy_source_action_with_same_name_and_phases(self):
        first = ArtworkClip("Read", (16, 17), (500, 410), phase="Opening", action_id="first")
        loop = ArtworkClip("Read", (19, 18, 19), (380, 420, 530), phase="Loop", action_id="first")
        other = ArtworkClip("Read", (16, 29), (100, 120), action_id="other")
        context = replace(self.context, clips=self.context.clips + (first, loop, other))
        view = self.dialog(context=context, action_id="first")
        self.assertEqual(view.poses, [[16], [17], [19], [18]])
        self.assertEqual(view.edit.text(), "Copy…")
        self.assertFalse(view.more.isEnabled())
        with patch.object(_Timeline, "exec", return_value=QDialog.DialogCode.Accepted):
            view.edit.click()
        self.assertEqual(view.groups[0]["frames"], [16, 17, 19, 18, 19])
        self.assertEqual(view.groups[0]["durations"], [500, 410, 380, 420, 530])
        self.assertEqual(view.groups[0]["mode"], "once")
        self.assertEqual(context.by_id["other"].preview, other)
        self.assertEqual(context.by_id["first"].phases, (first, loop))

    def test_page_commits_only_on_accept_and_uses_inherited_sheet_owner(self):
        from meetcute.app import MainWindow
        from meetcute_core.projects import load_project, resolve_artwork

        window = MainWindow()

        def dispose():
            window.dirty = False
            window.close()
            window.deleteLater()

        self.addCleanup(dispose)
        errors = self.enterContext(patch.object(window, "show_error"))
        project = self.path.parent / "project" / "character.json"
        self.assertTrue(window.save_to(project))
        page = window.artwork
        window.show_workspace()
        window.open_section("artwork")
        self.assertTrue(page.import_sheet_file("sprite", self.path))
        page.select_appearance("spring")
        page.select_kind("sprite")
        page.studio.select_frame(36)
        baseline = deepcopy(window.document)
        sheet = page.studio.sheet
        before = self.path.read_bytes()

        def edit(dialog):
            self.assertEqual(dialog.poses, [[36], [44]])
            with self.name("Bookends"):
                dialog.create.click()
            return result

        page.studio.grid.picked = {36, 44}
        with patch.object(OrganizerDialog, "exec", edit):
            result = QDialog.DialogCode.Rejected
            page.organize_sprites()
            self.assertEqual(window.document, baseline)
            result = QDialog.DialogCode.Accepted
            page.organize_sprites()
        self.assertFalse(errors.called)
        self.assertEqual(page.studio.current_frame, 36)
        self.assertFalse(page.studio.grid.picked)
        self.assertEqual(page.studio.context.manual_groups[0]["name"], "Bookends")
        self.assertTrue(window.save())
        document = load_project(project)
        self.assertEqual(document["artwork"].get("variants"), baseline["artwork"].get("variants"))
        self.assertEqual(read_groups(document["artwork"]["sprite"], sheet)[0]["poses"], [[36], [44]])
        self.assertEqual(resolve_artwork(document, project, "sprite").read_bytes(), before)
        self.assertEqual(document.get("event_assets"), baseline.get("event_assets"))
        window.project_history.undo()
        self.assertEqual(window.document["artwork"]["sprite"], baseline["artwork"]["sprite"])
        self.assertFalse(page.studio.context.manual_groups)
