"""An offline item catalog with explicit gift assignments and local-game import."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from PySide6.QtCore import Qt, Signal, QMimeData, QSize, QPoint, QRect, QRectF, QTimer, QEvent
from PySide6.QtGui import QDrag, QIcon, QPainter, QColor, QPen
from PySide6.QtWidgets import (
    QApplication, QWidget, QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QFormLayout,
    QLineEdit, QComboBox, QListWidget, QListWidgetItem, QAbstractItemView,
    QFileDialog, QDialogButtonBox, QCheckBox, QSizePolicy, QPlainTextEdit,
    QStyle, QStyledItemDelegate, QMenu, QToolButton,
)

from meetcute_core.catalog import load_catalog, validate_catalog, CatalogValidationError
from meetcute_core.exporting import ALL_GIFT_TASTES, DEFAULT_GIFT_REACTIONS, GIFT_IDS
from meetcute_core.gift_defaults import vanilla_gift_tastes
from meetcute_core.gift_presets import GIFT_PRESETS, RECOMMENDED_GIFT_PRESET_ID, get_gift_preset
from meetcute_core.validation import MAX_GIFTS_PER_TASTE
from .craft_icons import taste_pixmap
from .widgets import label, button, card
from .item_icons import ItemIconStore, texture_commands
from .schedule_time import install_wheel_guard
from .skin import COLORS
from .wiki_gift_loader import WikiGiftDownload


TASTES = ("love", "like", "dislike", "hate")
GIFT_MIME = "application/x-meetcute-gift-items"
EXPORT_COMMAND = "patch export Data/Objects"
VANILLA_FILE = Path(__file__).resolve().parent.parent / "meetcute_core" / "data" / "vanilla_items.json"


def vanilla_catalog():
    return validate_catalog(json.loads(VANILLA_FILE.read_text(encoding="utf-8")))


def _wrap_tile_lines(text, metrics, max_width, max_lines):
    """Wrap tile text cleanly at word boundaries, eliding only when the line budget runs out."""
    if not text or max_lines <= 0 or max_width <= 0:
        return []
    paragraphs = text.split("\n")
    result = []
    remaining = max_lines
    for p_idx, paragraph in enumerate(paragraphs):
        if remaining <= 0:
            break
        words = paragraph.split()
        if not words:
            continue
        rem_paras = len(paragraphs) - 1 - p_idx
        budget = max(1, remaining - rem_paras)
        para_lines = []
        current = ""
        for w_idx, word in enumerate(words):
            candidate = word if not current else f"{current} {word}"
            if metrics.horizontalAdvance(candidate) <= max_width:
                current = candidate
                continue
            if not current:
                if len(para_lines) + 1 >= budget:
                    para_lines.append(metrics.elidedText(" ".join(words[w_idx:]), Qt.TextElideMode.ElideRight, max_width))
                    break
                para_lines.append(metrics.elidedText(word, Qt.TextElideMode.ElideRight, max_width))
                continue
            if len(para_lines) + 1 >= budget:
                tail = f"{current} " + " ".join(words[w_idx:])
                para_lines.append(metrics.elidedText(tail, Qt.TextElideMode.ElideRight, max_width))
                current = ""
                break
            para_lines.append(current)
            if metrics.horizontalAdvance(word) > max_width:
                if len(para_lines) + 1 >= budget:
                    para_lines.append(metrics.elidedText(" ".join(words[w_idx:]), Qt.TextElideMode.ElideRight, max_width))
                    current = ""
                    break
                para_lines.append(metrics.elidedText(word, Qt.TextElideMode.ElideRight, max_width))
                current = ""
            else:
                current = word
        if current and len(para_lines) < budget:
            if metrics.horizontalAdvance(current) > max_width:
                current = metrics.elidedText(current, Qt.TextElideMode.ElideRight, max_width)
            para_lines.append(current)
        result.extend(para_lines)
        remaining -= len(para_lines)
    return result


class GiftTileDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return self.parent().gridSize() - QSize(4, 4)

    def paint(self, painter, option, index):
        view = self.parent()
        rect = option.rect
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)

        painter.save()
        if selected or hovered:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            bg = QColor(COLORS["selected"] if selected else COLORS["hover"])
            painter.setBrush(bg)
            if selected:
                painter.setPen(QPen(QColor(COLORS["cedar_button"]), 1))
                painter.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), 4.0, 4.0)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(QRectF(rect), 4.0, 4.0)

        icon_size = view.iconSize()
        top_pad = 4
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            mode = (
                QIcon.Mode.Disabled if not enabled
                else QIcon.Mode.Selected if selected
                else QIcon.Mode.Normal
            )
            dpr = max(1.0, float(view.devicePixelRatioF()))
            pixmap = icon.pixmap(icon_size, dpr, mode)
            if not pixmap.isNull():
                logical = pixmap.deviceIndependentSize()
                pw = min(icon_size.width(), int(round(logical.width())))
                ph = min(icon_size.height(), int(round(logical.height())))
                ix = rect.left() + (rect.width() - pw) // 2
                iy = rect.top() + top_pad + (icon_size.height() - ph) // 2
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
                painter.drawPixmap(QRect(ix, iy, pw, ph), pixmap)

        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        if text:
            painter.setFont(option.font)
            metrics = painter.fontMetrics()
            max_lines = 3 if getattr(view, "taste", None) else 2
            text_x = rect.left() + 3
            text_w = max(8, rect.width() - 6)
            text_y = rect.top() + top_pad + icon_size.height() + 3
            line_h = metrics.lineSpacing()
            lines = _wrap_tile_lines(text, metrics, text_w, max_lines)
            if not enabled:
                color = QColor(COLORS["disabled"])
            elif selected:
                color = QColor(COLORS["text"])
            else:
                fg = index.data(Qt.ItemDataRole.ForegroundRole)
                color = fg.color() if hasattr(fg, "color") else (fg if isinstance(fg, QColor) else QColor(COLORS["text"]))
            painter.setPen(color)
            for idx, line_text in enumerate(lines):
                line_rect = QRect(text_x, text_y + idx * line_h, text_w, line_h)
                if line_rect.top() > rect.bottom():
                    break
                painter.drawText(line_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, line_text)
        painter.restore()


class GiftList(QListWidget):
    """Only accept item drags originating from this character's gift editor."""
    def __init__(self, page, taste=None):
        super().__init__()
        self.page, self.taste = page, taste
        self.drop_area = None
        self.setAccessibleName((taste.title() + " gifts") if taste else "Available gift items")
        self.setObjectName("giftTiles")
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setMovement(QListWidget.Movement.Static)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setIconSize(QSize(32, 32))
        self.setGridSize(QSize(84, 86))
        self.setItemDelegate(GiftTileDelegate(self))
        self.setWordWrap(True)
        self.setSpacing(0)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)


        self.viewport().setAcceptDrops(True)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMinimumHeight(100)
        self.setMinimumWidth(100)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.itemSelectionChanged.connect(lambda: self.page.select_list(self))

    def sizeHint(self):
        return QSize(200, max(100, self.minimumHeight()))

    def set_drop_area(self, widget):
        """Accept the same gift drop over the panel heading and margins."""
        self.drop_area = widget
        widget.setAcceptDrops(True)
        widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self.drop_area:
            handler = {
                QEvent.Type.DragEnter: self.dragEnterEvent,
                QEvent.Type.DragMove: self.dragMoveEvent,
                QEvent.Type.DragLeave: self.dragLeaveEvent,
                QEvent.Type.Drop: self.dropEvent,
            }.get(event.type())
            if handler:
                handler(event)
                return True
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_tiles()

    def fit_tiles(self):
        """Fit whole columns and a readable first row inside each gift panel."""

        margins = self.contentsMargins()
        width = max(1, self.viewport().width() - margins.left() - margins.right() - 2)
        compact = width < 240 or self.viewport().height() < 180
        icon_size = 24 if compact else 32
        target_col = 92 if width >= 260 else 86
        columns = max(2, width // target_col) if width >= 156 else max(1, width // 78)
        cell_width = min(108, width // columns)

        lines = 3 if self.taste else 2
        cell_height = icon_size + lines * self.fontMetrics().lineSpacing() + 14
        grid = QSize(cell_width, cell_height)
        if self.iconSize().width() != icon_size:
            self.setIconSize(QSize(icon_size, icon_size))
        if self.gridSize() != grid:
            self.setGridSize(grid)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.count():
            painter = QPainter(self.viewport())
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(self.viewport().rect().adjusted(12, 12, -12, -12), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             "Drop gifts here" if self.taste else "No matching items")
            painter.end()

    def drop_feedback(self, active):
        for widget in (self, self.drop_area):
            if widget is not None and widget.property("dropTarget") != active:
                widget.setProperty("dropTarget", active)
                widget.style().unpolish(widget)
                widget.style().polish(widget)
                widget.update()
        self.viewport().update()

    def selected_values(self):
        return [item.data(Qt.ItemDataRole.UserRole) for item in self.selectedItems()]

    def startDrag(self, actions):
        values = self.selected_values()
        if not values:
            return
        mime = QMimeData()
        mime.setData(GIFT_MIME, json.dumps(values).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        selected = self.selectedItems()[0]
        drag.setPixmap(selected.icon().pixmap(self.iconSize()))
        drag.setHotSpot(QPoint(self.iconSize().width() // 2, self.iconSize().height() // 2))

        try:
            drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction, Qt.DropAction.MoveAction)
        finally:
            for target in [self.page.library, *self.page.lists.values()]:
                target.drop_feedback(False)

    def accepts(self, event):
        source = event.source()
        return (
            isinstance(source, GiftList)
            and source is not self
            and source.page is self.page
            and event.mimeData().hasFormat(GIFT_MIME)
        )

    def dragEnterEvent(self, event):
        self.drop_feedback(self.accepts(event))
        event.acceptProposedAction() if self.accepts(event) else event.ignore()

    def dragMoveEvent(self, event):
        event.acceptProposedAction() if self.accepts(event) else event.ignore()

    def dragLeaveEvent(self, event):
        self.drop_feedback(False)
        event.accept()

    def dropEvent(self, event):
        self.drop_feedback(False)
        if not self.accepts(event):
            event.ignore()
            return
        try:
            values = json.loads(bytes(event.mimeData().data(GIFT_MIME)))
            allowed = {self.page.key(event.source().item(row).data(Qt.ItemDataRole.UserRole)) for row in range(event.source().count())}
            if not isinstance(values, list) or any(not isinstance(value, str) or self.page.key(value) not in allowed for value in values):
                raise ValueError("Unknown dragged item")
            if self.page.assign_items(values, self.taste):
                event.setDropAction(Qt.DropAction.MoveAction)
                event.accept()
            else:
                event.ignore()
        except (ValueError, TypeError):
            event.ignore()

    def keyPressEvent(self, event):
        if event.modifiers() == Qt.KeyboardModifier.NoModifier:
            values = self.selected_values()
            if values:
                shortcut = {
                    Qt.Key.Key_1: "love",
                    Qt.Key.Key_2: "like",
                    Qt.Key.Key_3: "dislike",
                    Qt.Key.Key_4: "hate",
                }.get(event.key())
                if shortcut is not None:
                    self.page.assign_items(values, shortcut)
                    event.accept()
                    return
                if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                    self.page.assign_items(values, None)
                    event.accept()
                    return
        super().keyPressEvent(event)


class GameImportDialog(QDialog):
    """Use Content Patcher's supported export instead of parsing mod source files."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.catalog = None
        self.setWindowTitle("Load items from my game")
        self.setMinimumSize(680, 650)
        self.resize(700, 700)
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 25, 28, 25)
        root.setSpacing(17)
        root.addWidget(label("Bring your valley with you.", "title"))
        root.addWidget(label("Import the object items from your modded game, including mod additions.", "muted", True))
        instructions, content = card()
        for title, detail in [
            ("1. Open your game through SMAPI", "Use Stardew Valley 1.6 with Content Patcher and your usual mods. Load the save whose items you want to use."),
            ("2. Export the current item data", "Paste this command into the SMAPI console and press Enter. Content Patcher will print the exported file's location."),
        ]:
            content.addWidget(label(title, "sectionTitle"))
            content.addWidget(label(detail, "muted", True))
        command_row = QHBoxLayout()
        self.command = QLineEdit(EXPORT_COMMAND)
        self.command.setReadOnly(True)
        self.command.setMinimumHeight(37)
        self.command.setAccessibleName("SMAPI item export command")
        command_row.addWidget(self.command, 1)
        copy = button("Copy command", self.copy_command)
        copy.setMinimumHeight(35)
        command_row.addWidget(copy)
        content.addLayout(command_row)
        content.addWidget(label("3. Choose the exported JSON", "sectionTitle"))
        content.addWidget(label("Select Data_Objects.json in your game's “patch export” folder. You can also select the game folder to find that file.", "muted", True))
        choices = QHBoxLayout()
        choose = button("Choose exported JSON…", self.choose_export, "primary")
        find = button("Find in game folder…", self.choose_game_folder)
        for control in (choose, find):
            control.setMinimumHeight(35)
            choices.addWidget(control)
        content.addLayout(choices)
        root.addWidget(instructions)
        self.status = label("", "muted", True)
        root.addWidget(self.status)
        root.addWidget(label("This reads an exported snapshot; it does not install mods or edit your game. Export again after changing mods or when save-dependent items change. Item names and IDs stay with this project.", "hint", True))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def copy_command(self):
        QApplication.clipboard().setText(EXPORT_COMMAND)
        self.status.setText("Command copied. Paste it into the SMAPI console.")

    def choose_export(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose Content Patcher's Data_Objects.json", "", "Item data (*.json)")
        if path:
            self.import_path(path)

    def choose_game_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose your Stardew Valley game folder")
        if not folder:
            return
        root = Path(folder)

        candidates = [root / "patch export" / "Data_Objects.json", root / "Contents" / "MacOS" / "patch export" / "Data_Objects.json", root / "Stardew Valley.app" / "Contents" / "MacOS" / "patch export" / "Data_Objects.json", root / "Data_Objects.json"]
        found = [path for path in candidates if path.is_file()]
        if len(found) == 1:
            self.import_path(found[0])
        elif len(found) > 1:
            self.status.setText("Several exports were found. Use Choose exported JSON to pick the snapshot you want.")
        else:
            self.status.setText("No Data_Objects.json export was found here. Run the command above, then choose the file at the location printed by Content Patcher.")

    def import_path(self, path):
        try:
            imported = load_catalog(path)
            if not imported["items"]:
                self.status.setText("This export contains no giftable object entries. The current catalog has not been changed.")
                return False
            self.catalog = imported
            self.accept()
            return True
        except CatalogValidationError as exc:
            self.status.setText(str(exc))
            return False


class ItemIconsDialog(QDialog):
    """Bring original sprites from a user's Content Patcher texture exports."""

    def __init__(self, store, records, parent=None):
        super().__init__(parent)
        self.store, self.records = store, records
        self.imported_count = 0
        self.setWindowTitle("Load item icons")
        self.resize(640, 590)
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 24, 26, 24)
        root.setSpacing(14)
        root.addWidget(label("A familiar face for every gift.", "title", True))
        root.addWidget(label("Use the original item sprites from your local game. Labeled icons stay available for any missing textures.", "muted", True))
        root.addWidget(label("1. Export these textures in SMAPI", "sectionTitle"))
        root.addWidget(label("With Content Patcher and your mods loaded, run each command in the SMAPI console. Load the same save used for the item catalog.", "muted", True))
        self.commands = QPlainTextEdit()
        self.commands.setReadOnly(True)
        self.commands.setAccessibleName("SMAPI item texture export commands")
        commands = texture_commands(records)
        self.commands.setPlainText("\n".join(commands))
        self.commands.setMinimumHeight(120)
        root.addWidget(self.commands, 1)
        root.addWidget(button("Copy commands", self.copy_commands))
        root.addWidget(label("2. Choose the “patch export” folder", "sectionTitle"))
        root.addWidget(button("Choose exported textures…", self.choose_folder, "primary"))
        self.status = label("", "muted", True)
        if not commands:
            self.status.setText("This catalog has no sprite references. Load a fresh item export from your game first.")
        root.addWidget(self.status)
        root.addWidget(label("Sprites are cached on this computer for previews. They are not included in your NPC pack. Import again after changing texture mods.", "hint", True))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def copy_commands(self):
        QApplication.clipboard().setText(self.commands.toPlainText())
        self.status.setText("Commands copied. Run each line in the SMAPI console.")

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose Content Patcher's patch export folder")
        if folder:
            try:
                result = self.store.import_folder(folder, self.records)
                self.imported_count += result.imported_textures
                missing = f" {len(result.missing_textures)} textures were missing or unreadable." if result.missing_textures else ""
                warnings = " ".join(result.warnings[:3])
                if len(result.warnings) > 3:
                    warnings += f" {len(result.warnings) - 3} more textures need review."
                self.status.setText(f"{result.imported_textures} textures imported; {result.ready_items} item sprites available.{missing} {warnings}".strip())
            except (OSError, ValueError) as exc:
                self.status.setText(f"Could not load item icons: {exc}")


class GiftsPage(QWidget):
    changed = Signal()
    download_stopped = Signal()

    def __init__(self, *, auto_download=False):
        super().__init__()
        self.auto_download = auto_download
        self.wiki_worker = None
        self._wiki_attempted = set()
        self._wiki_pending = set()
        self._wiki_message = ""
        self._wiki_progress = None
        self._wiki_shutdown = False
        self._wiki_refresh = QTimer(self)
        self._wiki_refresh.setSingleShot(True)
        self._wiki_refresh.setInterval(100)
        self._wiki_refresh.timeout.connect(self.refresh_wiki_icons)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(80)
        self._search_timer.timeout.connect(self.render_library)
        self._search_debouncing = False
        self.original = {}
        self._preset_undo = None
        self._indexed = False
        self._rendered = False
        self._loading_reactions = False
        self.icon_store = ItemIconStore()
        self.assignments = {taste: [] for taste in TASTES}
        self.base_catalog = vanilla_catalog()
        self.game_defaults = vanilla_gift_tastes()
        self.catalog = self.base_catalog
        self.custom_catalog = None
        self.active_list = None
        self.items = {}
        self.names = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 10)
        root.setSpacing(5)
        starter, starter_layout = card()
        starter_layout.setContentsMargins(12, 6, 12, 6)
        starter_layout.setSpacing(3)
        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        preset_row.addWidget(label("Starter preset", "muted"))
        self.preset_picker = QComboBox()
        self.preset_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset_picker.setMinimumContentsLength(14)
        self.preset_picker.setAccessibleName("Gift preset")
        install_wheel_guard(self.preset_picker)
        for preset in GIFT_PRESETS:
            caption = preset.name + (" (recommended)" if preset.id == RECOMMENDED_GIFT_PRESET_ID else "")
            self.preset_picker.addItem(caption, preset.id)
        self.preset_picker.setCurrentIndex(self.preset_picker.findData(RECOMMENDED_GIFT_PRESET_ID))
        preset_row.addWidget(self.preset_picker, 1)
        self.apply_preset_button = button("Apply preset", self.apply_preset, "primary")
        self.apply_preset_button.setAccessibleName("Apply the selected gift preset")
        preset_row.addWidget(self.apply_preset_button)
        self.undo_preset_button = button("Undo preset", self.undo_preset, "quiet")
        self.undo_preset_button.setToolTip("Undo the last preset before making another gift edit.")
        self.undo_preset_button.setEnabled(False)
        preset_row.addWidget(self.undo_preset_button)
        self.preset_preview_button = button("Preview gifts ▸", self.toggle_preset_preview, "quiet")
        self.preset_preview_button.setCheckable(True)
        self.preset_preview_button.setAccessibleName("Show or hide the gift preset preview")
        preset_row.addWidget(self.preset_preview_button)
        starter_layout.addLayout(preset_row)
        meta_row = QHBoxLayout()
        meta_row.setSpacing(10)
        self.preset_description = label("", "muted", True)
        meta_row.addWidget(self.preset_description, 1)
        self.preset_plan_label = label("", "hint", True)
        self.preset_plan_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        meta_row.addWidget(self.preset_plan_label, 1)
        starter_layout.addLayout(meta_row)
        self.preset_preview = QWidget()
        preview_grid = QGridLayout(self.preset_preview)
        preview_grid.setContentsMargins(0, 4, 0, 2)
        preview_grid.setHorizontalSpacing(14)
        preview_grid.setVerticalSpacing(4)
        self.preset_preview_labels = {}
        for column, taste in enumerate(TASTES):
            preview_grid.addWidget(label(taste.title(), "muted"), 0, column)
            names = label("", "hint", True)
            names.setAlignment(Qt.AlignmentFlag.AlignTop)
            preview_grid.addWidget(names, 1, column)
            preview_grid.setColumnStretch(column, 1)
            self.preset_preview_labels[taste] = names
        starter_layout.addWidget(self.preset_preview)
        self.preset_preview.hide()
        self.preset_status = label("", "muted", True)
        self.preset_status.hide()
        starter_layout.addWidget(self.preset_status)
        root.addWidget(starter)

        source_row = QHBoxLayout()
        source_row.setSpacing(6)
        self.source_label = label("", "badge")
        source_row.addWidget(self.source_label)
        self.show_game_defaults = QCheckBox("Show gifts everyone shares")
        self.show_game_defaults.setChecked(True)
        self.show_game_defaults.setAccessibleName("Show gift tastes most villagers share")
        self.show_game_defaults.setToolTip(
            "Villagers share some tastes: nearly everyone loves a Prismatic Shard. "
            "Shared tastes count for them too unless you choose otherwise."
        )
        source_row.addWidget(self.show_game_defaults)
        source_row.addStretch()
        self.wiki_button = button("Download icons", self.download_wiki_icons, "quiet")
        source_row.addWidget(self.wiki_button)
        self.item_list_button = QToolButton()
        self.item_list_button.setText("Item list")
        self.item_list_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.item_list_button.setAccessibleName("Item list options")
        item_menu = QMenu(self.item_list_button)
        self.import_button = item_menu.addAction("Load items from my game…", self.import_game)
        self.reset_catalog_button = item_menu.addAction("Use the game's usual items", self.reset_catalog)
        item_menu.addAction("Use item pictures from my game…", self.import_icons)
        self.item_list_button.setMenu(item_menu)
        source_row.addWidget(self.item_list_button)
        root.addLayout(source_row)
        self.catalog_notice = label("", "hint", True)
        self.catalog_notice.hide()
        root.addWidget(self.catalog_notice)
        columns = QHBoxLayout()
        columns.setSpacing(8)
        library, content = card()
        library.setMinimumWidth(218)
        content.setContentsMargins(8, 6, 8, 6)
        content.setSpacing(4)
        library_header = QHBoxLayout()
        library_header.setContentsMargins(0, 0, 0, 0)
        library_header.setSpacing(6)
        library_header.addWidget(label("All gifts", "sectionTitle"))
        library_header.addStretch()
        self.results = label("", "hint")
        library_header.addWidget(self.results)
        content.addLayout(library_header)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search gifts…")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search gift items")
        content.addWidget(self.search)
        self.filter = QComboBox()
        self.filter.setAccessibleName("Filter gift items by type")
        install_wheel_guard(self.filter)
        content.addWidget(self.filter)
        self.unassigned_only = QCheckBox("Only gifts not chosen yet")
        content.addWidget(self.unassigned_only)
        self.library = GiftList(self)
        self.library.set_drop_area(library)
        self.library.setToolTip("Pick gifts, then press 1–4 or choose Love, Like, Dislike, Hate, or Clear (Del). You can also drag them into a panel.")
        self.library.setMinimumHeight(96)
        content.addWidget(self.library, 1)

        assign_grid = QGridLayout()
        assign_grid.setContentsMargins(0, 2, 0, 0)
        assign_grid.setHorizontalSpacing(4)
        assign_grid.setVerticalSpacing(3)
        assign_grid.setColumnStretch(0, 1)
        assign_grid.setColumnStretch(1, 1)
        self.taste_buttons = {}
        shortcuts = {"love": "1", "like": "2", "dislike": "3", "hate": "4", "clear": "Del"}
        for idx, taste in enumerate((*TASTES, None)):
            key = taste or "clear"
            widget = QToolButton()
            widget.setObjectName("painterToggle")
            widget.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            widget.setText(taste.title() if taste else "Clear")
            widget.setMinimumHeight(24)
            widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            widget.clicked.connect(lambda checked=False, choice=taste: self.assign_selected(choice))
            hint = f"{taste.title()} the picked gifts ({shortcuts[key]})" if taste else f"Return the picked gifts to the shared taste ({shortcuts[key]})"
            widget.setToolTip(hint)
            widget.setAccessibleName(taste.title() if taste else "Clear gift taste")
            widget.setEnabled(False)
            if idx < 4:
                assign_grid.addWidget(widget, idx // 2, idx % 2)
            else:
                assign_grid.addWidget(widget, 2, 0, 1, 2)
            self.taste_buttons[key] = widget
        content.addLayout(assign_grid)
        self.icon_status = label("", "hint", True)
        content.addWidget(self.icon_status)
        columns.addWidget(library, 1)
        grid = QGridLayout()
        grid.setSpacing(6)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        self.lists, self.counts, self.clear_buttons, self.taste_icons = {}, {}, {}, {}
        for index, taste in enumerate(TASTES):
            frame, content = card()
            frame.setProperty("taste", taste)
            content.setContentsMargins(8, 6, 8, 6)
            content.setSpacing(3)
            title_row = QHBoxLayout()
            title_row.setContentsMargins(0, 0, 0, 0)
            title_row.setSpacing(6)
            icon_label = label("")
            icon_label.setFixedSize(14, 14)
            icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.taste_icons[taste] = icon_label
            title_row.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignVCenter)
            title_row.addWidget(label(taste.title(), "sectionTitle"), 0, Qt.AlignmentFlag.AlignVCenter)
            title_row.addStretch()
            clear_btn = button("Clear", lambda checked=False, key=taste: self.assign_items(self.lists[key].selected_values(), None), "quiet")
            clear_btn.setToolTip(f"Clear selected {taste} gifts back to shared taste (Del)")
            clear_btn.setAccessibleName(f"Clear selected {taste} gifts")
            clear_btn.setEnabled(False)
            title_row.addWidget(clear_btn)
            self.clear_buttons[taste] = clear_btn
            content.addLayout(title_row)
            self.counts[taste] = label("0 items", "hint")
            content.addWidget(self.counts[taste])
            target = GiftList(self, taste)
            target.set_drop_area(frame)
            target.setToolTip(f"Drop gifts anywhere in this panel to set {taste.title()}. Keys 1–4 move selection; Del clears.")
            self.lists[taste] = target
            content.addWidget(target, 1)
            grid.addWidget(frame, index // 2, index % 2)
        self._refresh_taste_icons()
        columns.addLayout(grid, 2)
        root.addLayout(columns, 1)

        reactions_header = QHBoxLayout()
        reactions_header.setSpacing(8)
        self.reactions_toggle = button("What they say when gifted ▸", lambda: None, "quiet")
        self.reactions_toggle.setCheckable(True)
        self.reactions_toggle.toggled.connect(self.toggle_reactions)
        self.reactions_toggle.setAccessibleName("Show or hide custom gift reaction lines")
        reactions_header.addWidget(self.reactions_toggle)
        self.reactions_summary = label("Using default lines", "hint")
        reactions_header.addWidget(self.reactions_summary)
        reactions_header.addStretch()
        root.addLayout(reactions_header)
        self.reactions_panel, reactions_layout = card()
        reactions_layout.setContentsMargins(12, 8, 12, 8)
        reactions_layout.setSpacing(6)
        reactions_form = QFormLayout()
        reactions_form.setHorizontalSpacing(12)
        reactions_form.setVerticalSpacing(6)
        self.reaction_fields = {}
        for taste in ALL_GIFT_TASTES:
            field = QLineEdit()
            field.setMaxLength(2000)
            field.setClearButtonEnabled(True)
            field.setPlaceholderText(f'Default: "{DEFAULT_GIFT_REACTIONS[taste]}" — leave blank to use default')
            field.setAccessibleName(f"{taste.title()} gift reaction")
            field.textChanged.connect(self._reaction_edited)
            reactions_form.addRow(label(taste.title(), "muted"), field)
            self.reaction_fields[taste] = field
        reactions_layout.addLayout(reactions_form)
        self.reactions_error = label("", "badge", True)
        self.reactions_error.setProperty("tone", "error")
        self.reactions_error.hide()
        reactions_layout.addWidget(self.reactions_error)
        self.reactions_panel.hide()
        root.addWidget(self.reactions_panel)

        self.feedback = label("", "muted", True)
        self.feedback.hide()
        root.addWidget(self.feedback)
        multi_key = "Cmd-click" if sys.platform == "darwin" else "Ctrl-click"
        self.keyboard_hint = label(
            f"Pick gifts and press 1–4 (Love/Like/Dislike/Hate), Del to clear, or drag between panels. {multi_key} picks several.",
            "hint", True,
        )
        root.addWidget(self.keyboard_hint)
        self.search.textEdited.connect(self._on_search_edited)
        self.search.textChanged.connect(self._on_search_changed)
        self.filter.currentIndexChanged.connect(self.render_library)
        self.unassigned_only.toggled.connect(self.render_library)
        self.show_game_defaults.toggled.connect(self.render)
        self.preset_picker.currentIndexChanged.connect(self.refresh_preset)
        self._index_catalog()

    def _refresh_taste_icons(self):
        dpr = max(1.0, float(self.devicePixelRatioF()))
        for taste, icon_label in self.taste_icons.items():
            icon_label.setPixmap(taste_pixmap(taste, 14, dpr))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.StyleChange,
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
        ):
            self._refresh_taste_icons()
            for listing in (self.library, *self.lists.values()):
                listing.fit_tiles()
                listing.viewport().update()

    def toggle_reactions(self, checked):
        self.reactions_panel.setVisible(checked)
        self.reactions_toggle.setText("What they say when gifted ▾" if checked else "What they say when gifted ▸")

    def _on_search_edited(self, _text):
        self._search_debouncing = True
        self._search_timer.start()

    def _on_search_changed(self, _text):
        if self._search_debouncing:
            self._search_debouncing = False
            return
        self._search_timer.stop()
        self.render_library()

    def _update_reactions_state(self):
        custom_count = 0
        has_slash = False
        has_token = False
        for field in self.reaction_fields.values():
            text = field.text()
            if text.strip():
                custom_count += 1
            bad_slash = "/" in text
            bad_token = "{{" in text
            if bad_slash:
                has_slash = True
            if bad_token:
                has_token = True
            bad = bad_slash or bad_token
            if field.property("error") != bad:
                field.setProperty("error", bad)
                field.style().unpolish(field)
                field.style().polish(field)
        self.reactions_summary.setText(
            f"{custom_count} custom {'line' if custom_count == 1 else 'lines'}" if custom_count else "Using default lines"
        )
        messages = []
        if has_slash:
            messages.append("Gift reactions cannot contain '/' because Stardew uses '/' to separate fields.")
        if has_token:
            messages.append("Content Patcher {{tokens}} are not supported in gift reactions; use game dialogue commands instead.")
        if messages:
            self.reactions_error.setText(" ".join(messages))
            self.reactions_error.show()
        else:
            self.reactions_error.hide()

    def _reaction_edited(self, *_):
        self._update_reactions_state()
        if not self._loading_reactions:
            self.changed.emit()

    def _load_reactions(self, reactions):
        self._loading_reactions = True
        try:
            source = reactions if isinstance(reactions, dict) else {}
            for taste, field in self.reaction_fields.items():
                text = source.get(taste, "")
                value = text if isinstance(text, str) else ""
                if field.text() != value:
                    field.setText(value)
        finally:
            self._loading_reactions = False
        self._update_reactions_state()

    def toggle_preset_preview(self, checked):
        self.preset_preview.setVisible(checked)
        self.preset_preview_button.setText("Hide preview ▾" if checked else "Preview gifts ▸")

    def _preset_plan(self):
        preset = get_gift_preset(self.preset_picker.currentData())
        assigned = self.memberships()
        additions = {taste: [] for taste in TASTES}
        kept, missing = 0, 0
        for taste, item_ids in preset.gifts.items():
            for item_id in item_ids:
                if item_id in assigned:
                    kept += 1
                elif item_id not in self.items:
                    missing += 1
                else:
                    additions[taste].append("(O)" + item_id)
        return preset, additions, kept, missing

    def refresh_preset(self):
        preset, additions, kept, missing = self._preset_plan()
        self.preset_description.setText(preset.description)
        total = sum(map(len, additions.values()))
        full = [taste.title() for taste in TASTES
                if len(self.assignments[taste]) + len(additions[taste]) > MAX_GIFTS_PER_TASTE]
        if full:
            detail = f"{', '.join(full)} would exceed {MAX_GIFTS_PER_TASTE} gifts. Remove some items first."
        else:
            detail = f"{total} new gifts · Keeps your existing choices." if total else "No new gifts to add."
            if kept:
                detail += f" {kept} already assigned."
            if missing:
                detail += f" {missing} unavailable in this catalog."
        self.preset_plan_label.setText(detail)
        self.apply_preset_button.setEnabled(total > 0 and not full)
        base_items = {item["id"]: item for item in self.base_catalog["items"]}
        assigned = self.memberships()
        for taste, item_ids in preset.gifts.items():
            names, details = [], []
            for item_id in item_ids:
                record = self.items.get(item_id) or base_items.get(item_id)
                name = record["name"] if record else f"Object {item_id}"
                names.append(name)
                note = f"kept in {assigned[item_id].title()}" if item_id in assigned else "not in this catalog" if item_id not in self.items else f"add to {taste.title()}"
                details.append(f"{name}: {note}")
            self.preset_preview_labels[taste].setText(" · ".join(names))
            self.preset_preview_labels[taste].setToolTip("\n".join(details))

    def _clear_preset_undo(self):
        self._preset_undo = None
        self.undo_preset_button.setEnabled(False)
        self.preset_status.clear()
        self.preset_status.hide()

    def _prune_original_neutral(self, reassigned_keys):
        neutral = self.original.get("neutral")
        if not isinstance(neutral, list) or not reassigned_keys:
            return False
        kept = [entry for entry in neutral if not isinstance(entry, str) or self.key(entry) not in reassigned_keys]
        if len(kept) == len(neutral):
            return False
        if kept:
            self.original["neutral"] = kept
        else:
            self.original.pop("neutral", None)
        return True

    def apply_preset(self):
        preset, additions, kept, missing = self._preset_plan()
        total = sum(map(len, additions.values()))
        updated = {taste: [*self.assignments[taste], *additions[taste]] for taste in TASTES}
        if any(len(values) > MAX_GIFTS_PER_TASTE for values in updated.values()):
            self.preset_status.setText(f"This preset would exceed {MAX_GIFTS_PER_TASTE} gifts in one taste. Your gifts were not changed.")
            self.preset_status.show()
            return False
        if not total:
            self.preset_status.setText("No gifts were changed. " + self.preset_plan_label.text())
            self.preset_status.show()
            return False
        self._preset_undo = (deepcopy(self.assignments), deepcopy(updated), deepcopy(self.original))
        added_keys = {self.key(val) for vals in additions.values() for val in vals}
        self._prune_original_neutral(added_keys)
        self.assignments = updated
        self.render()
        self.undo_preset_button.setEnabled(True)
        message = f"Added {total} gifts from {preset.name}. You can customize any item below."
        if kept:
            message += f" Kept {kept} existing choices."
        if missing:
            message += f" Skipped {missing} items not in this catalog."
        self.preset_status.setText(message)
        self.preset_status.show()
        self.changed.emit()
        return True

    def undo_preset(self):
        if self._preset_undo is None:
            return False
        before, after, before_original = self._preset_undo
        if self.assignments != after:
            self._clear_preset_undo()
            return False
        self.assignments = deepcopy(before)
        self.original = deepcopy(before_original)
        self._clear_preset_undo()
        self.render()
        self.preset_status.setText("Preset undone. Your previous gift choices have been restored.")
        self.preset_status.show()
        self.changed.emit()
        return True

    def _index_catalog(self):
        self.items = {item["id"]: item for item in self.catalog["items"]}
        self.names = {}
        for item in self.catalog["items"]:
            self.names.setdefault(item["name"].casefold(), []).append(item["id"])
        previous = self.filter.currentData()
        self.filter.blockSignals(True)
        self.filter.clear()
        self.filter.addItem("All item types", None)
        for name in sorted({item["category_name"] for item in self.catalog["items"]}):
            self.filter.addItem(name, name)
        index = self.filter.findData(previous)
        self.filter.setCurrentIndex(max(0, index))
        self.filter.blockSignals(False)
        self.source_label.setText(f"{len(self.items)} gifts " + ("from your game and mods" if self.custom_catalog else "from Stardew Valley"))
        self.reset_catalog_button.setVisible(self.custom_catalog is not None)
        imported = self.catalog.get("imported_at")

        details = ("Shared tastes are shown for items the base game knows. Items added by mods have no shared taste, "
                   "and this list doesn't include gift rules changed by mods." if self.custom_catalog else
                   "Every object you can give. Trinkets and flavored variants (like a specific jelly) aren't listed.")
        warnings = list(self.catalog.get("warnings", []))
        show_notice = bool(warnings) and self.custom_catalog is not None
        tooltip_parts = [self.catalog["label"]]
        if imported:
            tooltip_parts.append("Imported: " + imported)
        tooltip_parts.append(details)
        if warnings and not show_notice:
            tooltip_parts.extend(warnings)
        self.source_label.setToolTip("\n".join(tooltip_parts))
        self.catalog_notice.setText("Some items in this list had problems. Hover here for details." if show_notice else "")
        self.catalog_notice.setToolTip("\n".join(warnings) if show_notice else "")
        self.catalog_notice.setVisible(show_notice)
        self.icon_store.prepare(self.catalog["items"])
        self._indexed = True
        self.update_icon_status()
        self.render()
        if self.auto_download and self.isVisible():
            QTimer.singleShot(0, lambda: self.download_wiki_icons(automatic=True))

    def showEvent(self, event):
        super().showEvent(event)
        if self.auto_download:
            QTimer.singleShot(0, lambda: self.download_wiki_icons(automatic=True))

    def update_icon_status(self):
        ready = sum(self.icon_store.has_icon(record) for record in self.catalog["items"])
        if self._wiki_progress is not None:
            done, total = self._wiki_progress
            detail = f"Downloading from Stardew Wiki… {done}/{total}"
            self.icon_status.setToolTip("")
        elif self._wiki_message:
            detail = self._wiki_message
        else:
            detail = "Artwork © ConcernedApe · Stardew Valley Wiki / local textures"
            self.icon_status.setToolTip("")
        self.icon_status.setText(f"Game sprites: {ready} of {len(self.items)} · {detail}")
        missing = self.icon_store.missing_wiki_ids(self.catalog["items"])
        self.wiki_button.setVisible(bool(missing) or self.wiki_worker is not None)
        self.wiki_button.setEnabled(self.wiki_worker is None and bool(missing))
        self.wiki_button.setText("Downloading…" if self.wiki_worker is not None else "Retry icons" if self._wiki_message else "Download icons")

    def download_wiki_icons(self, checked=False, *, automatic=False):
        if self.wiki_worker is not None or self._wiki_shutdown:
            return
        missing = self.icon_store.missing_wiki_ids(self.catalog["items"])
        if automatic:
            missing = [item_id for item_id in missing if item_id not in self._wiki_attempted]
        if not missing:
            return

        assigned = self.memberships()
        missing.sort(key=lambda item_id: item_id not in assigned)
        self._wiki_attempted.update(missing)
        self._wiki_progress = (0, len(missing))
        self._wiki_message = ""
        self.icon_status.setToolTip("")
        worker = WikiGiftDownload(missing, self.icon_store.wiki_cache_dir, self)
        self.wiki_worker = worker
        worker.item_ready.connect(self.wiki_icon_ready)
        worker.progress.connect(self.wiki_download_progress)
        worker.completed.connect(self.wiki_download_result)
        worker.failed.connect(self.wiki_download_failed)
        worker.finished.connect(self.wiki_download_finished)
        self.update_icon_status()
        worker.start()

    def wiki_icon_ready(self, item_id):
        self._wiki_pending.add(item_id)
        if not self._wiki_refresh.isActive():
            self._wiki_refresh.start()

    def wiki_download_progress(self, done, total):
        self._wiki_progress = (done, total)
        if not self._wiki_refresh.isActive():
            self._wiki_refresh.start()

    def refresh_wiki_icons(self):
        pending, self._wiki_pending = self._wiki_pending, set()
        if pending:
            self.icon_store.invalidate_wiki_icons(pending)


            for target in (self.library, *self.lists.values()):
                for row in range(target.count()):
                    item = target.item(row)
                    value = item.data(Qt.ItemDataRole.UserRole)
                    if self.key(value) in pending:
                        item.setIcon(self.item_icon(value))
        self.update_icon_status()

    def wiki_download_result(self, result):
        failed = len(result.get("failed", {}))
        if failed:
            self._wiki_message = f"{failed} icons unavailable. Retry when online."
        elif result.get("cancelled"):
            self._wiki_message = "Download stopped; cached icons remain available."
            self.icon_status.setToolTip("")
        else:
            self._wiki_message = ""
            self.icon_status.setToolTip("")

    def wiki_download_failed(self, message):
        self._wiki_message = "Wiki icons unavailable. Retry when online."
        self.icon_status.setToolTip(message)

    def wiki_download_finished(self):
        worker, self.wiki_worker = self.wiki_worker, None
        if worker is not None:
            worker.deleteLater()
        self._wiki_progress = None
        self._wiki_refresh.stop()
        self.refresh_wiki_icons()
        self.download_stopped.emit()
        if self.auto_download and self.isVisible() and not self._wiki_shutdown:
            QTimer.singleShot(0, lambda: self.download_wiki_icons(automatic=True))

    def cancel_wiki_download(self):
        self._wiki_shutdown = True
        if self.wiki_worker is not None:
            self.wiki_worker.requestInterruption()

    def is_downloading_icons(self):
        return self.wiki_worker is not None

    def item_icon(self, value):
        record = self.items.get(self.key(value), {"id": self.key(value), "name": value, "category": 0})
        dpr = max(1.0, float(self.devicePixelRatioF()))
        size = 64 if dpr >= 1.5 else 32
        return self.icon_store.icon(record, size=size)

    def import_icons(self):
        dialog = ItemIconsDialog(self.icon_store, self.catalog["items"], self)
        try:
            dialog.exec()
            if dialog.imported_count > 0:
                self._index_catalog()
        finally:
            dialog.deleteLater()

    def key(self, value):
        if value.startswith("(O)"):
            return value[3:]
        if value.startswith("id:"):
            return value[3:]
        if value in self.items:
            return value
        if value.casefold() in GIFT_IDS:
            return GIFT_IDS[value.casefold()]
        matches = self.names.get(value.casefold(), [])
        return matches[0] if len(matches) == 1 else value

    def title(self, value):
        item = self.items.get(self.key(value))
        return item["name"] if item else value

    def memberships(self):
        return {self.key(value): taste for taste in TASTES for value in self.assignments[taste]}

    def visible_memberships(self):
        """Add inherited display rows without creating saved personal tastes."""
        visible = {
            item_id: taste for item_id, taste in self.game_defaults.items()
            if item_id in self.items and taste in TASTES
        } if self.show_game_defaults.isChecked() else {}
        visible.update(self.memberships())
        return visible

    def render_library(self):
        self._search_timer.stop()
        selected = {self.key(value) for value in self.library.selected_values()}
        self.library.setUpdatesEnabled(False)
        self.library.blockSignals(True)
        try:
            self.library.clear()
            query = self.search.text().strip().casefold().split()
            category = self.filter.currentData()
            assigned = self.memberships()
            for record in self.catalog["items"]:
                item_id = record["id"]
                if category is not None and record["category_name"] != category:
                    continue
                if self.unassigned_only.isChecked() and item_id in assigned:
                    continue
                if not all(word in (record["name"] + " " + item_id).casefold() for word in query):
                    continue
                taste = assigned.get(item_id)
                item = QListWidgetItem(record["name"] + ("  ·  " + taste.title() if taste else ""))
                item.setIcon(self.item_icon("(O)" + item_id))
                item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
                item.setData(Qt.ItemDataRole.UserRole, "(O)" + item_id)
                if taste:
                    detail = "Chosen: " + taste.title()
                elif item_id in self.game_defaults:
                    detail = "Shared by most villagers: " + self.game_defaults[item_id].title()
                    if self.custom_catalog:
                        detail += "\nThis item import does not include modified gift rules."
                elif item_id == "StardropTea":
                    detail = "Special gift behavior · Stardrop Tea uses its own friendship rules."
                else:
                    detail = "No vanilla gift default is available for this item."
                item.setToolTip(f"{record['name']}\n{record['category_name']} · (O){item_id}\n" + detail)
                self.library.addItem(item)
                item.setSelected(item_id in selected)
            self.results.setText(f"{self.library.count()} of {len(self.items)} items")
        finally:
            self.library.blockSignals(False)
            self.library.setUpdatesEnabled(True)
        self._update_selection_buttons()

    def render(self):
        self._rendered = True
        missing = set()
        personal = self.memberships()
        visible = self.visible_memberships()
        show_defaults = self.show_game_defaults.isChecked()
        for taste, target in self.lists.items():
            selected = {self.key(value) for value in target.selected_values()}
            target.setUpdatesEnabled(False)
            target.blockSignals(True)
            try:
                target.clear()
                for value in self.assignments[taste]:
                    key = self.key(value)
                    known = key in self.items
                    item = QListWidgetItem(self.title(value) + ("" if known else " · not in catalog"))
                    item.setIcon(self.item_icon(value))
                    item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
                    item.setData(Qt.ItemDataRole.UserRole, value)
                    detail = f"Chosen: {taste.title()} · {value}" if known else "Kept from an earlier item list. Load the matching items, or clear it to use the shared taste."
                    item.setToolTip(self.title(value) + "\n" + detail)
                    target.addItem(item)
                    item.setSelected(key in selected)
                    if not known:
                        missing.add(key)
                default_count = 0
                for record in self.catalog["items"]:
                    item_id = record["id"]
                    if item_id in personal or visible.get(item_id) != taste:
                        continue
                    value = "(O)" + item_id
                    item = QListWidgetItem(record["name"] + "\nEveryone")
                    item.setIcon(self.item_icon(value))
                    item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
                    item.setForeground(QColor(COLORS["muted"]))
                    item.setData(Qt.ItemDataRole.UserRole, value)
                    detail = f"Most villagers {taste} this · {value}\nPick it and choose a taste to decide for them."
                    if self.custom_catalog:
                        detail += "\nThis item import does not include modified gift rules."
                    item.setToolTip(record["name"] + "\n" + detail)
                    target.addItem(item)
                    item.setSelected(item_id in selected)
                    default_count += 1
                count = f"{len(self.assignments[taste])} chosen"
                if show_defaults:
                    count += f" · {default_count} shared"
                self.counts[taste].setText(count)
            finally:
                target.blockSignals(False)
                target.setUpdatesEnabled(True)
        self.feedback.setText(f"{len(missing)} saved assignment(s) are outside this catalog. They are preserved; review them before export." if missing else "")
        self.feedback.setVisible(bool(missing))
        self.render_library()
        self.refresh_preset()
        self._update_selection_buttons()

    def _update_selection_buttons(self):
        has_selection = bool(self.active_list is not None and self.active_list.selectedItems())
        if not has_selection:
            for listing in (self.library, *self.lists.values()):
                if listing.selectedItems():
                    self.active_list = listing
                    has_selection = True
                    break
        personal = self.memberships()
        active_values = self.active_list.selected_values() if has_selection and self.active_list is not None else []
        active_has_personal = any(self.key(val) in personal for val in active_values)
        for key, widget in self.taste_buttons.items():
            if key == "clear":
                widget.setEnabled(active_has_personal)
                if has_selection and not active_has_personal:
                    widget.setToolTip("Shared villager defaults can't be cleared — choose a taste to override them.")
                else:
                    widget.setToolTip("Return the picked gifts to the shared taste (Del)")
            else:
                widget.setEnabled(has_selection)
        for taste, clear_btn in self.clear_buttons.items():
            selected_values = self.lists[taste].selected_values()
            has_personal = any(self.key(val) in personal for val in selected_values)
            clear_btn.setEnabled(has_personal)
            if selected_values and not has_personal:
                clear_btn.setToolTip("Shared villager defaults can't be cleared — assign a taste to override them.")
            else:
                clear_btn.setToolTip(f"Clear selected {taste} gifts back to shared taste (Del)")

    def select_list(self, target):
        if not target.selectedItems():
            if self.active_list is target:
                self.active_list = None
            self._update_selection_buttons()
            return
        self.active_list = target
        for other in [self.library, *self.lists.values()]:
            if other is not target:
                other.blockSignals(True)
                other.clearSelection()
                other.blockSignals(False)
        self._update_selection_buttons()

    def assign_selected(self, taste):
        """Give the gifts picked in the last list a taste (None returns them to the shared taste)."""
        if self.active_list is not None:
            self.assign_items(self.active_list.selected_values(), taste)

    def assign_items(self, values, taste):
        if taste is not None and taste not in TASTES:
            return False
        if not values:
            return False
        keys = {self.key(value) for value in values}
        known = set(self.items) | {self.key(value) for entries in self.assignments.values() for value in entries}
        if keys - known:
            return False
        personal = self.memberships()
        neutral_items = self.original.get("neutral") if isinstance(self.original.get("neutral"), list) else []
        neutral_keys = {self.key(v) for v in neutral_items if isinstance(v, str)}
        if taste is None:
            if not (keys & (set(personal) | neutral_keys)):
                return False
        else:
            if all(personal.get(k) == taste for k in keys) and not (keys & neutral_keys):
                return False
        updated = {
            name: [value for value in entries if self.key(value) not in keys or name == taste]
            for name, entries in self.assignments.items()
        }
        if taste:
            seen = {self.key(value) for value in updated[taste]}
            for value in values:
                key = self.key(value)
                if key not in seen:
                    updated[taste].append("(O)" + key if key in self.items else value)
                    seen.add(key)
            if len(updated[taste]) > MAX_GIFTS_PER_TASTE:
                self.feedback.setText(f"A taste can contain up to {MAX_GIFTS_PER_TASTE} items. Select fewer items.")
                self.feedback.show()
                return False
        neutral_pruned = self._prune_original_neutral(keys)
        if updated == self.assignments and not neutral_pruned:
            return False
        self._clear_preset_undo()
        self.assignments = updated
        self.render()
        self.changed.emit()
        return True

    def load(self, gifts):
        self._clear_preset_undo()
        new_original = deepcopy(gifts)
        new_assignments = {taste: list(gifts.get(taste, [])) for taste in TASTES}
        same_assignments = self._rendered and new_assignments == self.assignments
        self.original = new_original
        self.assignments = new_assignments
        self._load_reactions(gifts.get("reactions"))
        if not same_assignments:
            self.render()

    def dump(self):
        resolved = {}
        assigned_keys = set()
        for taste, values in self.assignments.items():
            resolved[taste] = list(dict.fromkeys("(O)" + self.key(value) if self.key(value) in self.items else value for value in values))
            assigned_keys.update(self.key(value) for value in resolved[taste])
        result = {**deepcopy(self.original), **resolved}
        if isinstance(result.get("neutral"), list):
            kept_neutral = [
                entry for entry in result["neutral"]
                if not isinstance(entry, str) or self.key(entry) not in assigned_keys
            ]
            if kept_neutral:
                result["neutral"] = kept_neutral
            else:
                result.pop("neutral", None)
        reactions = {taste: field.text() for taste, field in self.reaction_fields.items() if field.text().strip()}
        if reactions:
            result["reactions"] = reactions
        else:
            result.pop("reactions", None)
        return result

    def load_catalog_snapshot(self, snapshot):
        self._clear_preset_undo()
        validated = validate_catalog(snapshot) if snapshot is not None else None
        if self._indexed and validated == self.custom_catalog:
            return
        self.custom_catalog = validated
        self.catalog = self.custom_catalog or self.base_catalog
        self._index_catalog()

    def catalog_snapshot(self):
        return deepcopy(self.custom_catalog)

    def import_game(self):
        dialog = GameImportDialog(self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted and dialog.catalog is not None:
                self.load_catalog_snapshot(dialog.catalog)
                self.changed.emit()
        finally:
            dialog.deleteLater()

    def reset_catalog(self):
        if self.custom_catalog is not None:
            self.load_catalog_snapshot(None)
            self.changed.emit()
