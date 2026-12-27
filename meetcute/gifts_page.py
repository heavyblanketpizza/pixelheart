"""An offline item catalog with explicit gift assignments and local-game import."""

from collections import Counter, deque
from copy import deepcopy
from html import escape
import json
from pathlib import Path
import re
import sys

from PySide6.QtCore import Qt, Signal, QMimeData, QSize, QPoint, QRect, QRectF, QTimer, QEvent, QSignalBlocker
from PySide6.QtGui import QDrag, QIcon, QPainter, QColor, QPen
from PySide6.QtWidgets import (
    QApplication, QWidget, QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QStackedLayout,
    QLineEdit, QComboBox, QListWidget, QListWidgetItem, QAbstractItemView,
    QFileDialog, QDialogButtonBox, QScrollArea, QSizePolicy, QPlainTextEdit,
    QStyle, QStyledItemDelegate, QMenu, QToolButton, QWidgetAction,
)

from meetcute_core.catalog import load_catalog, validate_catalog, CatalogValidationError
from meetcute_core.exporting import ALL_GIFT_TASTES, GIFT_IDS, _gift_id
from meetcute_core.gift_defaults import SPECIAL_GIFT_IDS, vanilla_gift_tastes
from meetcute_core.gift_presets import GIFT_PRESETS, RECOMMENDED_GIFT_PRESET_ID, get_gift_preset
from meetcute_core.item_descriptions import describe_item, game_item_strings
from meetcute_core.validation import MAX_GIFTS_PER_TASTE
from .craft_icons import sparkle_icon, taste_icon, taste_pixmap
from .game_connection import game_connection
from .widgets import label, button, card
from .item_icons import ItemIconStore, texture_commands
from .schedule_time import install_wheel_guard
from .skin import COLORS
from .wiki_gift_loader import WikiGiftDownload


TASTES = ("love", "like", "dislike", "hate")
TASTE_KEYS = {"love": "1", "like": "2", "neutral": "0", "dislike": "3", "hate": "4"}
PERSONAL_ROLE = Qt.ItemDataRole.UserRole + 1
_DISPLAY_NAMES = {
    "685": "Bait", "SpecificBait": "Targeted Bait",
    "DriedFruit": "Dried Fruit", "DriedMushrooms": "Dried Mushrooms",
    "176": "Egg (white)", "180": "Egg (brown)",
    "174": "Large Egg (white)", "182": "Large Egg (brown)",
}
GIFT_MIME = "application/x-meetcute-gift-items"
EXPORT_COMMAND = "patch export Data/Objects"
VANILLA_FILE = Path(__file__).resolve().parent.parent / "meetcute_core" / "data" / "vanilla_items.json"


def vanilla_catalog():
    return validate_catalog(json.loads(VANILLA_FILE.read_text(encoding="utf-8")))


def _tooltip_text(text):
    """Keep imported names, IDs and descriptions inert, including HTML and URLs."""
    # Give the tooltip a wrap opportunity inside very long IDs and mod strings.
    if len(text) > 35:
        text = re.sub(r"(\S{30})(?=\S)", r"\1" + "\u200b", text)
    return escape(text, quote=False).replace("\n", "<br>")


