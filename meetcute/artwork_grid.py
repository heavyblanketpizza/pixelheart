"""Action-based gallery and exact-source sheet with a shared cell selection."""
from __future__ import annotations

from dataclasses import dataclass
from html import escape

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPolygon
from PySide6.QtWidgets import QAbstractScrollArea, QFrame, QToolTip

from .skin import COLORS, ui_font


def ink(key):
    return QColor(COLORS[key])


def draw_cell(painter, sheet, pixmap, index, bounds, span=1, flip=False):
    """Paint the full cell, preserving the original origin, margins and HD artwork."""
    if (not sheet or not 0 <= index <= sheet.frame_count - span
            or index % sheet.columns + span > sheet.columns):
        return False
    x, y, w, h = sheet.frame_rect(index)
    painter.save()
    # Downsample only in the display path for continuous-tone portrait masters.
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,
                          sheet.kind == "portrait" and not sheet.native and w > bounds.width())
    if flip:
        painter.translate(bounds.x() * 2 + bounds.width(), 0)
        painter.scale(-1, 1)
    painter.drawPixmap(bounds, pixmap, QRect(x, y, w * span, h))
    painter.restore()
    return True


def centered(rect, width, height):
    inner = QRect(0, 0, width, height)
    inner.moveCenter(rect.center())
    return inner


@dataclass
class _Caption:
    rect: QRect
    name: str
    detail: str
    heading: bool = False
    tip: str = ""
    warning: bool = False


@dataclass
class _Tile:
    """A visible occurrence, possibly a joined pose or a filtered-out neighbor."""

    rect: QRect
    cells: tuple[int, ...]
    action_id: str = ""
    target: int | None = None

    @property
    def key(self):
        return self.action_id, self.cells[0]


