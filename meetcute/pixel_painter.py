"""Paint portraits, sprites and tilesheets pixel by pixel, in layers.

The window edits a ``PixelDocument`` and returns the flattened PNG; callers store
it and its layer file in the project. Nothing is drawn or generated for the
creator: every pixel comes from their own strokes or images they bring in.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image
from PySide6.QtCore import QEvent, QPointF, QTimer, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QLineEdit, QMenuBar, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox,
    QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from meetcute_core.pixel_document import PixelError
from meetcute_core.pixel_sheets import MAX_TILESHEET_SIDE, SheetError, encode_png, open_png, sheet_spec
from meetcute_core.pixel_tools import LABELS, PixelTools
from .pixel_canvas import ZOOM_LEVELS, PixelCanvas, image_from_qimage, qimage_from_image
from .pixel_panels import TOOL_NAMES, ColorPanel, LayerPanel, PreviewPanel, SwatchButton, ToolStrip, format_hex
from .skin import COLORS
from .widgets import button, label

__all__ = ["PixelPainterDialog", "choose_tilesheet_size", "image_from_qimage", "qimage_from_image"]

TIP = ("Left button paints, right button paints the second color. Alt-click picks a color, "
       "Shift-click draws a straight line, and Space-drag moves around.")
ROW_NAMES = {
    "portrait": "expression row",
    "sprite": "frame row",
    "tilesheet": "tile row",
    "furniture": "tile row",
    "prop": "frame row",
    "temp_actor": "frame row",
}
_CUSTOM_SHEET_KINDS = {"prop", "temp_actor"}


class _CustomSheetPreviewPanel(PreviewPanel):
    """Animated row preview for custom-sized prop and temp_actor sheets."""

    def __init__(self, document, kind, parent=None):
        super().__init__(document, kind, parent)
        animated = document.frame_count > 1
        self.play.setVisible(animated)
        self.speed.setVisible(animated)
        self.refresh()

    def _frames(self):
        document = self.document
        if document.frame_count <= 1:
            return [None]
        columns = document.frame_columns
        if columns > 1:
            start = min(self.frame, document.frame_count - 1) // columns * columns
            return list(range(start, start + columns))
        return list(range(document.frame_count))

    def _caption(self):
        document = self.document
        fw, fh = document.frame_size
        if not self.framed:
            return f"Whole sheet · {document.width} × {document.height}"
        index = min(self.frame, document.frame_count - 1)
        columns = document.frame_columns
        row = index // columns
        start = row * columns
        end = start + columns - 1
        noun = "Prop" if self.kind == "prop" else "Actor"
        return f"{noun} row {row} · frames {start}–{end} ({fw} × {fh})"

    def update_timer(self, *_):
        animated = self.document.frame_count > 1
        self.play.setVisible(animated)
        self.speed.setVisible(animated)
        playing = animated and self.play.isChecked() and len(self.images) > 1
        if playing:
            self.timer.start(round(1000 / self.speed.value()))
        else:
            self.timer.stop()
            self.step = 0
            self.view.update()


class PixelPainterDialog(QDialog):
    def __init__(self, document, *, kind, title, context="", save_text="Save to project",
                 max_bytes=None, validate=None, references=(),
                 focus_row=None, focus_frame=None, reference_frame=None,
                 art_brief="", parent=None):
        super().__init__(parent)
        self.document, self.kind = document, kind
        self.tools = PixelTools(document)
        self.max_bytes, self.validate = max_bytes, validate
        self.result_png = None
        self.actions = {}
        self.reference_actions = []
        self._frame_clip = None
        self._clipboard = None
        self._fitted = False
        self._art_brief = (art_brief or "").strip()
        total_rows = max(1, document.height // document.frame_size[1])
        self._focus_row = focus_row if (type(focus_row) is int and 0 <= focus_row < total_rows) else None
        self._focus_frame = (focus_frame if type(focus_frame) is int
                             and 0 <= focus_frame < document.frame_count else None)
        if self._focus_frame is not None:
            self._focus_row = self._focus_frame // document.frame_columns
        self._reference_frame = (
            reference_frame
            if (type(reference_frame) is int and 0 <= reference_frame < document.frame_count)
            else None
        )
        self.setWindowTitle(f"{title} — MEETC#TE")
        self.setMinimumSize(1000, 700)
        self.resize(1280, 860)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 6, 18, 10)
        root.setSpacing(6)
        self.menu_bar = QMenuBar(self)
        self.menu_bar.setNativeMenuBar(False)
        root.setMenuBar(self.menu_bar)
        header = QHBoxLayout()
        header.addWidget(label(title, "profileName"))
        header.addStretch()
        if context:
            header.addWidget(label(context, "muted"))
        root.addLayout(header)

        self.art_brief_banner = QFrame()
        self.art_brief_banner.setObjectName("artBriefBanner")
        self.art_brief_banner.setStyleSheet(
            f"QFrame#artBriefBanner {{ background: {COLORS['gold_soft']}; "
            f"border: 1px solid {COLORS['gold']}; border-radius: 6px; }}"
            "QFrame#artBriefBanner QLabel { background: transparent; }"
        )
        brief_lay = QHBoxLayout(self.art_brief_banner)
        brief_lay.setContentsMargins(10, 6, 10, 6)
        brief_lay.setSpacing(6)
        self.art_brief_label = label("", "fieldLabel", True)
        self.art_brief_label.setStyleSheet(f"color: {COLORS['text']}; font-size: 12px;")
        self.art_brief_label.setAccessibleName("AI Art Brief")
        brief_lay.addWidget(self.art_brief_label, 1)
        root.addWidget(self.art_brief_banner)
        self.set_art_brief(self._art_brief)

        self.notice = label(TIP, "hint", True)
        self.notice.setAccessibleName("Painter status")
        root.addWidget(self.notice)

        self.canvas = PixelCanvas(document, self.tools)
        self.tool_strip = ToolStrip()
        self.color_panel = ColorPanel(document, self.tools)
        self.layer_panel = LayerPanel(document)
        self.preview = (
            _CustomSheetPreviewPanel(document, kind)
            if kind in _CUSTOM_SHEET_KINDS
            else PreviewPanel(document, kind)
        )

        body = QHBoxLayout()
        body.setSpacing(14)
        left = QVBoxLayout()
        left.addWidget(self.tool_strip)
        left.addStretch()
        body.addLayout(left)
        center = QVBoxLayout()
        center.setSpacing(6)
        center.addLayout(self._build_options())
        self.scroll = QScrollArea()
        self.scroll.setObjectName("painterCanvasArea")
        self.scroll.setWidget(self.canvas)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setWidgetResizable(False)
        center.addWidget(self.scroll, 1)
        center.addLayout(self._build_status())
        body.addLayout(center, 1)
        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 6, 0)
        side_layout.setSpacing(6)
        for panel in (self.preview, self.color_panel, self.layer_panel):
            side_layout.addWidget(panel)
        side_layout.addStretch()
        side_scroll = QScrollArea()
        side_scroll.setObjectName("painterSide")
        side_scroll.setWidget(side)
        side_scroll.setWidgetResizable(True)
        side_scroll.setFixedWidth(max(268, min(292, side.sizeHint().width() + 24)))
        side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.side_scroll = side_scroll
        body.addWidget(side_scroll)
        root.addLayout(body, 1)

        footer = QHBoxLayout()
        footer.addWidget(label("Only visible, non-reference layers become the sheet. Your layers stay in the project for next time.", "hint", True), 1)
        footer.addWidget(button("Cancel", self.reject, "quiet"))
        self.save_button = button(save_text, self.save, "primary")
        footer.addWidget(self.save_button)
        root.addLayout(footer)

        self._build_menus(references)

        for widget in self.findChildren(QPushButton):
            widget.setAutoDefault(False)
            widget.setDefault(False)
        self.tool_strip.selected.connect(self.set_tool)
        self.canvas.edited.connect(self.sync)
        self.canvas.message.connect(lambda text: self.show_message(text, error=True))
        self.canvas.colors_changed.connect(self.color_panel.refresh_colors)
        self.canvas.frame_changed.connect(self.frame_changed)
        self.canvas.hovered.connect(self.show_position)
        self.canvas.left.connect(lambda: self.position.setText(""))
        self.canvas.zoom_requested.connect(self.zoom_at)
        self.canvas.pan_requested.connect(self.pan)
        self.color_panel.colors_changed.connect(self.canvas.update)
        self.color_panel.edited.connect(self.sync)
        self.color_panel.message.connect(lambda text: self.show_message(text, error=not text.startswith("Replaced ")))
        self.layer_panel.edited.connect(self.sync)
        self._opacity_sheet_timer = QTimer(self)
        self._opacity_sheet_timer.setSingleShot(True)
        self._opacity_sheet_timer.setInterval(150)
        self._opacity_sheet_timer.timeout.connect(self.color_panel.refresh_sheet)
        self.layer_panel.opacity_changed.connect(self.sync_opacity)
        self.layer_panel.opacity.sliderReleased.connect(self._flush_opacity_sheet)
        self.layer_panel.message.connect(lambda text: self.show_message(text, error=True))
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self.set_tool("pencil")
        self.show_message(TIP)
        if self._focus_row is not None:
            focus_frame = self._focus_row * self.document.frame_columns
            self.canvas.set_active_frame(self._focus_frame if self._focus_frame is not None else focus_frame)
        if self._reference_frame is not None:
            self._preload_reference_frame(self._reference_frame, target_row=self._focus_row)
        self.frame_changed(self.canvas.active_frame)
        self.sync()

    def set_art_brief(self, text: str) -> None:
        cleaned = (text or "").strip()
        self._art_brief = cleaned
        self.art_brief_label.setText(f"AI Art Brief: {cleaned}" if cleaned else "")
        self.art_brief_banner.setVisible(bool(cleaned))

    def art_brief(self) -> str:
        return self._art_brief

    def _preload_reference_frame(self, frame_index, *, target_row=None):
        """Tile a reference frame across ``target_row`` as a locked, onion-skinned guide."""
        document = self.document
        if not 0 <= frame_index < document.frame_count:
            return
        was_modified = document.modified
        crop = document.composite(document.frame_box(frame_index), include_reference=False)
        guide = Image.new("RGBA", (document.width, document.height), (0, 0, 0, 0))
        fw, fh = document.frame_size
        columns = document.frame_columns
        row = target_row if target_row is not None else self.canvas.active_frame // max(1, columns)
        top = row * fh
        for col in range(columns):
            guide.paste(crop, (col * fw, top))
        try:
            document.add_reference(guide, f"Pose guide (frame {frame_index})")
        except PixelError:
            return
        if not was_modified:
            document.mark_saved()
        if document.frame_count > 1 and "onion" in self.actions:
            self.actions["onion"].setChecked(True)

    def focus_on_row(self, row):
        """Zoom and scroll the canvas so ``row`` is centered and comfortable to paint."""
        document = self.document
        total_rows = max(1, document.height // document.frame_size[1])
        if type(row) is not int or not 0 <= row < total_rows:
            return
        fw, fh = document.frame_size
        self.canvas.set_active_frame(row * document.frame_columns)
        viewport = self.scroll.viewport().size()
        avail_w = max(240, viewport.width() - 16)
        avail_h = max(180, viewport.height() - 16)
        fitting = [
            level for level in ZOOM_LEVELS
            if document.width * level <= avail_w and fh * level <= avail_h
        ]
        target_zoom = fitting[-1] if fitting else ZOOM_LEVELS[0]
        self.set_zoom(target_zoom)
        row_top = row * fh * self.canvas.zoom
        row_height = fh * self.canvas.zoom
        vertical = self.scroll.verticalScrollBar()
        target_y = max(0, row_top - max(0, (viewport.height() - row_height) // 2))
        vertical.setValue(min(vertical.maximum(), target_y))



    def _build_options(self):
        row = QHBoxLayout()
        row.setSpacing(12)
        self.brush_label = label("Brush", "hint")
        row.addWidget(self.brush_label)
        self.brush = QSpinBox()
        self.brush.setRange(1, 8)
        self.brush.setSuffix(" px")
        self.brush.setAccessibleName("Brush size")
        self.brush.valueChanged.connect(lambda value: setattr(self.tools, "brush", value))
        row.addWidget(self.brush)
        self.filled = QCheckBox("Filled")
        self.filled.toggled.connect(lambda checked: setattr(self.tools, "filled", checked))
        row.addWidget(self.filled)
        self.contiguous = QCheckBox("Connected area only")
        self.contiguous.setChecked(True)
        self.contiguous.setToolTip("Off: fill every pixel of the clicked color on this layer.")
        self.contiguous.toggled.connect(lambda checked: setattr(self.tools, "contiguous", checked))
        row.addWidget(self.contiguous)
        row.addStretch()
        self.toggle_row = row
        return row

    def _build_status(self):
        row = QHBoxLayout()
        self.position = label("", "hint")
        self.position.setMinimumWidth(260)
        row.addWidget(self.position)
        self.frame_label = label("", "hint")
        row.addWidget(self.frame_label, 1)
        self.zoom = QComboBox()
        self.zoom.setAccessibleName("Zoom")
        for level in ZOOM_LEVELS:
            self.zoom.addItem(f"{level * 100}%", level)
        self.zoom.currentIndexChanged.connect(lambda index: self.set_zoom(self.zoom.itemData(index)))
        row.addWidget(self.zoom)
        return row

    def _action(self, name, text, callback=None, shortcuts=(), *, checkable=False, checked=False, menu=None):
        action = QAction(text, self)
        action.setObjectName("painter_" + name)
        if shortcuts:
            action.setShortcuts([QKeySequence(shortcut) for shortcut in shortcuts])
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        if checkable:
            action.setCheckable(True)
            action.setChecked(checked)
            if callback is not None:
                action.toggled.connect(callback)
        elif callback is not None:
            action.triggered.connect(lambda checked=False: callback())
        self.addAction(action)
        if menu is not None:
            menu.addAction(action)
        self.actions[name] = action
        return action

    def _build_menus(self, references):
        bar = self.menu_bar
        edit = bar.addMenu("&Edit")
        self._action("undo", "Undo", self.undo, [QKeySequence.StandardKey.Undo], menu=edit)
        self._action("redo", "Redo", self.redo, ["Ctrl+Shift+Z", "Ctrl+Y"], menu=edit)
        edit.addSeparator()
        self._action("cut", "Cut", self.cut, [QKeySequence.StandardKey.Cut], menu=edit)
        self._action("copy", "Copy", self.copy, [QKeySequence.StandardKey.Copy], menu=edit)
        self._action("paste", "Paste", self.paste, [QKeySequence.StandardKey.Paste], menu=edit)
        self._action("delete", "Delete pixels", self.delete, ["Del", "Backspace"], menu=edit)
        edit.addSeparator()
        self._action("select_all", "Select all", self.select_all, [QKeySequence.StandardKey.SelectAll], menu=edit)
        self._action("deselect", "Deselect", self.deselect, ["Ctrl+D"], menu=edit)
        self._action("place", "Place moved pixels\tEnter", self.place, menu=edit)

        tools = bar.addMenu("&Tools")
        for name, (caption, key) in TOOL_NAMES.items():
            self._action("tool_" + name, caption, lambda n=name: self.set_tool(n), [key], menu=tools)
        tools.addSeparator()
        self._action("swap", "Swap colors", self.color_panel.swap, ["X"], menu=tools)
        self._action("brush_smaller", "Smaller brush", lambda: self.brush.setValue(self.brush.value() - 1), ["["], menu=tools)
        self._action("brush_larger", "Larger brush", lambda: self.brush.setValue(self.brush.value() + 1), ["]"], menu=tools)
        self._action("mirror", "Mirror drawing in each frame", self.set_mirror, ["Shift+M"], checkable=True, menu=tools)

        frame = bar.addMenu("F&rame")
        self._action("select_frame", "Select frame", self.select_frame, ["F"], menu=frame)
        self._action("previous_frame", "Previous frame", lambda: self.step_frame(-1), [","], menu=frame)
        self._action("next_frame", "Next frame", lambda: self.step_frame(1), ["."], menu=frame)
        frame.addSeparator()
        self._action("copy_frame", "Copy frame", self.copy_frame, ["Ctrl+Shift+C"], menu=frame)
        self._action("paste_frame", "Paste into frame", self.paste_frame, ["Ctrl+Shift+V"], menu=frame)
        self._action("flip_horizontal", "Flip horizontally", lambda: self.flip(True), ["Shift+H"], menu=frame)
        self._action("flip_vertical", "Flip vertically", lambda: self.flip(False), ["Shift+V"], menu=frame)
        self._action("clear_frame", "Clear frame", self.clear_frame, menu=frame)
        frame.addSeparator()
        self._action("all_layers", "Frame tools change all layers", checkable=True, menu=frame)

        layer = bar.addMenu("&Layer")
        self._action("new_layer", "New layer", lambda: self.layer_panel.run(self.document.add_layer), ["Ctrl+Shift+N"], menu=layer)
        self._action("duplicate_layer", "Duplicate layer", lambda: self.layer_panel.run(self.document.duplicate_layer), menu=layer)
        self._action("delete_layer", "Delete layer", lambda: self.layer_panel.run(self.document.delete_layer), menu=layer)
        self._action("merge_down", "Merge down", lambda: self.layer_panel.run(self.document.merge_down), ["Ctrl+E"], menu=layer)
        layer.addSeparator()
        self._action("reference_file", "Reference image from a PNG…", self.add_reference_file, menu=layer)
        for caption, loader in references:
            action = QAction(f"Reference: {caption}", self)
            action.triggered.connect(lambda checked=False, c=caption, load=loader: self.add_reference(c, load))
            layer.addAction(action)
            self.reference_actions.append(action)

        sheet = bar.addMenu("&Sheet")
        noun = ROW_NAMES[self.kind]
        self._action("add_row", f"Add {noun}", lambda: self.change_rows(1), menu=sheet)
        self._action("remove_row", f"Remove last {noun}", lambda: self.change_rows(-1), menu=sheet)

        view = bar.addMenu("&View")
        self._action("zoom_in", "Zoom in", lambda: self.step_zoom(1), [QKeySequence.StandardKey.ZoomIn, "Ctrl+="], menu=view)
        self._action("zoom_out", "Zoom out", lambda: self.step_zoom(-1), [QKeySequence.StandardKey.ZoomOut], menu=view)
        self._action("fit", "Fit sheet", self.fit, ["Ctrl+0"], menu=view)
        view.addSeparator()
        self._action("pixel_grid", "Pixel grid", self.set_pixel_grid, checkable=True, checked=True, menu=view)
        self._action("frame_grid", "Frame grid", self.set_frame_grid, checkable=True, checked=True, menu=view)
        self._action("onion", "Onion skin", self.set_onion, ["Shift+O"], checkable=True, menu=view)
        self._action("dark", "Dark background", self.set_dark, checkable=True, menu=view)
        for name, label_text in (("undo", "Undo"), ("redo", "Redo"), ("mirror", "Mirror"), ("onion", "Onion skin")):
            self.actions[name].setIconText(label_text)
        self.undo_button = QToolButton()
        self.undo_button.setObjectName("painterToggle")
        self.undo_button.setDefaultAction(self.actions["undo"])
        self.redo_button = QToolButton()
        self.redo_button.setObjectName("painterToggle")
        self.redo_button.setDefaultAction(self.actions["redo"])
        self.toggle_row.addWidget(self.undo_button)
        self.toggle_row.addWidget(self.redo_button)
        for name, attr in (("mirror", "mirror_button"), ("onion", "onion_button")):
            toggle = QToolButton()
            toggle.setObjectName("painterToggle")
            toggle.setDefaultAction(self.actions[name])
            setattr(self, attr, toggle)
            self.toggle_row.insertWidget(self.toggle_row.count() - 3, toggle)



    def sync(self):
        self.canvas.refresh()
        self.layer_panel.refresh()
        self.color_panel.refresh()
        self.preview.refresh()
        self.update_actions()

    def _flush_opacity_sheet(self):
        self._opacity_sheet_timer.stop()
        self.color_panel.refresh_sheet()

    def sync_opacity(self):
        """Refresh canvas, preview, and undo actions; debounce sheet-color rescans off slider drags."""
        self.canvas.refresh()
        self.preview.refresh()
        if self.layer_panel.opacity.isSliderDown():
            self._opacity_sheet_timer.stop()
        else:
            self._opacity_sheet_timer.start()
        self.update_actions()

    def update_actions(self):
        document = self.document
        undo, redo = self.actions["undo"], self.actions["redo"]
        undo.setEnabled(document.can_undo or document.floating)
        redo.setEnabled(document.can_redo)
        undo_text = f"Undo {document.undo_label}" if document.undo_label else "Undo"
        redo_text = f"Redo {document.redo_label}" if document.redo_label else "Redo"
        undo.setText(undo_text)
        undo.setToolTip(undo_text)
        undo.setIconText("Undo")
        redo.setText(redo_text)
        redo.setToolTip(redo_text)
        redo.setIconText("Redo")
        spec = sheet_spec(self.kind, document.width, document.height, frame_size=document.frame_size)
        self.actions["add_row"].setEnabled(spec.can_add_row(document.height))
        self.actions["remove_row"].setEnabled(spec.can_remove_row(document.height))
        framed = document.frame_count > 1
        for name in ("previous_frame", "next_frame", "onion"):
            self.actions[name].setEnabled(framed)
        self.actions["place"].setEnabled(document.floating)
        has_selection = document.selection is not None
        for name in ("cut", "delete", "deselect"):
            self.actions[name].setEnabled(has_selection)
        self.actions["paste_frame"].setEnabled(self._frame_clip is not None)

    def show_message(self, text, *, error=False):
        self.notice.setText(text)
        target_name = "notice" if error else "hint"
        target_tone = "error" if error else ""
        if self.notice.objectName() != target_name or self.notice.property("tone") != target_tone:
            self.notice.setObjectName(target_name)
            self.notice.setProperty("tone", target_tone)
            style = self.notice.style()
            if style is not None:
                style.unpolish(self.notice)
                style.polish(self.notice)
            self.notice.update()

    def run(self, action, *arguments, **keywords):
        """Apply a document command, report refusals, and refresh."""
        self.tools.cancel()
        try:
            result = action(*arguments, **keywords)
        except PixelError as exc:
            self.show_message(str(exc), error=True)
            result = None
        self.sync()
        return result



    def set_tool(self, name):
        if self.document.floating and name != "select":
            self.document.drop_floating()
        self.tools.cancel()
        self.tools.tool = name
        self.tool_strip.set_tool(name)
        shapes = name in ("rectangle", "ellipse")
        self.filled.setVisible(shapes)
        self.contiguous.setVisible(name == "fill")
        brushed = name in ("pencil", "eraser", "line")
        self.brush.setVisible(brushed)
        self.brush_label.setVisible(brushed)
        self.show_message(f"{LABELS[name]} · {TIP}")
        self.sync()

    def set_mirror(self, checked):
        self.tools.mirror = checked
        self.canvas.update()
        self.show_message("Mirror drawing reflects every stroke inside each frame." if checked else TIP)

    def set_onion(self, checked):
        self.canvas.onion = checked
        self.canvas.update()

    def set_pixel_grid(self, checked):
        self.canvas.pixel_grid = checked
        self.canvas.update()

    def set_frame_grid(self, checked):
        self.canvas.frame_grid = checked
        self.canvas.update()

    def set_dark(self, checked):
        self.canvas.set_scheme("dark" if checked else "light")



    def frame_changed(self, index):
        self.preview.set_frame(index)
        document = self.document
        if document.frame_count > 1:
            column, row = index % document.frame_columns, index // document.frame_columns
            self.frame_label.setText(f"Frame {index} · column {column}, row {row}")
        else:
            self.frame_label.setText(f"{document.width} × {document.height} px")

    def step_frame(self, step):
        count = self.document.frame_count
        if count > 1:
            self.canvas.set_active_frame((self.canvas.active_frame + step) % count)

    def active_frame_box(self):
        return self.document.frame_box(min(self.canvas.active_frame, self.document.frame_count - 1))

    def select_frame(self):
        self.run(self.document.drop_floating)
        self.document.set_selection(self.active_frame_box())
        self.sync()

    def copy_frame(self):
        clip = self.run(self.document.copy_region, self.active_frame_box(), all_layers=self.actions["all_layers"].isChecked())
        if clip is not None:
            self._frame_clip = clip
            self.show_message(f"Copied frame {self.canvas.active_frame}. Choose another frame and Paste into frame.")
            self.update_actions()

    def paste_frame(self):
        if self._frame_clip is None:
            return
        self.run(self.document.paste_region, self._frame_clip, *self.active_frame_box()[:2])

    def flip(self, horizontal):
        document = self.document
        if document.floating:
            self.run(document.flip_floating, horizontal=horizontal)
            return
        box = document.selection or self.active_frame_box()
        self.run(document.flip_region, box, horizontal=horizontal, all_layers=self.actions["all_layers"].isChecked())

    def clear_frame(self):
        self.run(self.document.clear_region, self.active_frame_box(), all_layers=self.actions["all_layers"].isChecked())

    def change_rows(self, step):
        document = self.document
        height = document.height + step * document.frame_size[1]
        self.run(document.resize_height, height)
        self.frame_changed(self.canvas.active_frame)



    def undo(self):
        self.tools.cancel()
        self.document.undo()
        self.sync()

    def redo(self):
        self.tools.cancel()
        self.document.redo()
        self.sync()

    def copy(self):
        document = self.document
        image = document.copy_selection()
        if image is None:
            image = document.active_layer.image.crop(self.active_frame_box())
        self._clipboard = image
        QApplication.clipboard().setImage(qimage_from_image(image))
        self.show_message(f"Copied {image.width} × {image.height} pixels.")

    def cut(self):
        if self.document.selection is None:
            return
        self.copy()
        self.run(self.document.delete_selection)

    def paste(self):
        qimage = QApplication.clipboard().image()
        image = image_from_qimage(qimage) if not qimage.isNull() else self._clipboard
        if image is None:
            self.show_message("Copy some pixels first.")
            return
        document = self.document
        x, y = (document.selection or self.active_frame_box())[:2]
        self.run(document.paste, image, x, y)
        if document.floating:
            self.set_tool("select")
            self.show_message("Drag the pasted pixels into place, then press Enter.")

    def delete(self):
        self.run(self.document.delete_selection)

    def select_all(self):
        self.run(self.document.select_all)

    def deselect(self):
        self.run(self.document.clear_selection)

    def place(self):
        self.run(self.document.drop_floating)



    def add_reference_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a reference image", "", "PNG images (*.png)")
        if path:
            self.add_reference(Path(path).stem, lambda: (open_png(Path(path).read_bytes()), Path(path).stem))

    def add_reference(self, caption, loader):
        try:
            loaded = loader()
        except (SheetError, ValueError, OSError) as exc:
            self.show_message(f"Could not add the reference: {exc}", error=True)
            return
        if not loaded:
            return
        image, name = loaded
        added = self.run(self.document.add_reference, image, name)
        if added is not None:
            self.show_message(f"Added {name} as a faded, locked reference. It helps you trace and never reaches the game.")



    def set_zoom(self, zoom):
        if zoom is None:
            return
        self.canvas.set_zoom(zoom)
        index = self.zoom.findData(self.canvas.zoom)
        if index >= 0 and index != self.zoom.currentIndex():
            blocked = self.zoom.blockSignals(True)
            self.zoom.setCurrentIndex(index)
            self.zoom.blockSignals(blocked)

    def step_zoom(self, step):
        levels = list(ZOOM_LEVELS)
        current = self.canvas.zoom
        if step > 0:
            larger = [level for level in levels if level > current]
            self.set_zoom(larger[0] if larger else levels[-1])
        else:
            smaller = [level for level in levels if level < current]
            self.set_zoom(smaller[-1] if smaller else levels[0])

    def zoom_at(self, step, position):
        old = self.canvas.zoom
        horizontal, vertical = self.scroll.horizontalScrollBar(), self.scroll.verticalScrollBar()
        viewport_point = self.canvas.mapTo(self.scroll.viewport(), position.toPoint())
        pixel = QPointF(position.x() / old, position.y() / old)
        self.step_zoom(step)
        new = self.canvas.zoom
        horizontal.setValue(int(pixel.x() * new - viewport_point.x()))
        vertical.setValue(int(pixel.y() * new - viewport_point.y()))

    def pan(self, delta):
        horizontal, vertical = self.scroll.horizontalScrollBar(), self.scroll.verticalScrollBar()
        horizontal.setValue(horizontal.value() - int(delta.x()))
        vertical.setValue(vertical.value() - int(delta.y()))

    def fit(self):
        viewport = self.scroll.viewport().size()
        document = self.document
        fitting = [level for level in ZOOM_LEVELS
                   if document.width * level <= viewport.width() - 8 and document.height * level <= viewport.height() - 8]
        if not fitting or fitting[-1] < 3:

            fitting = [level for level in ZOOM_LEVELS if document.width * level <= viewport.width() - 8] or [1]
        self.set_zoom(fitting[-1])

    def show_position(self, x, y):
        document = self.document
        if not (0 <= x < document.width and 0 <= y < document.height):
            self.position.setText("")
            return
        color = document.pixel_at(x, y)
        shown = "transparent" if color[3] == 0 else format_hex(color)
        self.position.setText(f"X {x} · Y {y} · {shown}")

    def showEvent(self, event):
        super().showEvent(event)
        if not self._fitted:
            self._fitted = True
            if self._focus_row is not None:
                self.focus_on_row(self._focus_row)
                if self._focus_frame is not None:
                    self.canvas.set_active_frame(self._focus_frame)
                    left, top, right, bottom = self.active_frame_box()
                    z = self.canvas.zoom
                    self.scroll.ensureVisible((left + right) * z // 2, (top + bottom) * z // 2,
                                              self.scroll.viewport().width() // 2,
                                              self.scroll.viewport().height() // 2)
            else:
                self.fit()
            self.canvas.setFocus()



    def _is_text_input(self, widget):
        return isinstance(widget, (QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox, SwatchButton))

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type == QEvent.Type.WindowDeactivate and watched is self:
            self.canvas.set_space_pan(False)
            return False
        if event_type in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) and event.key() == Qt.Key.Key_Space:
            if isinstance(watched, QWidget) and watched.window() is self:
                if self._is_text_input(watched) or self._is_text_input(self.focusWidget()):
                    return False
                if event.isAutoRepeat():
                    return True
                self.canvas.set_space_pan(event_type == QEvent.Type.KeyPress)
                return True
        return super().eventFilter(watched, event)

    def done(self, result):
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.canvas.set_space_pan(False)
        super().done(result)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.document.floating:
                self.place()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            if self.tools.active:
                self.tools.cancel()
                self.sync()
                return
            if self.document.floating:
                self.document.cancel_floating()
                self.sync()
                return
            if self.document.selection is not None:
                self.document.clear_selection()
                self.sync()
                return
        super().keyPressEvent(event)

    def save(self):
        """Flatten, check and accept; the painter stays open when a check fails."""
        self.tools.cancel()
        self.document.drop_floating()
        try:
            payload = encode_png(self.document.flatten(), max_bytes=self.max_bytes)
            if self.validate is not None:
                self.validate(payload)
        except (ValueError, OSError) as exc:
            self.sync()
            self.show_message(str(exc), error=True)
            return False
        self.result_png = payload
        self.document.mark_saved()
        self.accept()
        return True

    def reject(self):
        self.tools.cancel()
        if self.document.modified:
            answer = QMessageBox.question(
                self, "Close without saving?",
                "Your painting has changes that aren't saved to the project. Close and lose them?",
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Discard:
                return
            if self.document.floating:
                self.document.cancel_floating()
        super().reject()


def choose_tilesheet_size(parent=None):
    """Ask how many 16 × 16 tiles a new sheet holds; returns pixels or None."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("New tilesheet — MEETC#TE")
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(22, 20, 22, 18)
    layout.addWidget(label("How big should the new tilesheet be?", "sectionTitle"))
    layout.addWidget(label("Each cell is one 16 × 16 game tile. You can add rows while painting; "
                           "the width stays fixed so tile numbers never shift.", "muted", True))
    form = QFormLayout()
    across, down = QSpinBox(), QSpinBox()
    limit = MAX_TILESHEET_SIDE // 16
    for spin, value in ((across, 8), (down, 8)):
        spin.setRange(1, limit)
        spin.setValue(value)
    across.setAccessibleName("Tiles across")
    down.setAccessibleName("Tiles down")
    form.addRow("Tiles across", across)
    form.addRow("Tiles down", down)
    layout.addLayout(form)
    size = label("", "hint")
    layout.addWidget(size)

    def show_size():
        size.setText(f"{across.value() * 16} × {down.value() * 16} pixels · {across.value() * down.value()} tiles")
    across.valueChanged.connect(show_size)
    down.valueChanged.connect(show_size)
    show_size()
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Start painting")
    buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return across.value() * 16, down.value() * 16
    finally:
        dialog.deleteLater()