def _gift_tip(name, category, description, note):
    # Constrain long custom text on small screens. The full description remains
    # available to assistive technology and in the item snapshot.
    lines = description.splitlines()
    excerpt = "\n".join(lines[:8])
    if len(excerpt) > 560 or len(lines) > 8:
        excerpt = excerpt[:560].rstrip() + "…"
    heading = f"<b>{_tooltip_text(name)}</b>"
    if category:
        heading += " · " + _tooltip_text(category)
    rows = [heading, _tooltip_text(excerpt)]
    if note:
        rows.append(f"<small>{_tooltip_text(note)}</small>")
    body = "".join(f"<tr><td>{row}</td></tr>" for row in rows)
    return f'<table width="266" cellspacing="0" cellpadding="3">{body}</table>'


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
            mode = QIcon.Mode.Normal if enabled else QIcon.Mode.Disabled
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

        if index.data(PERSONAL_ROLE):
            sparkle_icon(16).paint(painter, rect.left() + 3, rect.top() + 3, 16, 16)
        if selected:
            painter.setPen(QPen(QColor(COLORS["primary"]), 2))
            x, y = rect.right() - 14, rect.top() + 9
            painter.drawLine(x, y, x + 3, y + 3)
            painter.drawLine(x + 3, y + 3, x + 9, y - 4)
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        if text:
            painter.setFont(option.font)
            metrics = painter.fontMetrics()
            text_x = rect.left() + 3
            text_w = max(8, rect.width() - 6)
            text_y = rect.top() + top_pad + icon_size.height() + 3
            line_h = metrics.lineSpacing()
            lines = _wrap_tile_lines(text, metrics, text_w, 2)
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
    def __init__(self, page, taste):
        super().__init__()
        self.page, self.taste = page, taste
        self.drop_area = None
        self.setAccessibleName(taste.title() + " gifts")
        self.empty_text = "Drop gifts here"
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
        columns = max(2, width // 82) if width >= 148 else 1
        cell_width = min(108, width // columns)

        cell_height = icon_size + 2 * self.fontMetrics().lineSpacing() + 14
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
                             self.empty_text)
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
        if not values or any(self.page.key(value) in SPECIAL_GIFT_IDS for value in values):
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
            for target in self.page.groups.values():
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
                shortcut = next((taste for taste, key in TASTE_KEYS.items() if event.key() == ord(key)), None)
                if shortcut is not None:
                    self.page.assign_selected(shortcut)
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
        content.addWidget(label("Select Data_Objects.json in your game's “patch export” folder. For translated mod descriptions, also run patch export Strings/Objects and leave both files together.", "muted", True))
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
        root.addWidget(label("The project keeps imported item names, IDs and descriptions. Export again after changing mods or save-dependent items. Your game files stay unchanged.", "hint", True))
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
    catalog_changed = Signal()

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
        self._search_timer.timeout.connect(lambda: self._filter_changed())
        self._search_debouncing = False
        self.original = {}
        self._indexed = False
        self._rendered = False
        self.icon_store = ItemIconStore()
        self.assignments = {taste: [] for taste in ALL_GIFT_TASTES}
        self.base_catalog = vanilla_catalog()
        self.game_defaults = vanilla_gift_tastes()
        self._strings = game_item_strings(game_connection().content_root())
        game_connection().changed.connect(self._refresh_descriptions)
        self.catalog = self.base_catalog
        self.custom_catalog = None
        self.active_list = None
        self.expanded = None
        self.narrow = False
        self.items = {}
        self.names = {}
        self._undo_action = None
        self._undo_stack = deque(maxlen=60)

        self.pages = QStackedLayout(self)
        self.pages.setContentsMargins(0, 0, 0, 10)
        self.board = QWidget()
        self.pages.addWidget(self.board)
        root = QVBoxLayout(self.board)
        root.setContentsMargins(0, 0, 0, 5)
        root.setSpacing(8)
        self._build_toolbar(root)
        self._build_groups(root)
        self._build_actions(root)
        self._build_presets()
        self._refresh_taste_icons()
        self._index_catalog()

    def _build_toolbar(self, root):
        self.toolbar = QHBoxLayout()
        self.toolbar.setSpacing(6)
        fields = QHBoxLayout()
        fields.setSpacing(6)
        self.toolbar.addLayout(fields, 1)
        tools = QHBoxLayout()
        tools.setSpacing(6)
        self.toolbar.addLayout(tools)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search all gifts")
        self.search.textEdited.connect(self._on_search_edited)
        self.search.textChanged.connect(self._on_search_changed)
        self.search.returnPressed.connect(self._focus_results)
        fields.addWidget(self.search, 1)
        self.filter = QComboBox()
        self.filter.setAccessibleName("Filter all gifts by item type")
        self.filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.filter.setMinimumContentsLength(13)
        install_wheel_guard(self.filter)
        self.filter.currentIndexChanged.connect(self._filter_changed)
        fields.addWidget(self.filter)
        self.preset_preview_button = button("Presets", self.show_presets)
        self.preset_preview_button.setToolTip("Preview a starter preset before applying it")
        tools.addWidget(self.preset_preview_button)
        self.undo_button = button("Undo", self.undo)
        self.undo_button.setEnabled(False)
        tools.addWidget(self.undo_button)
        self.item_list_button = QToolButton()
        self.item_list_button.setText("Item list")
        self.item_list_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.item_list_button.setAccessibleName("Item list and artwork options")
        item_menu = QMenu(self.item_list_button)
        self.item_list_button.setMenu(item_menu)
        tools.addWidget(self.item_list_button)
        root.addLayout(self.toolbar)

        def menu_widget(widget):
            entry = QWidgetAction(item_menu)
            entry.setDefaultWidget(widget)
            item_menu.addAction(entry)
            return entry

        self.source_label = label("", "muted")
        self.source_label.setMargin(8)
        menu_widget(self.source_label)
        self.import_button = item_menu.addAction("Load items from my game…", self.import_game)
        self.reset_catalog_button = item_menu.addAction("Use the game's usual items", self.reset_catalog)
        item_menu.addSeparator()
        item_menu.addAction("Use item pictures from my game…", self.import_icons)
        self.wiki_button = button("Download icons", self.download_wiki_icons, "quiet")
        self.wiki_entry = menu_widget(self.wiki_button)
        self.icon_status = label("", "hint", True)
        self.icon_status.setFixedWidth(300)
        self.icon_status.setMargin(8)
        menu_widget(self.icon_status)
        self.catalog_notice = label("", "hint", True)
        self.special_notice = label("", "muted", True)
        self.feedback = label("", "muted", True)
        for notice in (self.catalog_notice, self.special_notice, self.feedback):
            notice.hide()
            root.addWidget(notice)

    def _build_groups(self, root):
        self.grid = QGridLayout()
        self.grid.setSpacing(8)
        self.groups, self.counts, self.headings, self.taste_icons = {}, {}, {}, {}
        for taste in ("neutral", *TASTES):
            frame, content = card()
            frame.setProperty("taste", taste)
            content.setContentsMargins(6, 2, 6, 6)
            content.setSpacing(2)
            heading = button("", lambda _checked=False, t=taste: self.expand_group(t), "quiet")
            heading.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            heading.setCursor(Qt.CursorShape.PointingHandCursor)
            title = QHBoxLayout(heading)
            title.setContentsMargins(5, 0, 5, 0)
            title.setSpacing(6)
            self.taste_icons[taste] = label("")
            title.addWidget(self.taste_icons[taste])
            title.addWidget(label(taste.title(), "sectionTitle"))
            self.counts[taste] = label("", "hint")
            title.addStretch()
            title.addWidget(self.counts[taste])
            self.headings[taste] = heading
            content.addWidget(heading)
            target = GiftList(self, taste)
            target.set_drop_area(frame)
            target.setToolTip("Drag gifts here or choose a taste below.")
            self.groups[taste] = target
            content.addWidget(target, 1)
        self.library = self.groups["neutral"]
        self.lists = {taste: self.groups[taste] for taste in TASTES}
        self._arrange_groups()
        root.addLayout(self.grid, 1)

    def _arrange_groups(self):
        rows, cols = (3, 2) if self.narrow else (2, 3)
        for index in range(3):
            self.grid.setColumnStretch(index, int(index < cols))
            self.grid.setRowStretch(index, int(index < rows))
        for taste, target in self.groups.items():
            frame = target.drop_area
            self.grid.removeWidget(frame)
            frame.setVisible(not self.expanded or taste == self.expanded)
            target.setMinimumHeight(68 if self.narrow else 100)
            self.headings[taste].setMaximumHeight(26 if self.narrow else 42)
            margins = (5, 0, 5, 3) if self.narrow else (6, 2, 6, 6)
            frame.layout().setContentsMargins(*margins)
            if taste == self.expanded:
                self.grid.addWidget(frame, 0, 0, rows, cols)
            elif not self.expanded:
                if taste == "neutral":
                    height, width = (1, 2) if self.narrow else (2, 1)
                    self.grid.addWidget(frame, 0, 0, height, width)
                else:
                    row, column = divmod(TASTES.index(taste), 2)
                    self.grid.addWidget(frame, row + rows - 2, column + cols - 2)
            action = "Back to all tastes" if taste == self.expanded else f"Expand {taste.title()} gifts"
            self.headings[taste].setAccessibleName(action)
            self.headings[taste].setToolTip(action)
            self._update_count(taste)

    def _update_count(self, taste):
        listing = self.groups[taste]
        total = getattr(listing, "total", 0)
        count = f"{listing.count()} / {total}" if listing.count() != total else str(total)
        suffix = "  ·  Back to all" if taste == self.expanded else "  ↗"
        self.counts[taste].setText(count + suffix)

    def expand_group(self, taste):
        self.expanded = None if taste == self.expanded else taste
        if self.expanded and self.active_list and self.active_list.taste != self.expanded:
            self.active_list.clearSelection()
        self._arrange_groups()
        if taste:
            self.headings[taste].setFocus()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if self.pages.currentWidget() == self.preset_preview:
                self.show_board()
            elif self.expanded:
                self.expand_group(self.expanded)
            elif self.search.text():
                self.search.clear()
            else:
                return super().keyPressEvent(event)
            event.accept()
            return
        super().keyPressEvent(event)

    def _build_actions(self, root):
        bar, layout = card()
        self.action_bar = bar
        layout.setContentsMargins(10, 7, 10, 7)
        self.action_layout = QHBoxLayout()
        self.action_layout.setSpacing(6)
        details = QVBoxLayout()
        details.setSpacing(1)
        self.selected_name = label("", "sidebarName")
        self.selected_taste = label("", "hint")
        for field in (self.selected_name, self.selected_taste):
            field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            details.addWidget(field)
        self.selection_details = QHBoxLayout()
        self.selection_details.addLayout(details, 1)
        self.action_layout.addLayout(self.selection_details, 1)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(5)
        self.taste_buttons = {}
        for taste, key in TASTE_KEYS.items():
            choice = QToolButton()
            choice.setObjectName("painterToggle")
            choice.setIconSize(QSize(14, 14))
            choice.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            choice.setText(taste.title())
            choice.setToolTip(f"Set to {taste.title()} ({key})")
            choice.setAccessibleName("Set taste to " + taste.title())
            choice.setCheckable(True)
            choice.clicked.connect(lambda _checked=False, t=taste: self.assign_selected(t))
            self.taste_buttons[taste] = choice
            self.buttons.addWidget(choice)
        self.reset_button = button("Reset to defaults", lambda: self.assign_selected(None), "quiet")
        self.reset_button.setToolTip("Remove the selected personal choices and restore the game defaults (Del)")
        self.buttons.addWidget(self.reset_button)
        self.action_layout.addLayout(self.buttons)
        layout.addLayout(self.action_layout)
        root.addWidget(bar)

        footer = QHBoxLayout()
        self.legend = label("")
        footer.addWidget(self.legend)
        footer.addWidget(label("Your choice", "hint"))
        footer.addStretch()
        self.multi_key = "Cmd-click" if sys.platform == "darwin" else "Ctrl-click"
        self.keyboard_hint = label(f"{self.multi_key} selects several.", "hint")
        self.keyboard_hint.setToolTip("1 Love   2 Like   3 Dislike   4 Hate   0 Neutral   Del Reset")
        self.results = label("", "hint")
        footer.addWidget(self.keyboard_hint)
        footer.addWidget(self.results)
        root.addLayout(footer)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < 590
        if narrow != self.narrow:
            self.narrow = narrow
            self.toolbar.setDirection(QHBoxLayout.Direction.TopToBottom if narrow else QHBoxLayout.Direction.LeftToRight)
            self.action_layout.setSpacing(2 if narrow else 6)
            pad = 3 if narrow else 7
            self.action_bar.layout().setContentsMargins(10, pad, 10, pad)
            self.board.layout().setSpacing(4 if narrow else 8)
            self.grid.setSpacing(5 if narrow else 8)
            self._arrange_groups()
            if self.pages.currentWidget() == self.preset_preview:
                self.refresh_preset()
        prefix = "" if self.width() < 640 else "Drag between groups or choose a taste. "
        self.keyboard_hint.setText(prefix + f"{self.multi_key} selects several.")
        self.filter.setMinimumContentsLength(9 if self.width() < 700 else 13)
        compact = self.width() < 790
        self.action_layout.setDirection(QHBoxLayout.Direction.TopToBottom if compact else QHBoxLayout.Direction.LeftToRight)
        reset_layout = self.selection_details if compact else self.buttons
        if reset_layout.indexOf(self.reset_button) < 0:
            reset_layout.addWidget(self.reset_button)
        for choice in self.taste_buttons.values():
            choice.setSizePolicy(QSizePolicy.Policy.Expanding if compact else QSizePolicy.Policy.Fixed,
                                 QSizePolicy.Policy.Fixed)
            choice.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly if self.width() < 690
                                      else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

    def _refresh_taste_icons(self):
        dpr = max(1.0, float(self.devicePixelRatioF()))
        for taste, icon_label in self.taste_icons.items():
            icon_label.setPixmap(taste_pixmap(taste, 16, dpr))
            self.taste_buttons[taste].setIcon(taste_icon(taste, 14))
        self.legend.setPixmap(sparkle_icon().pixmap(QSize(16, 16), dpr))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.StyleChange,
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
        ):
            self._refresh_taste_icons()
            for listing in self.groups.values():
                listing.fit_tiles()
                listing.viewport().update()

    def _on_search_edited(self, _text):
        self._search_debouncing = True
        self._search_timer.start()

    def _on_search_changed(self, _text):
        if self._search_debouncing:
            self._search_debouncing = False
            return
        self._filter_changed()

    def _filter_changed(self):
        self._search_timer.stop()
        if self.expanded:
            self.expand_group(None)
        self.render(filtering=True)

    def _focus_results(self):
        if self._search_timer.isActive():
            self._filter_changed()
        target = self.active_list or next((group for group in self.groups.values() if group.count()), None)
        if target:
            target.setFocus()
            if not target.selectedItems():
                target.setCurrentRow(0)

    def set_undo_action(self, action):
        """Use the workspace's chronological history when hosted in the main window."""
        self._undo_action = action
        self._undo_stack.clear()
        self.undo_button.setToolTip("Undo the last project edit")
        self.undo_button.setEnabled(action.isEnabled())
        action.enabledChanged.connect(self.undo_button.setEnabled)

    def _remember(self):
        if self._undo_action is None:
            self._undo_stack.append(deepcopy(self.assignments))
            self.undo_button.setEnabled(True)

    def _reset_undo(self):
        self._undo_stack.clear()
        if self._undo_action is None:
            self.undo_button.setEnabled(False)

    def undo(self):
        if self._undo_action is not None:
            self._undo_action.trigger()
        elif self._undo_stack:
            self.assignments = self._undo_stack.pop()
            self.undo_button.setEnabled(bool(self._undo_stack))
            self.render()
            self.changed.emit()

    def _build_presets(self):
        self.preset_preview = QWidget()
        self.pages.addWidget(self.preset_preview)
        root = QVBoxLayout(self.preset_preview)
        root.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        self.back_button = button("← Back to gifts", self.show_board, "quiet")
        header.addWidget(self.back_button)
        header.addStretch()
        header.addWidget(label("Preview preset", "sectionTitle"))
        root.addLayout(header)
        frame, content = card()
        content.setContentsMargins(14, 12, 14, 12)
        content.setSpacing(8)
        row = QHBoxLayout()
        row.addWidget(label("Starter preset", "muted"))
        self.preset_picker = QComboBox()
        install_wheel_guard(self.preset_picker)
        self.preset_picker.setAccessibleName("Gift preset")
        for preset in GIFT_PRESETS:
            self.preset_picker.addItem(preset.name, preset.id)
        self.preset_picker.setCurrentIndex(self.preset_picker.findData(RECOMMENDED_GIFT_PRESET_ID))
        self.preset_picker.currentIndexChanged.connect(self.refresh_preset)
        row.addWidget(self.preset_picker, 1)
        content.addLayout(row)
        self.preset_description = label("", "muted", True)
        content.addWidget(self.preset_description)
        plan = QHBoxLayout()
        self.preset_plan_label = label("", None, True)
        plan.addWidget(self.preset_plan_label, 1)
        self.apply_preset_button = button("Apply changes", self.apply_preset, "primary")
        plan.addWidget(self.apply_preset_button)
        content.addLayout(plan)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        sheet = QWidget()
        self.preview_grid = QGridLayout(sheet)
        self.preview_grid.setContentsMargins(0, 0, 0, 0)
        self.preview_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.preview_grid.setHorizontalSpacing(22)
        self.preview_grid.setColumnStretch(0, 1)
        scroll.setWidget(sheet)
        content.addWidget(scroll, 1)
        self.preset_notes = label("", "muted", True)
        content.addWidget(self.preset_notes)
        root.addWidget(frame, 1)

    def show_board(self):
        self.pages.setCurrentWidget(self.board)
        self.preset_preview_button.setFocus()

    def reset_view(self):
        """Start a new project on the full board, without carrying over browsing state."""
        self._reset_undo()
        self._search_timer.stop()
        self._search_debouncing = False
        self.pages.setCurrentWidget(self.board)
        if self.expanded:
            self.expand_group(None)
        filtered = self.search.text() or self.filter.currentIndex() != 0
        with QSignalBlocker(self.search), QSignalBlocker(self.filter), QSignalBlocker(self.preset_picker):
            self.search.clear()
            self.filter.setCurrentIndex(0)
            self.preset_picker.setCurrentIndex(self.preset_picker.findData(RECOMMENDED_GIFT_PRESET_ID))
        if filtered:
            self.render(selected=[])
        for group in self.groups.values():
            group.setCurrentRow(-1)
            group.clearSelection()
            group.scrollToTop()

    def show_presets(self):
        self.refresh_preset()
        self.pages.setCurrentWidget(self.preset_preview)
        self.preset_picker.setFocus()

    def _preset_plan(self):
        preset = get_gift_preset(self.preset_picker.currentData())
        assigned = self.memberships()
        changes, matches, kept, missing = [], [], [], []
        for taste, item_ids in preset.gifts.items():
            for item_id in item_ids:
                if item_id in assigned:
                    kept.append(item_id)
                elif item_id not in self.items:
                    missing.append(item_id)
                elif self.game_defaults.get(item_id) == taste:
                    matches.append(item_id)
                else:
                    changes.append((item_id, taste))
        return preset, changes, matches, kept, missing

    def refresh_preset(self):
        preset, changes, matches, kept, missing = self._preset_plan()
        self.preset_description.setText(preset.description)
        totals = Counter(taste for _, taste in changes)
        full = [taste.title() for taste, count in totals.items()
                if len(self.assignments[taste]) + count > MAX_GIFTS_PER_TASTE]
        change_label = f"{len(changes)} change" + ("" if len(changes) == 1 else "s")
        summary = [change_label, f"{len(matches)} already match"]
        if kept:
            summary.append(f"{len(kept)} kept")
        if missing:
            summary.append(f"{len(missing)} unavailable")
        detail = " · ".join(summary)
        if full:
            detail += f"\n{', '.join(full)} would exceed {MAX_GIFTS_PER_TASTE} personal choices."
        self.preset_plan_label.setText(detail)
        self.apply_preset_button.setText(f"Apply {change_label}")
        self.apply_preset_button.setEnabled(bool(changes) and not full)
        while self.preview_grid.count():
            previous = self.preview_grid.takeAt(0).widget()
            previous.hide()
            previous.deleteLater()
        columns = 1 if self.narrow else 2
        self.preview_grid.setColumnStretch(1, columns - 1)
        for index, (item_id, taste) in enumerate(changes):
            widget = QWidget()
            row = QHBoxLayout(widget)
            widget.setToolTip(self.item_tooltip(item_id))
            row.setContentsMargins(0, 4, 0, 4)
            art = label("")
            art.setPixmap(self.item_icon("(O)" + item_id).pixmap(QSize(30, 30), self.devicePixelRatioF()))
            row.addWidget(art)
            row.addWidget(label(self.title("(O)" + item_id), None, True), 1)
            row.addWidget(label(self.game_defaults.get(item_id, "unknown").title() + " →", "hint"))
            emblem = label("")
            emblem.setPixmap(taste_pixmap(taste, 14, self.devicePixelRatioF()))
            row.addWidget(emblem)
            row.addWidget(label(taste.title(), "muted"))
            self.preview_grid.addWidget(widget, index // columns, index % columns)
        base_names = {item["id"]: item["name"] for item in self.base_catalog["items"]}
        notes = []
        for group, ids in (("Already match", matches), ("Your choices kept", kept), ("Unavailable", missing)):
            if ids:
                names = [self._item_names.get(key, base_names.get(key, key)) for key in ids]
                notes.append(group + " · " + ", ".join(names))
        if not kept:
            notes.append("Your existing choices will be kept.")
        self.preset_notes.setText("\n".join(notes))

    def apply_preset(self):
        _, changes, _, _, _ = self._preset_plan()
        updated = deepcopy(self.assignments)
        for item_id, taste in changes:
            updated[taste].append("(O)" + item_id)
        if not changes or any(len(values) > MAX_GIFTS_PER_TASTE for values in updated.values()):
            self.refresh_preset()
            return False
        self._remember()
        self.assignments = updated
        with QSignalBlocker(self.search), QSignalBlocker(self.filter):
            self.search.clear()
            self.filter.setCurrentIndex(0)
        self.show_board()
        if self.expanded:
            self.expand_group(None)
        self.render(selected=[changes[0][0]])
        self.changed.emit()
        return True

    def _index_catalog(self):
        self._item_info = {}
        self.items = {item["id"]: item for item in self.catalog["items"]}
        self.names = {}
        for item in self.catalog["items"]:
            self.names.setdefault(item["name"].casefold(), []).append(item["id"])
        self._item_names = {}
        self._search_text = {}
        for key, record in self.items.items():
            name = record["name"]
            caption = name
            if len(self.names[name.casefold()]) > 1:
                caption = _DISPLAY_NAMES.get(key, f"{name} · {key}")
            self._item_names[key] = caption
            self._search_text[key] = f"{name} {caption} (O){key}".casefold()
        self.search.setPlaceholderText(f"Search all {len(self.items)} gifts…")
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
        if self.pages.currentWidget() == self.preset_preview:
            self.refresh_preset()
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
        self.wiki_entry.setVisible(bool(missing) or self.wiki_worker is not None)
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
        value = value.strip()
        if value.startswith("(O)"):
            return value[3:]
        if value.startswith("id:"):
            return value[3:]
        if value.startswith("tag:"):
            return value
        if value in self.items:
            return value
        if value.casefold() in GIFT_IDS:
            return GIFT_IDS[value.casefold()]
        matches = self.names.get(value.casefold(), [])
        return matches[0] if len(matches) == 1 else value

    def item_names(self):
        """Return ID-keyed display names, including disambiguated catalog entries."""
        return self._item_names.copy()

    def _refresh_descriptions(self):
        strings = game_item_strings(game_connection().content_root())
        if strings == self._strings:
            return
        self._strings = strings
        self._item_info.clear()
        self.render()
        if self.pages.currentWidget() == self.preset_preview:
            self.refresh_preset()
        self.catalog_changed.emit()

    def item_tooltip(self, key, warning=""):
        """One hover card for this object, independent of which group it is in."""
        if key not in self._item_info:
            self._item_info[key] = describe_item(key, self.items.get(key, {}), self._strings)
        origin, description = self._item_info[key]
        category = self.items.get(key, {}).get("category_name", "")
        note = " · ".join(filter(None, (origin, warning)))
        return _gift_tip(self._item_names.get(key, key), category, description, note)

    def title(self, value):
        return self._item_names.get(self.key(value), value)

    def memberships(self):
        """Return only the character's choices, including explicit Neutral."""
        return {self.key(value): taste for taste in ALL_GIFT_TASTES for value in self.assignments[taste]}

    def effective_memberships(self):
        """Resolve choices ahead of game defaults without inferring modded tastes."""
        resolved = {key: self.game_defaults[key] for key in self.items if key in self.game_defaults}
        resolved.update(self.memberships())
        for key in SPECIAL_GIFT_IDS:
            resolved.pop(key, None)
        return resolved

    def _tile(self, key, value, taste, chosen):
        known = key in self.items
        name = self.title(value)
        if key.startswith("tag:"):
            caption = name
            detail = "Context tag · This choice applies to all gifts matching the tag."
        elif not known:
            caption = name + " · not in catalog"
            detail = "Kept from an earlier item list. Load the matching list or reset this choice."
        elif key in SPECIAL_GIFT_IDS:
            caption = name + " · special"
            detail = "The game ignores this saved choice. Reset it to remove it from the project."
        elif not chosen and key not in self.game_defaults:
            caption = name + "\nUnknown"
            detail = ""
        else:
            caption = name
            detail = "Your choice" if chosen else ""
        item = QListWidgetItem(caption)
        item.setIcon(self.item_icon(value))
        item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        item.setData(Qt.ItemDataRole.UserRole, value)
        item.setData(PERSONAL_ROLE, chosen)
        spoken_taste = taste.title() if chosen or key in self.game_defaults else "Default taste unknown"
        item.setData(Qt.ItemDataRole.AccessibleTextRole, ", ".join(filter(None, (name, spoken_taste, detail))))
        if key.startswith("tag:"):
            item.setToolTip(f"<b>{_tooltip_text(name)}</b><br>{_tooltip_text(detail)}")
        else:
            warning = detail if not known or key in SPECIAL_GIFT_IDS else ""
            item.setToolTip(self.item_tooltip(key, warning))
            origin, description = self._item_info[key]
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, ". ".join(filter(None, (origin, description))))
        return item

    def render(self, *, selected=None, filtering=False):
        """Partition once by canonical ID. Search changes visibility, never ownership."""
        self._rendered = True
        self._search_timer.stop()
        if selected is None:
            selected = [self.key(v) for v in self.active_list.selected_values()] if self.active_list else []
        query = self.search.text().strip().casefold().split()
        category = self.filter.currentData()
        filtered = bool(query or category)
        choices = self.memberships()
        resolved = self.effective_memberships()
        # Put personal choices first and keep missing IDs editable. Unknown imported
        # items share the left column but have no assumed Neutral preference.
        values = {self.key(v): v for group in self.assignments.values() for v in group}
        missing = {key for key in values if key not in self.items and not key.startswith("tag:")}
        totals = Counter()
        matches = {}
        special = []
        for key in dict.fromkeys((*values, *self.items)):
            record = self.items.get(key)
            taste = choices.get(key, resolved.get(key, "neutral"))
            is_special = key in SPECIAL_GIFT_IDS and key not in choices
            if not is_special:
                totals[taste] += 1
            if category and (not record or record["category_name"] != category):
                continue
            if query and not all(word in self._search_text.get(key, key.casefold()) for word in query):
                continue
            if is_special:
                if filtered:
                    special.append(key)
                continue
            matches[key] = taste

        if filtering and len(matches) == 1:
            selected = list(matches)
        selected = [key for key in selected if key in matches]
        # A bulk reset can send selected gifts to several groups. Never leave
        # an invisible selection active in another group.
        if len({matches[key] for key in selected}) > 1:
            selected = []
        active = self.groups[matches[selected[0]]] if selected else None
        had_focus = self.active_list and self.active_list.hasFocus()
        self.active_list = active
        selected_keys = set(selected)
        rows = {taste: [] for taste in self.groups}
        for key, taste in matches.items():
            rows[taste].append(key)
        for taste, target in self.groups.items():
            scroll = target.verticalScrollBar().value()
            target.setUpdatesEnabled(False)
            try:
                with QSignalBlocker(target):
                    target.clear()
                    # Qt's auto policy can reserve a second scrollbar width in
                    # icon mode, pushing the last tile column to another row.
                    target.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn
                                                      if len(rows[taste]) > 1 else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                    target.total = totals[taste]
                    target.empty_text = "No matches" if filtered else "Drop gifts here"
                    for key in rows[taste]:
                        item = self._tile(key, values.get(key, "(O)" + key), taste, key in choices)
                        target.addItem(item)
                        if key in selected_keys:
                            if key == selected[0]:
                                target.setCurrentItem(item, target.selectionModel().SelectionFlag.NoUpdate)
                            item.setSelected(True)
                    self._update_count(taste)
                    if target == active:
                        target.scrollToItem(target.currentItem())
                    elif not filtering:
                        target.verticalScrollBar().setValue(scroll)
            finally:
                target.setUpdatesEnabled(True)
        if active and had_focus:
            active.setFocus()
        self.feedback.setText(f"{len(missing)} saved assignment(s) are outside this catalog. Review them before export." if missing else "")
        self.feedback.setVisible(bool(missing))
        self.special_notice.setText(", ".join(self._item_names[key] for key in special)
                                    + " · Special gift with no editable taste" if special else "")
        self.special_notice.setToolTip(self.item_tooltip(special[0]) if special else "")
        self.special_notice.setVisible(bool(special))
        self.results.setText(f"{len(matches)} matching gift" + ("" if len(matches) == 1 else "s"))
        self.results.setVisible(filtered)
        self.keyboard_hint.setVisible(not filtered)
        self._update_selection_buttons()

    def _update_selection_buttons(self):
        active = self.active_list
        values = active.selected_values() if active else []
        keys = [self.key(value) for value in values]
        personal = self.memberships()
        chosen = sum(key in personal for key in keys)
        locked = any(key in SPECIAL_GIFT_IDS for key in keys)
        if len(values) == 1:
            name = self.title(values[0])
            if locked:
                detail = "Special gift · Fixed by game"
            elif not chosen and keys[0] not in self.game_defaults:
                detail = "Default unknown"
            else:
                detail = active.taste.title() + (" · Your choice" if chosen else "")
        elif values:
            name = f"{len(values)} gifts selected"
            detail = f"{chosen} personal choice" + ("" if chosen == 1 else "s")
        else:
            name = "Select a gift"
            detail = "Choose a taste"
        self.selected_name.setText(name)
        self.selected_name.setToolTip(active.selectedItems()[0].toolTip() if len(keys) == 1 else _tooltip_text(name))
        self.selected_taste.setText(detail)
        for taste, widget in self.taste_buttons.items():
            current = bool(keys) and all(personal.get(key, self.game_defaults.get(key)) == taste for key in keys)
            widget.setChecked(current)
            widget.setEnabled(bool(keys) and not current and not locked)
        self.reset_button.setVisible(bool(chosen))
        if len(keys) == 1 and keys[0] in self.game_defaults and keys[0] in self.items:
            self.reset_button.setText("Reset to " + self.game_defaults[keys[0]].title())
        elif len(keys) == 1:
            self.reset_button.setText("Remove choice")
        else:
            self.reset_button.setText("Reset to defaults")

    def select_list(self, target):
        if not target.selectedItems():
            if self.active_list is target:
                self.active_list = None
        else:
            self.active_list = target
            for other in self.groups.values():
                if other is not target:
                    with QSignalBlocker(other):
                        other.clearSelection()
        self._update_selection_buttons()

    def assign_selected(self, taste):
        if self.active_list is None:
            return False
        if taste and not self.taste_buttons[taste].isEnabled():
            return False
        return self.assign_items(self.active_list.selected_values(), taste)

    def assign_items(self, values, taste):
        """Choose a personal taste, or reset to the inherited one with None."""
        if not values or (taste is not None and taste not in ALL_GIFT_TASTES):
            return False
        keys = {self.key(value) for value in values}
        saved = {self.key(v): v for entries in self.assignments.values() for v in entries}
        if keys - self.items.keys() - saved.keys():
            return False
        if taste and keys & SPECIAL_GIFT_IDS:
            return False
        updated = {
            name: [value for value in entries if name == taste or self.key(value) not in keys]
            for name, entries in self.assignments.items()
        }
        if taste:
            seen = {self.key(value) for value in updated[taste]}
            for value in values:
                key = self.key(value)
                if key not in seen:
                    updated[taste].append("(O)" + key if key in self.items else saved[key])
                    seen.add(key)
            if len(updated[taste]) > MAX_GIFTS_PER_TASTE:
                self.feedback.setText(f"A taste can contain up to {MAX_GIFTS_PER_TASTE} personal choices. Select fewer items.")
                self.feedback.show()
                return False
        if updated == self.assignments:
            return False
        self._remember()
        self.assignments = updated
        if self.expanded:
            self.expand_group(None)
        self.render(selected=[self.key(v) for v in values])
        self.changed.emit()
        return True

    def load(self, gifts):
        self._reset_undo()
        new_assignments = {taste: list(gifts.get(taste, [])) for taste in ALL_GIFT_TASTES}
        same_assignments = self._rendered and new_assignments == self.assignments
        self.original = deepcopy(gifts)
        self.assignments = new_assignments
        if not same_assignments:
            if self.expanded:
                self.expand_group(None)
            self.render()
        if self.pages.currentWidget() == self.preset_preview:
            self.refresh_preset()

    def dump(self):
        """Save personal tastes only. Conversations owns any reaction fields."""
        result = deepcopy(self.original)
        for taste, values in self.assignments.items():
            result[taste] = [self._saved_value(value) for value in values]
        if not result["neutral"]:
            result.pop("neutral")
        return result

    def _saved_value(self, value):
        """Keep legacy references verbatim unless export needs a qualified catalog ID."""
        key = self.key(value)
        if key not in self.items or value.startswith("(O)"):
            return value
        try:
            if _gift_id(value) == key:
                return value
        except ValueError:
            # Catalog names such as Diamond aren't all known to the exporter.
            pass
        return "(O)" + key

    def load_catalog_snapshot(self, snapshot):
        validated = validate_catalog(snapshot) if snapshot is not None else None
        if self._indexed and validated == self.custom_catalog:
            return
        self._reset_undo()
        self.custom_catalog = validated
        self.catalog = self.custom_catalog or self.base_catalog
        self._index_catalog()
        self.catalog_changed.emit()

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