class ArtworkGrid(QAbstractScrollArea):
    """One tab stop. Pose occurrences drive drawing, physical IDs drive edits."""

    selected = Signal(int)
    activated = Signal()
    play = Signal(object)  # stable action ID, or -1 for all walks
    review = Signal(str)
    picks_changed = Signal()
    options = Signal(QPoint)
    toggle_play = Signal()
    jump = Signal(str)
    zoom_by = Signal(int)
    zoom_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(150, 95)
        self.setAccessibleName("Artwork gallery")
        self.sheet = self.context = self.pixmap = None
        self.sheet_view = False
        self.grid_lines = self.indices = True
        self.gallery_indices = True
        self.pick_mode = False
        self.picked: set[int] = set()
        self.checked_actions: set[str] = set()
        self._anchor = None
        self.action_id = ""
        self.action_scope: str | None = None
        self._allow_review = True
        self.actions = ()
        self._actions = {}
        self.collapsed: set[str] = set()
        self._filtered_collapsed: set[str] = set()
        self.gallery_zoom = 2
        self.auto_gallery_zoom = True
        self.sheet_zoom = None
        self.zoom = 2
        self.selected_index = 0
        self.marks = {}
        self.filter_indices = None
        self.rects: dict[int, QRect] = {}
        self.rows: list[list[int]] = []
        self.captions: list[_Caption] = []
        self.players: list[tuple[QRect, str | int, str]] = []
        self.reviewers: list[tuple[QRect, str]] = []
        self.sections: dict[str, QRect] = {}
        self.occurrences: dict[tuple[str, int], QRect] = {}
        self._headers: dict[str, QRect] = {}
        self._tiles: list[_Tile] = []
        self._nav: list[list[_Tile]] = []
        self._hidden: dict[tuple[str, int], str] = {}
        self._first: dict[int, str] = {}
        self._hover = None
        self._player = None
        self._blanks = set()
        self._geometry = None

    @property
    def allow_review(self):
        return self._allow_review

    @allow_review.setter
    def allow_review(self, value):
        if self._allow_review != value:
            self._allow_review = value
            self.reflow()

    @property
    def _folded(self):
        return self.collapsed if self.filter_indices is None else self._filtered_collapsed

    def sizeHint(self):
        return QSize(520, 440)

    def setup(self, sheet, context, pixmap, index):
        changed = not (sheet and self.sheet and self.sheet.png == sheet.png and self.context.owner == context.owner)
        self.sheet, self.context, self.pixmap = sheet, context, pixmap
        self.actions = context.actions if sheet and sheet.kind == "sprite" else ()
        self._actions = {a.id: a for a in self.actions}
        self._first = {}
        for a in self.actions:
            for i in a.cells:
                self._first.setdefault(i, a.id)
        self._titles = context.action_titles if self.actions else {}
        if changed:
            self.collapsed = {"Empty slots", "Events"}
            self._anchor = None
            self.picked.clear()
            self.checked_actions.clear()
        if changed or self.action_id not in self._actions:
            self.action_id = self._first.get(index, "")
        self._filtered_collapsed.clear()
        self.selected_index = index
        self._blanks = set(sheet.blank_frames) if sheet else set()
        self.filter_indices = None
        self._hover = self._player = None
        self.reflow()

    def _rect(self, index):
        return self.occurrences.get((self.action_id, index), self.rects.get(index))

    def frame_rect(self, index):
        rect = self._rect(index)
        return (rect.translated(-self.horizontalScrollBar().value(), -self.verticalScrollBar().value())
                if rect is not None else QRect())

    def _expand_target(self, index):
        key = self.action_id, index
        if key not in self._hidden and key not in self.occurrences:
            key = self._first.get(index), index
        if section := self._hidden.get(key):
            self._folded.discard(section)
            self.reflow()
            return True
        return False

    def reveal(self, index, *, center=False):
        """Keep keyboard and jump targets fully visible. Never fit the entire sheet."""
        self._expand_target(index)
        rect = self._rect(index)
        if not rect:
            return
        header = self._headers.get(self.action_id)
        if (header and (self.action_id, index) in self.occurrences
                and rect.bottom() - header.top() + 10 <= self.viewport().height()):
            rect = rect.united(header)
        for bar, start, end, size in (
            (self.verticalScrollBar(), rect.top(), rect.bottom(), self.viewport().height()),
            (self.horizontalScrollBar(), rect.left(), rect.right(), self.viewport().width()),
        ):
            if center or end - start > size:
                bar.setValue((start + end - size) // 2)
            elif start < bar.value():
                bar.setValue(start - 4)
            elif end >= bar.value() + size:
                bar.setValue(end - size + 5)

    def select(self, index, *, scroll=True, announce=True):
        self.selected_index = index
        if scroll or self._expand_target(index):
            self.reveal(index)
        if announce and self.sheet:
            self.setAccessibleDescription(self.describe(index))
        self.viewport().update()

    def describe(self, index, action_id=None):
        if index is None or self.sheet is None:
            return ""
        prefix = "$" if self.sheet.kind == "portrait" else "#"
        action = self._actions.get(self.action_id if action_id is None else action_id)
        title = action.name if action and index in action.cells else ""
        parts = [self.sheet.label, title, f"{prefix}{index}", self.context.labels.get(index, "")]
        if index in self._blanks:
            parts.append("Transparent")
        parts.append({"good": "Reviewed", "flag": "Flagged"}.get(self.marks.get(index), ""))
        return " · ".join(filter(bool, parts))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._geometry != self.viewport().size():
            was_visible = self.frame_rect(self.selected_index).intersects(
                QRect(QPoint(0, 0), self._geometry or event.oldSize()))
            self.reflow()
            if was_visible and (self.action_id, self.selected_index) not in self._hidden:
                self.reveal(self.selected_index)

    def reflow(self):
        previous_zoom = self.zoom
        self.rects.clear()
        self.captions.clear()
        self.rows.clear()
        self.players.clear()
        self.reviewers.clear()
        self.sections.clear()
        self.occurrences.clear()
        self._headers.clear()
        self._tiles.clear()
        self._nav.clear()
        self._hidden.clear()
        self._hover = self._player = None
        self._geometry = self.viewport().size()
        width, height = self._geometry.width(), self._geometry.height()
        w, h = width, 0
        if self.sheet and self.sheet_view:
            w, h = self._source_layout(width)
        elif self.sheet:
            ids = [i for i in range(self.sheet.frame_count)
                   if self.filter_indices is None or i in self.filter_indices]
            if self.sheet.kind == "portrait":
                h = self._portraits(ids, width)
            else:
                h = self._sprites(ids, width)
        if self.sheet and (self.sheet_view or self.sheet.kind == "portrait"):
            for row in self.rows:
                tiles = [_Tile(self.rects[i], (i,), target=i) for i in row]
                self._nav.append(tiles)
                self._tiles.extend(tiles)
        for bar, span, size in ((self.horizontalScrollBar(), w, width),
                                (self.verticalScrollBar(), h, height)):
            bar.setPageStep(size)
            bar.setSingleStep(28)
            bar.setRange(0, max(0, span - size))
        self.viewport().update()
        if previous_zoom != self.zoom:
            self.zoom_changed.emit()

    def _source_layout(self, width):
        sheet = self.sheet
        w, h = sheet.display_size
        auto = (width - 50) // (w * sheet.columns)
        self.zoom = self.sheet_zoom or max(1 if sheet.kind == "portrait" else 3, min(6, auto))
        w, h = w * self.zoom, h * self.zoom
        x = max(38, (width - w * sheet.columns + 30) // 2)
        y = 10
        for r in range(sheet.frame_count // sheet.columns):
            self.captions.append(_Caption(QRect(0, y, x - 8, h), str(r + 1), ""))
            ids = list(range(r * sheet.columns, (r + 1) * sheet.columns))
            self.rows.append(ids)
            for col, i in enumerate(ids):
                self.rects[i] = QRect(x + col * w, y, w, h)
            y += h
        return x + w * sheet.columns + 8, y + 10

    def _portraits(self, ids, width):
        # The default 96 px HD thumbnail scales smoothly. Native art stays at integer pixels.
        side = 64 * self.gallery_zoom
        if self.gallery_zoom == 2 and not self.sheet.native:
            side = 96
        if self.sheet.native and self.gallery_zoom == 2 and 365 <= width < 455:
            side = 64
        self.zoom = side / 64
        columns = max(1, (width - 12) // max(94, side + 18))
        cell = max(1, (width - 12) // columns)
        side = min(side, max(32, cell - 12))
        self.image_size = QSize(side, side)
        height = side + 42
        y = 6
        for start in range(0, len(ids), columns):
            row = ids[start:start + columns]
            self.rows.append(row)
            for c, i in enumerate(row):
                self.rects[i] = QRect(9 + c * cell, y + 3, cell - 6, height - 6)
            y += height
        return y + 6

    def _sprites(self, ids, width):
        if self.auto_gallery_zoom:
            # Avoid toggling density when the scrollbar appears.
            safe_width = self.maximumViewportSize().width() - self.verticalScrollBar().sizeHint().width()
            self.gallery_zoom = 3 if (safe_width >= 562 and self.viewport().height() >= 368
                                      or safe_width >= 370 and self.viewport().height() >= 660) else 2
        self.zoom = self.gallery_zoom
        w, h = self.sheet.display_size
        self.image_size = QSize(w * self.zoom, h * self.zoom)
        self._show_ids = self.gallery_indices or self.filter_indices is not None
        self._tile_height = self.image_size.height() + (25 if self._show_ids else 10)
        self._tile_width = max(54, self.image_size.width() + 10)
        self._button_font = QFontMetrics(ui_font(12, semibold=True))
        sections = {}
        matches = set(ids)
        for action in self.actions:
            if self.action_scope is not None and action.id != self.action_scope:
                continue
            if self.filter_indices is not None and matches.isdisjoint(action.cells):
                continue
            poses = [p for p in action.poses if p and all(0 <= i < self.sheet.frame_count for i in p)]
            if self.filter_indices is not None and (
                    action.section == "Empty slots"
                    or (action.source == "Still poses" and action.name == "Unassigned")):
                # Unassigned cells do not form a sequence. A single matching
                # cell in a tall sheet shouldn't reveal hundreds of neighbors.
                poses = [p for p in poses if not matches.isdisjoint(p)]
            if not poses and not action.issues:
                continue
            sections.setdefault(action.section, []).append((action, poses))

        x, y, inner = 6, 4, max(1, width - 12)
        for name, groups in sections.items():
            folded = name in self._folded
            bounds = QRect(x, y, inner, 34)
            self.sections[name] = bounds
            header = bounds.adjusted(26, 0, -7, 0)
            if (name == "Movement" and not folded and len(groups) == 4
                    and all(a.playable for a, _ in groups) and self.sheet.frame_count >= 16):
                text = "Play all walks"
                play_w = self._button_font.horizontalAdvance(text) + 32
                if header.width() >= play_w + 85:
                    self.players.append((QRect(header.right() - play_w, y + 3, play_w, 27), -1, text))
                    header.adjust(0, 0, -play_w - 6, 0)
                else:
                    self.players.append((QRect(x, y + 37, min(inner, play_w), 27), -1, text))
                    y += 32
            count = len({i for a, _ in groups for i in a.cells if i in matches})
            self.captions.append(_Caption(header, name, f"{count} slot" + ("s" if count != 1 else ""), True))
            y += 37
            if folded:
                for a, poses in groups:
                    for pose in poses:
                        for i in pose:
                            self._hidden[a.id, i] = name
                continue
            y += 1
            pending = iter(groups)
            group = next(pending, None)
            while group:
                following = next(pending, None)
                left = self._group_width(*group)
                right = self._group_width(*following) if following else 0
                if following and left + right + 12 <= inner:
                    # Share unused space proportionally. A three-pose group and
                    # a single still can coexist without pretending to be a row.
                    extent = (inner - 12) * left // (left + right)
                    a, end_a = self._action(*group, x, y, extent)
                    b, end_b = self._action(*following, x + extent + 12, y, inner - extent - 12)
                    self._add_rows(a, b)
                    y = max(end_a, end_b)
                    group = next(pending, None)
                else:
                    rows, y = self._action(*group, x, y, inner)
                    self._add_rows(rows)
                    group = following
            y += 3

        # Public frame geometry and progress count physical slots once. Dim
        # neighbors stay on the canvas but are excluded from filtered counts.
        for tile in self._tiles:
            for i in tile.cells:
                self.occurrences[tile.action_id, i] = tile.rect
                if i in matches:
                    self.rects.setdefault(i, tile.rect)
        for (_, i), section in self._hidden.items():
            if i in matches:
                self.rects.setdefault(i, self.sections[section])
        self.rects = dict(sorted(self.rects.items()))
        return y + 4

    def _group_width(self, action, poses):
        controls = (68 if self.allow_review else 0) + (64 if action.playable else 0)
        name = min(132, self._button_font.horizontalAdvance(action.name) + 14)
        return max(134, name + controls, len(poses) * (self._pose_width(poses) + 5) - 5)

    def _pose_width(self, poses):
        span = max(map(len, poses), default=1)
        return max(self._tile_width, self.image_size.width() * span + 12 if span > 1 else 0)

    def _action(self, action, poses, x, y, width):
        """Lay out one header and an entire wrap of distinct poses."""
        minimum = self._pose_width(poses)
        tile_limit = max(114, minimum + 25)
        # Keep controls near the art on wide monitors, including single stills.
        width = min(width, max(310, len(poses) * tile_limit - 5))
        right = x + width
        review = self.allow_review and bool(poses)
        play = action.playable and bool(poses)
        play_w = self._button_font.horizontalAdvance("Play") + 29
        review_w = self._button_font.horizontalAdvance("✓ Review") + 12
        ctrl = (review_w + 5 if review else 0) + (play_w + 5 if play else 0)
        stacked = width - ctrl < 72
        by = y + (26 if stacked else 2)
        if review:
            right -= review_w
            self.reviewers.append((QRect(right, by, review_w, 27), action.id))
            right -= 5
        if play:
            right -= play_w
            self.players.append((QRect(right, by, play_w, 27), action.id, "Play"))
            right -= 5
        info = f"{len(poses)} pose" + ("s" if len(poses) != 1 else "")
        if action.playable and action.steps != len(poses):
            info += f" · {action.steps} steps"
        if self.filter_indices is not None:
            n = sum(i in self.filter_indices for i in action.cells)
            if n < len(action.cells):
                info = f"{n} of {len(action.cells)} match"
        name = self._titles.get(action.id, action.name)
        if action.section == "Movement" and poses:
            arrow = {0: "↓", 4: "→", 8: "↑", 12: "←"}.get(poses[0][0], "")
            name = (arrow + "  " + name.removeprefix("Walk ").capitalize()) if arrow else name
        warning = bool(action.issues)
        if warning:
            name = "!  " + name
        box = QRect(x + 2, y, max(1, (width if stacked else right - x) - 4), 24 if stacked else 31)
        tip = " · ".join(filter(None, (name, info, action.source, *action.issues)))
        self.captions.append(_Caption(box, name, info, tip=tip, warning=warning))
        self._headers[action.id] = QRect(x, y, width, by - y + 27)
        y = by + 32
        rows = []
        if poses:
            columns = max(1, (width + 5) // (minimum + 5))
            if len(poses) > columns:
                # Balance long actions over lines, e.g. eight poses as 4+4
                # instead of a full line of seven with a single orphan.
                lines = (len(poses) + columns - 1) // columns
                columns = (len(poses) + lines - 1) // lines
            else:
                columns = len(poses)
            stride = min((width + 5) // columns, tile_limit)
            for start in range(0, len(poses), columns):
                row = []
                for col, pose in enumerate(poses[start:start + columns]):
                    rect = QRect(x + col * stride, y, stride - 5, self._tile_height)
                    target = next((i for i in pose if self.filter_indices is None or i in self.filter_indices), None)
                    tile = _Tile(rect, pose, action.id, target)
                    self._tiles.append(tile)
                    if target is not None:
                        row.append(tile)
                if row:
                    rows.append(row)
                y += self._tile_height + 5
        return rows, y + 4

    def _add_rows(self, left, right=()):
        for n in range(max(len(left), len(right))):
            row = (left[n] if n < len(left) else []) + (right[n] if n < len(right) else [])
            self._nav.append(row)
            self.rows.append([t.target for t in row])

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.fillRect(event.rect(), ink("paper"))
        if not self.rects and not self.captions:
            painter.setPen(ink("muted"))
            painter.drawText(self.viewport().rect().adjusted(8, 8, -8, -8),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             "No matching frames. Choose Show all." if self.sheet else "No artwork selected.")
            return
        x, y = self.horizontalScrollBar().value(), self.verticalScrollBar().value()
        painter.translate(-x, -y)
        exposed = event.rect().translated(x, y)
        normal, name, head = ui_font(11), ui_font(12, semibold=True), ui_font(14, semibold=True)
        middle = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        for section, box in self.sections.items():
            if not box.intersects(exposed):
                continue
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink("pressed" if self._player == ("section", section) else "highlight"))
            painter.drawRoundedRect(box, 4, 4)
            p = QPoint(box.left() + 13, box.center().y())
            points = ((-3, -5), (3, 0), (-3, 5)) if section in self._folded else ((-5, -3), (5, -3), (0, 3))
            painter.setBrush(ink("muted"))
            painter.drawPolygon(QPolygon([p + QPoint(*xy) for xy in points]))
        for cap in self.captions:
            box = cap.rect
            if not exposed.intersects(box):
                continue
            if self.sheet_view:
                painter.setPen(ink("muted"))
                painter.setFont(normal)
                painter.drawText(box, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, cap.name)
                continue
            painter.setPen(ink("warning" if cap.warning else "text"))
            painter.setFont(head if cap.heading else name)
            title = painter.fontMetrics().elidedText(cap.name, Qt.TextElideMode.ElideRight, box.width())
            painter.drawText(box, middle, title)
            offset = painter.fontMetrics().horizontalAdvance(title) + 8
            painter.setFont(normal)
            painter.setPen(ink("muted"))
            if box.width() >= offset + painter.fontMetrics().horizontalAdvance(cap.detail):
                painter.drawText(box.adjusted(offset, 0, 0, 0), middle, cap.detail)
        for box, index, text in self.players:
            if not exposed.intersects(box):
                continue
            painter.setPen(QPen(ink("success_rule")))
            painter.setBrush(ink("success_soft" if self._player == ("play", index) else "paper"))
            painter.drawRoundedRect(box.adjusted(0, 0, -1, -1), 4, 4)
            painter.setFont(name)
            painter.setPen(ink("success"))
            text_w = painter.fontMetrics().horizontalAdvance(text)
            cx, cy = box.center().x() - text_w // 2 - 5, box.center().y()
            painter.setBrush(ink("success"))
            painter.drawPolygon(QPolygon([QPoint(cx, cy - 4), QPoint(cx + 6, cy), QPoint(cx, cy + 4)]))
            painter.drawText(box.adjusted(11, 0, 0, 0), Qt.AlignmentFlag.AlignCenter, text)
        for box, key in self.reviewers:
            if not exposed.intersects(box):
                continue
            done = key in self.checked_actions
            painter.setPen(QPen(ink("success_rule" if done else "rule")))
            painter.setBrush(ink("highlight" if self._player == ("review", key) else "paper"))
            painter.drawRoundedRect(box.adjusted(0, 0, -1, -1), 4, 4)
            painter.setPen(ink("success" if done else "muted"))
            painter.setFont(name)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, "✓ Review" if done else "Review")
        portrait = self.sheet.kind == "portrait"
        active_id = self.action_id
        if (active_id, self.selected_index) not in self.occurrences:
            active_id = self._first.get(self.selected_index)
        linked = ()
        if self.sheet_view:
            action = self._actions.get(active_id)
            if action:
                linked = next((p for p in action.poses if self.selected_index in p), ())
        for tile in self._tiles:
            index, rect = tile.cells[0], tile.rect
            if not exposed.intersects(rect):
                continue
            active = self.selected_index in tile.cells and (not tile.action_id or tile.action_id == active_id)
            hovered = tile.key == self._hover
            blank = all(i in self._blanks for i in tile.cells)
            show_ids = self.sheet_view or portrait or self._show_ids
            value = " + ".join(("$" if portrait else "#") + str(i) for i in tile.cells)
            if tile.target is None and not active:
                painter.setOpacity(0.43)
            if self.sheet_view:
                if self.grid_lines:
                    painter.setPen(ink("rule"))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRect(rect.adjusted(0, 0, -1, -1))
                image = rect
            else:
                painter.setPen(ink("cedar_mid" if hovered else "table_grid"))
                painter.setBrush(ink("success_soft" if active else "highlight" if hovered else "page"))
                painter.drawRoundedRect(rect.adjusted(0, 0, -1, -1), 4, 4)
                image = centered(rect.adjusted(0, 0, 0, -20 if show_ids else 0),
                                 self.image_size.width() * len(tile.cells), self.image_size.height())
            draw_cell(painter, self.sheet, self.pixmap, index, image, len(tile.cells))
            if blank and not self.sheet_view:
                painter.setFont(normal)
                painter.setPen(ink("muted"))
                painter.drawText(image.adjusted(-8, 0, 8, 0), Qt.AlignmentFlag.AlignCenter, "Blank")
            if self.sheet_view and self.indices and rect.width() >= 32:
                painter.setFont(normal)
                tag = QRect(rect.x() + 1, rect.y() + 1,
                            min(rect.width() - 2, painter.fontMetrics().horizontalAdvance(value) + 7), 15)
                painter.fillRect(tag, ink("paper"))
                painter.setPen(ink("muted"))
                painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, value)
            elif not self.sheet_view and show_ids:
                painter.setFont(name if active else normal)
                painter.setPen(ink("success" if active else "muted"))
                if portrait:
                    value += "  " + self.context.labels.get(index, "")
                box = rect.adjusted(4, rect.height() - 22, -4, -3)
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter,
                                 painter.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, box.width()))
            if active or (hovered and self.sheet_view) or index in linked:
                painter.setPen(QPen(ink("primary" if active or index in linked else "cedar_mid"),
                                    2 if active or index in linked else 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(rect.adjusted(1, 1, -1, -1))
                if active:
                    painter.fillRect(rect.x() + 1, rect.bottom() - 2, rect.width() - 2, 3, ink("primary"))
                    if self.hasFocus():
                        painter.setPen(QPen(ink("text"), 1, Qt.PenStyle.DotLine))
                        painter.drawRect(rect.adjusted(3, 3, -4, -4))
            if self.picked.intersection(tile.cells):
                painter.setPen(QPen(ink("gold"), 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(rect.adjusted(2, 2, -3, -3))
                badge = QRect(rect.left() + 3, rect.bottom() - 18, 16, 16)
                painter.fillRect(badge, ink("gold_soft"))
                painter.setPen(ink("gold_ink"))
                painter.setFont(name)
                painter.drawText(badge, Qt.AlignmentFlag.AlignCenter,
                                 "+" if self.picked.issuperset(tile.cells) else "±")
            good = all(self.marks.get(i) == "good" for i in tile.cells)
            if good or any(self.marks.get(i) == "flag" for i in tile.cells):
                badge = QRect(rect.right() - 17, rect.top() + 3, 15, 15)
                painter.fillRect(badge, ink("success_soft" if good else "warning_soft"))
                painter.setPen(ink("success" if good else "warning"))
                painter.setFont(head)
                painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, "✓" if good else "!")
            painter.setOpacity(1)

    def _position(self, point):
        return point + QPoint(self.horizontalScrollBar().value(), self.verticalScrollBar().value())

    def _hit(self, point):
        pos = self._position(point)
        for box, key, _ in self.players:
            if box.contains(pos):
                return None, ("play", key)
        for box, key in self.reviewers:
            if box.contains(pos):
                return None, ("review", key)
        for name, box in self.sections.items():
            if box.contains(pos):
                return None, ("section", name)
        return next((tile for tile in self._tiles if tile.rect.contains(pos)), None), None

    def mouseMoveEvent(self, event):
        tile, button = self._hit(event.position().toPoint())
        hover = tile.key if tile else None
        if (hover, button) != (self._hover, self._player):
            self._hover, self._player = hover, button
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if tile or button
                                      else Qt.CursorShape.ArrowCursor)
            self.viewport().update()

    def _tip(self, point):
        tile, button = self._hit(point)
        if tile:
            lines = [self.describe(i, tile.action_id or self.action_id) for i in tile.cells]
            if tile.target is None:
                lines.append("Outside the current filter · Click to show in context")
            if not self.sheet_view and tile.action_id:
                also = [a.name for a in self.actions if a.id != tile.action_id
                        and not set(tile.cells).isdisjoint(a.cells)]
                if also:
                    lines.append("Also in " + ", ".join(also))
            return "\n".join(lines)
        if button:
            kind, key = button
            if kind == "section":
                return ("Expand " if key in self._folded else "Collapse ") + key
            if key == -1:
                return "Play all walks"
            action = self._actions[key]
            title = self._titles.get(key, action.name)
            if kind == "review":
                return "Review " + title + (" · Animation checked" if key in self.checked_actions else "")
            return "Play " + title + f" · {action.steps} steps"
        pos = self._position(point)
        return next((cap.tip for cap in self.captions if cap.rect.contains(pos)), "")

    def viewportEvent(self, event):
        if event.type() == event.Type.ToolTip:
            if tip := self._tip(event.pos()):
                QToolTip.showText(event.globalPos(), "<qt>" + escape(tip).replace("\n", "<br>") + "</qt>",
                                  self.viewport())
                return True
        if event.type() == event.Type.Leave:
            self._hover = self._player = None
            self.viewport().update()
        return super().viewportEvent(event)

    def _fold(self, section):
        top = self.sections[section].top() - self.verticalScrollBar().value()
        self._folded.symmetric_difference_update({section})
        self.reflow()
        self.verticalScrollBar().setValue(self.sections[section].top() - max(0, top))
        self.setAccessibleDescription(section + (" collapsed" if section in self._folded else " expanded"))

    def clear_picks(self):
        self._anchor = None
        if self.picked:
            self.picked.clear()
            self.picks_changed.emit()
            self.viewport().update()

    def _current_tile(self):
        target = self._rect(self.selected_index)
        return next((t for t in self._tiles if t.rect is target), None)

    def _pick(self, tile, *, extend=False):
        if extend:
            flat = [t for row in self._nav for t in row]
            anchor = self._anchor or self._current_tile()
            if anchor in flat and tile in flat:
                lo, hi = sorted((flat.index(anchor), flat.index(tile)))
                self.picked.update(i for t in flat[lo:hi+1] for i in t.cells)
                self._anchor = anchor
            else:
                self.picked.update(tile.cells)
        elif self.picked.issuperset(tile.cells):
            self.picked.difference_update(tile.cells)
        else:
            self.picked.update(tile.cells)
        if not extend:
            self._anchor = tile
        self.picks_changed.emit()
        self.viewport().update()

    def _choose(self, tile):
        target = tile.target if tile.target is not None else tile.cells[0]
        if tile.action_id:
            self.action_id = tile.action_id
        elif self.action_id not in self._actions or target not in self._actions[self.action_id].cells:
            self.action_id = self._first.get(target, "")
        self.selected.emit(target)

    def mousePressEvent(self, event):
        self.setFocus()
        tile, button = self._hit(event.position().toPoint())
        left = event.button() == Qt.MouseButton.LeftButton
        if tile:
            if left and self.sheet.kind == "sprite" and (self.allow_review or self.pick_mode):
                mods = event.modifiers()
                extend = mods & Qt.KeyboardModifier.ShiftModifier
                if self.pick_mode or extend or mods & Qt.KeyboardModifier.ControlModifier:
                    self._pick(tile, extend=bool(extend))
                else:
                    self.clear_picks()
            self._choose(tile)
        elif left and button:
            kind, key = button
            if kind == "section":
                self._fold(key)
            elif kind == "review":
                self.review.emit(key)
            else:
                self.play.emit(key)

    def mouseReleaseEvent(self, event):
        # Press handles selection immediately. Own the matching release too.
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._hit(event.position().toPoint())[0] is not None:
            self.activated.emit()

    def contextMenuEvent(self, event):
        if self.selected_index in self.rects:
            self.options.emit(event.globalPos())

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.viewport().update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.viewport().update()

    def _destination(self, key):
        keys = Qt.Key
        flat = [tile for row in self._nav for tile in row]
        current = self._current_tile()
        if self.filter_indices is not None and not self.sheet_view:
            # Scan a filtered result by slot ID. The vertical keys still follow
            # actual screen positions across different-sized action groups.
            flat.sort(key=lambda tile: tile.target)
        if key == keys.Key_End:
            return flat[-1]
        if key == keys.Key_Home or current not in flat:
            return flat[0]
        if key in (keys.Key_Left, keys.Key_Right):
            n = flat.index(current) + (1 if key == keys.Key_Right else -1)
            return flat[max(0, min(len(flat) - 1, n))]
        r = next(j for j, row in enumerate(self._nav) if current in row)
        r += 1 if key == keys.Key_Down else -1
        row = self._nav[max(0, min(len(self._nav) - 1, r))]
        return min(row, key=lambda t: abs(t.rect.center().x() - current.rect.center().x()))

    def _jump_section(self, current, delta):
        """Reach a folded section without a pointer or an existing selection there."""
        names = list(self.sections)
        start = names.index(current) if current in self.sections else (-1 if delta > 0 else 0)
        for distance in range(1, len(names) + 1):
            section = names[(start + delta * distance) % len(names)]
            if section in self._folded:
                self._fold(section)
            tile = next((t for t in self._tiles
                         if t.target is not None and self._actions[t.action_id].section == section), None)
            if tile:
                self._choose(tile)
                self.verticalScrollBar().setValue(self.sections[section].top())
                return

    def keyPressEvent(self, event):
        key = event.key()
        keys = Qt.Key
        ctrl = event.modifiers() & Qt.KeyboardModifier.ControlModifier
        shift = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        can_pick = self.sheet and self.sheet.kind == "sprite" and (self.allow_review or self.pick_mode)
        action = self._actions.get(self.action_id)
        if key in (keys.Key_Return, keys.Key_Enter):
            self.activated.emit()
        elif key == keys.Key_Space and can_pick and (ctrl or self.pick_mode):
            if tile := self._current_tile():
                self._pick(tile)
        elif key == keys.Key_Space:
            self.toggle_play.emit()
        elif key == keys.Key_Escape and self.picked:
            self.clear_picks()
        elif ctrl and key == keys.Key_R and action and self.allow_review:
            self.review.emit(action.id)
        elif ctrl and self.sections and key in (keys.Key_Up, keys.Key_Down):
            self._jump_section(action.section if action else "", 1 if key == keys.Key_Down else -1)
        elif (ctrl and action and action.section in self.sections and key in (keys.Key_Left, keys.Key_Right)):
            if (key == keys.Key_Left) != (action.section in self._folded):
                self._fold(action.section)
        elif key in (keys.Key_Plus, keys.Key_Equal, keys.Key_Minus):
            self.zoom_by.emit(-1 if key == keys.Key_Minus else 1)
        elif event.text().isdigit():
            self.jump.emit(event.text())
        elif self._nav and key in (keys.Key_Home, keys.Key_End, keys.Key_Up, keys.Key_Down,
                                    keys.Key_Left, keys.Key_Right):
            tile = self._destination(key)
            if can_pick and shift:
                self._pick(tile, extend=True)
            self._choose(tile)
        else:
            super().keyPressEvent(event)
