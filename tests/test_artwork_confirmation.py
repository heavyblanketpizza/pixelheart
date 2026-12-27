"""Artwork checks use only the selected images and never write to a project."""
from __future__ import annotations

import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from PIL import Image
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QWidget

from meetcute.artwork_confirmation import ArtworkConfirmation
from meetcute.artwork_library import ArtLibrary, record_marks, record_performance
from meetcute_core.artwork_context import ArtworkClip, ArtworkContext, carry_artwork_context
from meetcute_core.artwork_review import load_review_sheet
from meetcute_core.playtesting import content_fingerprint
from meetcute_core.projects import new_project
from tests.qt_support import QtTestCase


class ArtworkConfirmationTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.doc = new_project()
        self.art = self.doc["artwork"]
        self.char = self.doc["character"]
        self.char.update(name="Emery", internal_name="Emery")
        self.page = QWidget()
        self.page.window = SimpleNamespace(document=self.doc, project_file=self.path / "character.json")
        self.page.library = ArtLibrary(self.page.window)
        self.addCleanup(self.page.deleteLater)
        self.art["sprite"] = self.sprite("default", blank=(23,))
        self.art["portrait"] = self.portrait("default", scale=2)

    def sprite(self, name, blank=(), count=52):
        image = Image.new("RGBA", (64, count * 8))
        for i in range(count):
            x, y = i % 4 * 16, i // 4 * 32
            if i not in blank:
                image.paste((i + 1, 2, 3, 255), (x, y, x+16, y+32))
        path = self.path / f"{name}-sprites.png"
        image.save(path)
        return path.name

    def portrait(self, name, scale=1):
        path = self.path / f"{name}-portraits.png"
        Image.new("RGBA", (128*scale, 192*scale), "blue").save(path)
        return path.name

    def dialog(self):
        dialog = ArtworkConfirmation(self.page)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def click(self, dialog, text):
        next(b for b in dialog.findChildren(QPushButton) if b.text() == text).click()

    def labels(self, dialog):
        return [l.text() for l in dialog.findChildren(QLabel)]

    def test_animations_count_actual_sheets_and_return_the_exact_action(self):
        self.art["variants"] = {"spring": {"portrait": self.portrait("spring")},
                                "winter": {"sprite": self.sprite("winter")}}
        asset = self.page.library.get(None, "sprite")
        context = self.page.library.context(asset)
        walk = context.actions[0]
        record_performance(self.doc, asset, context, walk, True)
        before = deepcopy(self.doc)
        dialog = self.dialog()
        self.assertEqual(dialog.performances.count(), 8)
        self.assertIn("7 left", dialog.tabs.tabText(2))
        self.assertIn("Checked", dialog.performances.item(0).text())
        dialog.performances.setCurrentRow(4)
        self.click(dialog, "Review animation…")
        self.assertEqual(dialog.finish_action, ("motion", "winter", walk.id))
        self.assertEqual(before, self.doc)

    def test_comparing_an_alternate_version_uses_its_own_portable_clip(self):
        original = self.art["sprite"]
        record = {"original": original, "prepared": self.sprite("extended", count=60), "selected": "prepared"}
        self.art["sprite"] = record
        clip = ArtworkClip("Reading", (36, 37, 36), (208, 316, 208))
        carry_artwork_context(record, ArtworkContext(clips=(clip,)),
                              load_review_sheet(self.path / original, "sprite"), version="original")
        library = self.page.library
        alternate = library.get(None, "sprite", selected="original")
        self.assertIn(clip, library.context(alternate).clips)
        self.assertNotIn(clip, library.context(library.get(None, "sprite")).clips)
        self.assertEqual(record["selected"], "prepared")

    def test_resolved_outfits_independent_walks_and_social_crop(self):
        self.art["variants"] = {"winter": {"portrait": self.portrait("winter")},
                                "beach": {"sprite": self.sprite("beach", count=20)}}
        before = deepcopy(self.doc)
        dialog = self.dialog()
        self.assertEqual(len(dialog.cards), 6)
        self.assertEqual(len(dialog.assets), 4)
        self.assertIn("Artwork checks passed", self.labels(dialog))
        self.assertIn("Reviewed by you · 0/84", self.labels(dialog))
        self.assertIn("In game · Untested", self.labels(dialog))
        self.assertEqual([c.priority for c in dialog.checks], ["Info"] * 3)
        self.assertEqual(sum("Scale Up" in c.message for c in dialog.checks), 1)
        self.assertEqual(sum("resort" in c.message for c in dialog.checks), 1)
        self.assertEqual(sum("#23" in c.message for c in dialog.checks), 1)
        self.assertFalse(dialog.timer.isActive())
        self.assertEqual(dialog._thumb((None, "sprite"), 0, social=True).height(), 48)
        self.assertEqual(len(dialog._walks), 6)
        dialog.direction.setCurrentIndex(3)
        dialog._advance()
        for preview, _ in dialog._walks:
            self.assertEqual(preview.pixmap().toImage().pixelColor(0, 0).red(), 14)
        dialog.play.click()
        self.assertTrue(dialog.timer.isActive())
        dialog.resize(750, 530)
        self.app.processEvents()
        self.assertEqual(dialog.grid.itemAtPosition(1, 2).widget(), dialog.cards[5])
        self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)
        dialog.reject()
        self.assertFalse(dialog.timer.isActive())
        self.assertIsNone(dialog.finish_action)
        self.assertEqual(before, self.doc)

    def test_blockers_are_counted_once_and_open_the_correct_sheet(self):
        self.art["sprite"] = None
        self.art["variants"] = {"winter": {"portrait": "gone.png"}}
        dialog = self.dialog()
        blocked = [r.action for r in dialog.checks if r.priority == "Fix"]
        self.assertCountEqual(blocked, [("go", None, "sprite", 0), ("go", "winter", "portrait", 0)])
        self.assertFalse(dialog.play.isEnabled())
        self.assertIn("Fix before export · 2", self.labels(dialog))
        self.click(dialog, "Open sheet")
        self.assertEqual(dialog.finish_action, blocked[0])

    def test_invalid_portrait_reference_opens_authored_dialogue(self):
        self.char["dialogues"][0]["text"] = "Hi.$60"
        dialog = self.dialog()
        self.assertEqual(dialog.checks[0].priority, "Fix")
        self.click(dialog, "Open line")
        self.assertEqual(dialog.finish_action[0], "issue")
        self.assertEqual(dialog.finish_action[1]["field"], "dialogues.0")

    def test_long_error_queue_keeps_every_line_accessible(self):
        self.char["dialogues"] = [{"id": str(i), "trigger": "Mon", "text": f"Box {i}.$7"}
                                  for i in range(65)]
        dialog = self.dialog()
        self.assertEqual(sum(c.priority == "Fix" for c in dialog.checks), 65)
        self.assertTrue(dialog.more.isVisible())
        self.assertEqual(dialog.rows.count(), 30)
        dialog.more.click()
        dialog.more.click()
        self.assertTrue(dialog.more.isHidden())
        buttons = [b for b in dialog.findChildren(QPushButton) if b.text() == "Open line"]
        self.assertEqual(len(buttons), 65)
        buttons[-1].click()
        self.assertEqual(dialog.finish_action[1]["field"], "dialogues.64")

    def test_flags_required_blanks_and_approval_are_independent(self):
        self.art["sprite"] = self.sprite("empty", blank=(0, 6, 28, 32))
        asset = self.page.library.get(None, "sprite")
        context = self.page.library.context(asset)
        record_marks(self.doc, asset, context, (0, 1), "good")
        record_marks(self.doc, asset, context, (8, 24), "flag")
        dialog = self.dialog()
        self.assertIn("Reviewed by you · 2/58 · 2 flagged", self.labels(dialog))
        flags, blank = dialog.checks[:2]
        self.assertEqual((flags.priority, blank.priority), ("Flagged", "Check"))
        self.assertEqual(blank.slots, (6, 28))
        self.assertEqual(flags.slots, (8, 24))
        self.assertNotIn("#32", blank.message)
        combo = next(c for c in dialog.findChildren(QComboBox) if c.itemText(0) == "#8")
        combo.setCurrentIndex(1)
        self.click(dialog, "Open flag")
        self.assertEqual(dialog.finish_action, ("go", None, "sprite", 24))
        dialog = self.dialog()
        dialog.tabs.setCurrentIndex(1)
        self.click(dialog, "Open #2")
        self.assertEqual(dialog.finish_action, ("go", None, "sprite", 2))

    def test_mapped_pose_preserves_art_and_settings(self):
        sidecars = self.path / "artwork/sprites/default"
        sidecars.mkdir(parents=True)
        (sidecars / "frame-manifest.json").write_text(json.dumps({
            "sheet_sha256": hashlib.sha256((self.path / self.art["sprite"]).read_bytes()).hexdigest(),
            "character_data_fields": {"KissSpriteIndex": 31, "KissSpriteFacingRight": False},
        }))
        before = deepcopy(self.doc)
        dialog = self.dialog()
        self.assertEqual(dialog.checks[0].comparison, ((None, "sprite"), (28, True), (31, False)))
        self.click(dialog, "Review mapping")
        self.assertEqual(dialog.finish_action, ("kiss",))
        self.assertEqual(before, self.doc)
        self.char.update(kiss_sprite_index=31, kiss_sprite_facing_right=False)
        self.assertFalse(any(c.comparison for c in self.dialog().checks))

    def test_playtest_success_is_explicit_and_revision_bound(self):
        self.doc["creator"] = {"tests": {"artwork": {"status": "passed", "fingerprint": content_fingerprint(self.doc)}}}
        dialog = self.dialog()
        self.assertIn("Tested in game", self.labels(dialog))
        self.click(dialog, "Playtest")
        self.assertEqual(dialog.finish_action, ("test",))
        self.char["name"] = "Changed"
        dialog = self.dialog()
        self.assertIn("In game · Retest", self.labels(dialog))
        self.click(dialog, "Continue to Play in Stardew")
        self.assertEqual(dialog.finish_action, ("export",))
