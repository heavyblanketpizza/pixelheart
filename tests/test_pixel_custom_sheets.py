"""Custom prop/temp_actor sheets, .mclayers.json persistence, and painter row focus."""
from __future__ import annotations

import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import io
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QDialog
from shiboken6 import isValid

from meetcute.pixel_painter import PixelPainterDialog
from meetcute.theme import apply_theme
from meetcute_core.pixel_document import PixelDocument
from meetcute_core.pixel_layers import (
    blank_painting,
    extract_mclayers_frame_size,
    load_mclayers_json,
    mclayers_path,
    open_painting,
    save_layers,
    save_mclayers_json,
)
from meetcute_core.pixel_raster import brush_mask
from meetcute_core.pixel_sheets import SheetError, encode_png, new_sheet_size, sheet_spec
from tests.qt_support import QtTestCase

RED = (220, 40, 40, 255)
BLUE = (40, 60, 220, 255)
GREEN = (40, 180, 70, 255)


class CustomSheetSpecTests(unittest.TestCase):
    def test_prop_and_temp_actor_custom_frame_sizes_and_rows(self):
        prop_size = new_sheet_size("prop", frame_size=(48, 32), columns=4, rows=1)
        self.assertEqual(prop_size, (192, 32))
        prop = sheet_spec("prop", 192, 32, frame_size=(48, 32))
        self.assertEqual((prop.frame_width, prop.frame_height, prop.columns), (48, 32, 4))
        self.assertTrue(prop.regular)
        self.assertEqual(prop.frame_box(2, 32), (96, 0, 144, 32))
        self.assertEqual(prop.frame_at(100, 10, 32), 2)
        self.assertTrue(prop.can_add_row(32))
        self.assertFalse(prop.can_remove_row(32))
        self.assertTrue(prop.can_remove_row(64))

        actor_size = new_sheet_size("temp_actor", frame_size=(35, 42), columns=4, rows=2)
        self.assertEqual(actor_size, (140, 84))
        actor = sheet_spec("temp_actor", 140, 84, frame_size=(35, 42))
        self.assertEqual((actor.frame_width, actor.frame_height, actor.columns), (35, 42, 4))
        self.assertEqual(actor.rows(84), 2)
        self.assertEqual(actor.frame_count(84), 8)
        self.assertEqual(actor.frame_box(5, 84), (35, 42, 70, 84))
        self.assertTrue(actor.can_remove_row(84))

    def test_invalid_frame_size_is_rejected(self):
        for bad in ((0, 16), (16, -4), (True, 16), (16,)):
            with self.subTest(bad=bad), self.assertRaises(SheetError):
                sheet_spec("prop", 64, 64, frame_size=bad)


class CustomLayerPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="meetcute-custom-layers-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def test_ora_and_mclayers_json_persist_and_restore_custom_frame_size(self):
        doc = blank_painting("temp_actor", 140, 84, frame_size=(35, 42))
        doc.begin_edit("Draw")
        doc.paint(brush_mask([(10, 10)], 2, (140, 84)), RED)
        doc.commit_edit()
        doc.add_layer("Highlights")
        doc.begin_edit("Draw")
        doc.paint(brush_mask([(50, 50)], 2, (140, 84)), BLUE)
        doc.commit_edit()
        png_bytes = encode_png(doc.flatten())

        meta_path = mclayers_path(self.root / "event_assets/actors/bear/sprite.png")
        self.assertEqual(meta_path.name, "sprite.mclayers.json")
        save_layers(self.root, doc, png_bytes, metadata_path=meta_path, kind="temp_actor")

        # 1) Reopen via .ora store WITHOUT passing frame_size -> restores (35, 42) and both layers
        reopened_ora, restored = open_painting(png_bytes, "temp_actor", project_root=self.root)
        self.assertTrue(restored)
        self.assertEqual(reopened_ora.frame_size, (35, 42))
        self.assertEqual(len(reopened_ora.layers), 2)

        # 2) Reopen using ONLY .mclayers.json (e.g. without .ora cache) -> still restores (35, 42)
        reopened_meta, restored_meta = open_painting(png_bytes, "temp_actor", metadata_path=meta_path)
        self.assertFalse(restored_meta)
        self.assertEqual(reopened_meta.frame_size, (35, 42))
        data = load_mclayers_json(meta_path)
        self.assertEqual((data["frame_width"], data["frame_height"]), (35, 42))

    def test_legacy_mclayers_json_loads_cleanly_and_preserves_extra_keys(self):
        legacy_path = self.root / "props/lantern.mclayers.json"
        legacy_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_path.write_text(json.dumps({"version": 1, "custom_tag": "cozy"}), encoding="utf-8")

        loaded = load_mclayers_json(legacy_path)
        self.assertEqual(loaded["custom_tag"], "cozy")
        self.assertIsNone(extract_mclayers_frame_size(loaded, 64, 32))

        # Opening a prop PNG with a legacy sidecar missing frame_width/height does not crash
        payload = encode_png(Image.new("RGBA", (48, 32), GREEN))
        doc, _ = open_painting(payload, "prop", metadata_path=legacy_path)
        self.assertEqual(doc.frame_size, (48, 32))

        # Saving updates frame_width/frame_height while preserving legacy custom keys
        custom_doc = blank_painting("prop", 96, 32, frame_size=(48, 32))
        save_mclayers_json(legacy_path, custom_doc, kind="prop")
        upgraded = load_mclayers_json(legacy_path)
        self.assertEqual(upgraded["custom_tag"], "cozy")
        self.assertEqual((upgraded["frame_width"], upgraded["frame_height"]), (48, 32))


class PainterCustomAndFocusTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        apply_theme(cls.application)

    def setUp(self):
        self.dialogs = []

    def tearDown(self):
        for dialog in self.dialogs:
            if isValid(dialog):
                dialog.document.mark_saved()
                dialog.done(QDialog.DialogCode.Rejected)
                dialog.deleteLater()
        self.application.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_focus_row_and_reference_frame_preload_onion_guide_without_dirtying_export(self):
        # 5-row sprite sheet (64x160): paint red marker inside base idle frame 0
        sheet = Image.new("RGBA", (64, 160), (0, 0, 0, 0))
        sheet.putpixel((4, 6), RED)
        doc = PixelDocument.from_image(sheet, frame=(16, 32), name="Sprite")

        dialog = PixelPainterDialog(
            doc,
            kind="sprite",
            title="Draw New Pose Row",
            focus_row=4,
            reference_frame=0,
        )
        self.dialogs.append(dialog)
        dialog.show()
        self.application.processEvents()

        # Active frame is row 4 col 0 (frame 16), onion skin enabled, not marked modified
        self.assertEqual(dialog.canvas.active_frame, 16)
        self.assertTrue(dialog.actions["onion"].isChecked())
        self.assertFalse(dialog.document.modified)
        self.assertGreaterEqual(dialog.canvas.zoom, 6)

        # Locked reference layer tiles frame 0 across every column in row 4
        ref_layers = [layer for layer in dialog.document.layers if layer.reference]
        self.assertEqual(len(ref_layers), 1)
        ref = ref_layers[0]
        self.assertTrue(ref.locked)
        for col in range(4):
            self.assertEqual(ref.image.getpixel((col * 16 + 4, 4 * 32 + 6)), RED)
        # Reference guide never leaks into the flattened game PNG
        self.assertTrue(dialog.save())
        with Image.open(io.BytesIO(dialog.result_png)) as saved:
            rgba = saved.convert("RGBA")
            self.assertEqual(rgba.getpixel((4, 6)), RED)
            self.assertEqual(rgba.getpixel((4, 4 * 32 + 6))[3], 0)

    def test_custom_prop_and_temp_actor_sheets_open_animate_and_add_rows(self):
        prop_doc = blank_painting("prop", 192, 32, frame_size=(48, 32))
        dialog = PixelPainterDialog(prop_doc, kind="prop", title="Paint Boat Prop")
        self.dialogs.append(dialog)
        self.assertTrue(dialog.actions["add_row"].isEnabled())
        self.assertFalse(dialog.actions["remove_row"].isEnabled())
        self.assertTrue(dialog.preview.timer.isActive())
        self.assertIn("48 × 32", dialog.preview.caption.text())

        dialog.actions["add_row"].trigger()
        self.assertEqual(dialog.document.height, 64)
        self.assertTrue(dialog.actions["remove_row"].isEnabled())

        actor_doc = blank_painting("temp_actor", 140, 42, frame_size=(35, 42))
        actor_dlg = PixelPainterDialog(actor_doc, kind="temp_actor", title="Paint Bear Cameo")
        self.dialogs.append(actor_dlg)
        self.assertIn("35 × 42", actor_dlg.preview.caption.text())
        self.assertTrue(actor_dlg.actions["add_row"].isEnabled())
        actor_dlg.actions["add_row"].trigger()
        self.assertEqual(actor_dlg.document.height, 84)


if __name__ == "__main__":
    unittest.main()
