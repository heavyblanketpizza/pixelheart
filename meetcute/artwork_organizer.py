"""Non-destructive editing of an outfit's gallery groups and artist previews."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import re
from uuid import uuid4

from PySide6.QtCore import QItemSelectionModel, QModelIndex, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QKeySequence, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout,
    QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton,
    QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout,
)

from meetcute_core.artwork_context import _text
from meetcute_core.sprite_actions import ACTIVITIES, EMPTY, OTHER, RELATIONSHIPS, manual_action
from .artwork_grid import centered, draw_cell, ink
from .artwork_stage import PreviewSequenceEditor
from .skin import ui_font
from .widgets import button, label


_SECTIONS = (ACTIVITIES, RELATIONSHIPS, OTHER)
_MAX_GROUPS = 128
_MAX_STEPS = 4096


def _cells(poses):
    return {i for pose in poses for i in pose}


def _ids(poses):
    return ", ".join("+".join(map(str, p)) for p in poses)


def _copyable(action):
    """A saved preview has a single width and flip. Never infer unsupported motion."""
    if not action or not action.playable or action.steps > _MAX_STEPS:
        return False
    return (all(c.span == action.preview.span and c.flip == action.preview.flip for c in action.phases)
            and all(ms <= 60000 for ms in action.preview.durations))


def _parse_ids(text, sheet):
    """Keep order explicit. A range selects stills, a plus sign joins two parts."""
    poses, seen = [], set()
    tokens = re.sub(r"\s*([-–+])\s*", r"\1", text.strip())
    for token in re.split(r"[,\s]+", tokens) if tokens else ():
        match = re.fullmatch(r"#?(\d{1,4})(?:([-–+])#?(\d{1,4}))?", token)
        if not match:
            raise ValueError("Use numbers, ranges or pairs, e.g. 16, 21–23, 24+25.")
        start, mode, end = match.groups()
        first, last = int(start), int(end or start)
        if not 0 <= first <= last < sheet.frame_count:
            raise ValueError(f"Choose cells from #0 to #{sheet.frame_count - 1} in ascending ranges.")
        if mode == "+" and (last != first + 1 or first // sheet.columns != last // sheet.columns):
            raise ValueError("Join two adjacent cells in the same row, left to right.")
        cells = range(first, last + 1)
        if seen.intersection(cells):
            raise ValueError("Select each cell once. Repeat steps in the animation editor.")
        seen.update(cells)
        if mode == "+":
            poses.append(list(cells))
        else:
            poses.extend([i] for i in cells)
    return poses


def _row(*items):
    row = QHBoxLayout()
    row.setSpacing(6)
    for item in items:
        if item is None:
            row.addStretch()
        else:
            row.addWidget(item)
    return row


def _panel():
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(12, 12, 12, 12)
    layout.setSpacing(8)
    return frame, layout


class _Tile(QStyledItemDelegate):
    """Render exact source cells in a picker or the ordered, joined selection."""

    def __init__(self, dialog, view):
        super().__init__(view)
        self.dialog = dialog

    def paint(self, painter, option, index):
        pose = index.data(Qt.ItemDataRole.UserRole)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        box = option.rect.adjusted(2, 2, -3, -3)
        painter.save()
        painter.setBrush(ink("success_soft" if selected else "highlight" if hover else "page"))
        painter.setPen(QPen(ink("primary" if selected else "rule"), 2 if selected else 1))
        painter.drawRoundedRect(box, 3, 3)
        sheet = self.dialog.sheet
        w, h = sheet.display_size
        area = box.adjusted(0, 0, 0, -18)
        target = centered(area, w * 2 * len(pose), h * 2)
        if all(i in sheet.blank_frames for i in pose):
            painter.setPen(ink("muted"))
            painter.setFont(ui_font(11))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "Empty")
        else:
            draw_cell(painter, sheet, self.dialog.pixmap, pose[0], target, len(pose))
        painter.setFont(ui_font(11, semibold=selected))
        painter.setPen(ink("primary" if selected else "muted"))
        painter.drawText(box.adjusted(0, box.height() - 19, 0, 0), Qt.AlignmentFlag.AlignCenter,
                         ("✓ " if selected else "") + "#" + _ids([pose]))
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ink("cedar_dark"), 1, Qt.PenStyle.DotLine))
            painter.drawRect(box.adjusted(3, 3, -3, -3))
        painter.restore()


class _Tray(QListWidget):
    """Reorder the draft selection without changing any underlying action."""

    def keyPressEvent(self, event):
        direction = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        if direction and event.modifiers() == Qt.KeyboardModifier.AltModifier:
            row = self.currentRow()
            if row >= 0 and 0 <= row + direction < self.count():
                destination = row + (2 if direction > 0 else -1)
                self.model().moveRow(QModelIndex(), row, QModelIndex(), destination)
            return
        super().keyPressEvent(event)


def _tiles(dialog, *, picker):
    view = QListWidget() if picker else _Tray()
    view.setAccessibleName("Select source cells" if picker else "Selected poses in order")
    view.setFlow(QListWidget.Flow.LeftToRight)
    view.setResizeMode(QListWidget.ResizeMode.Adjust)
    view.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection if picker
                          else QAbstractItemView.SelectionMode.SingleSelection)
    view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    view.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    view.setSpacing(0)
    view.setMouseTracking(True)
    view.setItemDelegate(_Tile(dialog, view))
    view.setWrapping(picker)
    if not picker:
        view.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        view.setDefaultDropAction(Qt.DropAction.MoveAction)
        view.setAccessibleDescription("Drag to reorder, or use Alt and the left or right arrow.")
        view.model().rowsMoved.connect(dialog._reordered)
        view.setFixedHeight(115)
        view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return view


def _tile(view, context, pose):
    description = " + ".join(f"#{i} {context.labels.get(i, 'Pose')}" for i in pose)
    item = QListWidgetItem(description)
    item.setData(Qt.ItemDataRole.UserRole, pose)
    item.setToolTip(description)
    item.setSizeHint(QSize(60 if len(pose) == 1 else 84, 96))
    view.addItem(item)


def _details(dialog, layout, group, ok):
    dialog.name = QLineEdit(group["name"])
    dialog.name.setMaxLength(80)
    dialog.name.setPlaceholderText("Group name")
    dialog.name.setAccessibleName("Group name")
    dialog.section = QComboBox()
    dialog.section.setAccessibleName("Gallery section")
    dialog.section.addItems(_SECTIONS)
    dialog.section.setCurrentText(group.get("section", OTHER))
    layout.insertLayout(1, _row(dialog.name, dialog.section))
    dialog.name.textChanged.connect(lambda text: ok.setEnabled(bool(_text(text))))
    ok.setEnabled(bool(_text(dialog.name.text())))
    dialog.name.selectAll()
    dialog.name.setFocus()


class _GroupDetails(QDialog):
    def __init__(self, parent, group, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(485, 150)
        layout = QVBoxLayout(self)
        layout.addWidget(label(title, "sectionTitle"))
        ok = button("Apply", self.accept, "primary")
        layout.addLayout(_row(None, button("Cancel", self.reject), ok))
        _details(self, layout, group, ok)
        ok.setDefault(True)


class _Timeline(PreviewSequenceEditor):
    """Edit a private preview with the same timing controls as the main studio."""

    def __init__(self, parent, group):
        self.span = group.get("span", 1)
        self.flipped = group.get("flip", False)
        parent.sequence = list(zip(group["frames"], group["durations"]))
        super().__init__(parent)
        self.setWindowTitle("Animation preview")
        ok = self.findChild(QPushButton, "primary")
        ok.setText("Apply preview")
        _details(self, self.layout(), group, ok)
        self.confirm = ok
        self.name.textChanged.connect(self._can_apply)
        self._can_apply()
        self.repeat = QCheckBox("Loop")
        self.repeat.setChecked(group.get("mode") != "once")
        self.mirror = QCheckBox("Flip horizontally")
        self.mirror.setChecked(self.flipped)
        self.mirror.toggled.connect(self._flip)
        self.layout().insertLayout(3, _row(self.repeat, self.mirror, None))
        if self.span == 2:
            for i in range(parent.frame_count):
                if (i + 1) % parent.sheet.columns:
                    self.frames.setItemText(i, f"#{i} + #{i+1}  ·  {parent.context.labels.get(i, 'Pose')}")
                else:
                    self.frames.model().item(i).setEnabled(False)
            self.refresh(0)

    def _can_apply(self):
        self.confirm.setEnabled(len(self.sequence) > 1 and bool(_text(self.name.text())))
        if len(self.sequence) == 1:
            self.total.setText("Duplicate a step to animate.")

    def refresh(self, row):
        super().refresh(row)
        if hasattr(self, "confirm"):
            self._can_apply()

    def _flip(self, value):
        self.flipped = value
        self.show_step(self.steps.currentRow())

    def show_step(self, row):
        super().show_step(row)
        if self.flipped or self.span > 1:
            x, y, w, h = self.studio.sheet.frame_rect(self.sequence[row][0])
            pixmap = self.studio.pixmap.copy(x, y, w * self.span, h)
            if self.flipped:
                pixmap = pixmap.transformed(QTransform().scale(-1, 1))
            self.preview.setPixmap(pixmap.scaledToHeight(160, Qt.TransformationMode.FastTransformation))

    def duplicate_step(self):
        if len(self.sequence) < _MAX_STEPS:
            super().duplicate_step()
        else:
            self.total.setText(f"Maximum {_MAX_STEPS} steps")

    def toggle(self):
        if not self.timer.isActive() and self.steps.currentRow() == len(self.sequence) - 1:
            self.steps.setCurrentRow(0)
        super().toggle()

    def advance(self):
        if not self.repeat.isChecked() and self.steps.currentRow() == len(self.sequence) - 1:
            self.pause()
        else:
            super().advance()


class OrganizerDialog(QDialog):
    """Work on local copies until Save. Only the caller may write to a project."""

    def __init__(self, sheet, context, current_frame, parent=None, *, action_id="", picked=None):
        super().__init__(parent)
        self.sheet, self.context = sheet, context
        self.frame_count, self.current_frame = sheet.frame_count, current_frame
        self.pixmap = QPixmap()
        self.pixmap.loadFromData(sheet.png)
        self._original = deepcopy(list(context.manual_groups))
        self.groups = list(self._original)
        self._damaged = set()
        seen = set()
        for group in self.groups:
            action = manual_action(group, self.frame_count)
            if (not action or not action.poses or action.issues or action.id in seen
                    or len(group["poses"]) > 512 or type(group.get("flip", False)) is not bool
                    or group.get("section", OTHER) not in _SECTIONS):
                self._damaged.add(id(group))
            else:
                seen.add(action.id)
        self._undos, self._redos = [], []
        self.poses = []
        self._valid = True
        self.setWindowTitle("Organize sprites")
        root = QVBoxLayout(self)
        root.setSpacing(10)
        self.undo = button("Undo", lambda: self._restore(self._undos, self._redos))
        self.redo = button("Redo", lambda: self._restore(self._redos, self._undos))
        self.undo.setShortcut(QKeySequence.StandardKey.Undo)
        self.redo.setShortcut(QKeySequence.StandardKey.Redo)
        root.addLayout(_row(label("Organize sprites", "title"), None, self.undo, self.redo))
        body = QHBoxLayout()
        root.addLayout(body, 1)
        source, left = _panel()
        selection, right = _panel()
        body.addWidget(source, 6)
        body.addWidget(selection, 5)
        self._build_source(left)
        self._build_groups(right)
        self.save = button("Save groups", self.accept, "primary")
        root.addLayout(_row(label("Gallery only. Artwork and game behavior stay unchanged.",
                                  "hint", True), None, button("Cancel", self.reject), self.save))
        for control in self.findChildren(QPushButton):
            control.setAutoDefault(False)
        available = self.screen().availableGeometry()
        self.resize(min(1000, int(available.width() * .95)), min(690, int(available.height() * .92)))
        row = next((i for i, g in enumerate(self.groups) if action_id == "manual:" + str(g.get("id"))), 0)
        if not self.groups:
            row = next((i for i, a in enumerate(self._actions)
                        if (action_id == a.id if action_id else current_frame in a.cells)), 0)
        self._refresh(row)
        selected = {i for i in picked or [] if 0 <= i < self.frame_count}
        action = next((a for a in context.actions if a.id == action_id), None)
        if (action and action.poses and action.section != EMPTY and action.name != "Unassigned"
                and (not selected or selected == set(action.cells))):
            self._pick([list(p) for p in action.poses], source=action)
        else:
            picked_ids = sorted(selected) or ([current_frame] if 0 <= current_frame < self.frame_count else [])
            poses = []
            for i in picked_ids:
                start = context.pairs.get(i)
                if start is not None and (not selected or {start, start + 1} <= selected):
                    if i == start or not selected:
                        poses.append([start, start + 1])
                else:
                    poses.append([i])
            self._pick(poses)

    def showEvent(self, event):
        super().showEvent(event)
        if self.cells.currentItem() is not None:
            self.cells.scrollToItem(self.cells.currentItem(), QAbstractItemView.ScrollHint.PositionAtCenter)

    def _build_source(self, layout):
        layout.addLayout(_row(label("Source cells", "sectionTitle"), None,
                              label(f"{self.sheet.label} · {self.frame_count}", "hint", True)))
        layout.addWidget(label("Click cells in order. Click again to deselect.", "hint", True))
        self.cells = _tiles(self, picker=True)
        for i in range(self.frame_count):
            _tile(self.cells, self.context, [i])
        self.cells.itemSelectionChanged.connect(self._from_grid)
        layout.addWidget(self.cells, 1)
        self.ids = QLineEdit()
        self.ids.setAccessibleName("Selected cell numbers, ranges and pairs")
        self.ids.setPlaceholderText("16, 21–23, 24+25")
        self.ids.textEdited.connect(self._from_ids)
        self.ids.returnPressed.connect(lambda: self._pick(self.poses) if self._valid else None)
        layout.addLayout(_row(label("Cell IDs"), self.ids, button("Clear", lambda: self._pick([]))))
        self.hint = label("", "hint", True)
        layout.addWidget(self.hint)

    def _build_groups(self, layout):
        self.count = label("", "sectionTitle")
        self.join = button("Join pairs", self._join)
        self.separate = button("Separate", lambda: self._pick([[i] for p in self.poses for i in p]))
        layout.addLayout(_row(self.count, None, self.join, self.separate))
        self.tray = _tiles(self, picker=False)
        layout.addWidget(self.tray)
        self.create = button("Create group…", self._create)
        self.animate = button("Make animation…", lambda: self._create(animation=True))
        layout.addLayout(_row(self.create, self.animate))
        self.heading = label("Gallery groups", "sectionTitle")
        self.up = button("↑", lambda: self._move(-1))
        self.down = button("↓", lambda: self._move(1))
        for arrow, name in ((self.up, "Move up in section"), (self.down, "Move down in section")):
            arrow.setAccessibleName(name)
            arrow.setToolTip(name)
        layout.addLayout(_row(self.heading, None, self.up, self.down))
        self._actions = [a for a in self.context.actions if not a.id.startswith("manual:") and a.poses]
        self.listing = QListWidget()
        self.listing.setAccessibleName("Editable groups, then read-only sources")
        self.listing.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.listing.currentRowChanged.connect(self._sync)
        self.listing.itemActivated.connect(self._edit)
        layout.addWidget(self.listing, 1)
        self.member_info = label("", "hint", True)
        self.member_info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.member_info)
        self.load = button("Select poses", self._load)
        self.add = button("Add poses", self._add)
        self.edit = button("Edit…", self._edit)
        self.more = button("More", self._more)
        layout.addLayout(_row(self.load, self.add, self.edit, self.more))

    def _selected_source(self):
        row = self.listing.currentRow() - len(self.groups)
        return self._actions[row] if 0 <= row < len(self._actions) else None

    def _from_grid(self):
        ids = {i.row() for i in self.cells.selectedIndexes()}
        poses = [p for p in self.poses if ids.issuperset(p)]
        poses.extend([i] for i in sorted(ids - _cells(poses)))
        self._pick(poses, from_grid=True)

    def _reordered(self):
        self.poses = [self.tray.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.tray.count())]
        self._source = None
        self._valid = True
        self.ids.setText(_ids(self.poses))
        self.hint.setStyleSheet("")
        self._sync()

    def _from_ids(self, text):
        try:
            poses = _parse_ids(text, self.sheet)
        except ValueError as exc:
            self._valid = False
            self._sync()
            self.hint.setText(str(exc))
            self.hint.setStyleSheet(f"color: {ink('error').name()}")
            return
        self._pick(poses, from_text=True)

    def _pick(self, poses, *, from_grid=False, from_text=False, source=None):
        self.poses, self._valid = poses, True
        self._source = source
        self.hint.setStyleSheet("")
        if not from_text:
            self.ids.setText(_ids(poses))
        if not from_grid:
            with QSignalBlocker(self.cells):
                self.cells.clearSelection()
                for i in _cells(poses):
                    self.cells.item(i).setSelected(True)
                if poses:
                    row = poses[-1 if from_text else 0][0]
                    self.cells.setCurrentRow(row, QItemSelectionModel.SelectionFlag.NoUpdate)
                    self.cells.scrollToItem(self.cells.item(row))
        self.tray.clear()
        for pose in poses:
            _tile(self.tray, self.context, pose)
        if poses and (from_grid or from_text):
            self.tray.scrollToItem(self.tray.item(len(poses) - 1))
        self._sync()

    def _paired(self):
        ids = [p[0] for p in self.poses if len(p) == 1]
        if not ids or len(ids) % 2 or len(ids) != len(self.poses):
            return []
        pairs = [ids[i:i + 2] for i in range(0, len(ids), 2)]
        if all(a + 1 == b and b % self.sheet.columns for a, b in pairs):
            return pairs
        return []

    def _join(self):
        if pairs := self._paired():
            self._pick(pairs)

    def _current(self):
        row = self.listing.currentRow()
        if 0 <= row < len(self.groups) and id(self.groups[row]) not in self._damaged:
            return self.groups[row]
        return None

    def _neighbor(self, delta):
        row = self.listing.currentRow()
        if group := self._current():
            i = row + delta
            while 0 <= i < len(self.groups):
                if (id(self.groups[i]) not in self._damaged and
                        self.groups[i].get("section", OTHER) == group.get("section", OTHER)):
                    return i
                i += delta
        return None

    def _sync(self):
        group = self._current()
        source = self._selected_source()
        n = len(self.poses)
        self.count.setText(f"{n} pose" + ("s" if n != 1 else ""))
        self.join.setEnabled(self._valid and bool(self._paired()))
        self.join.setToolTip("Pick neighboring cells from the same row, left to right.")
        self.separate.setEnabled(self._valid and any(len(p) > 1 for p in self.poses))
        self.create.setEnabled(self._valid and n > 0 and len(self.groups) < _MAX_GROUPS)
        self.animate.setEnabled(self.create.isEnabled() and len(set(map(len, self.poses))) == 1)
        self.animate.setToolTip("Choose single poses or joined pairs of the same width.")
        self.up.setEnabled(self._neighbor(-1) is not None)
        self.down.setEnabled(self._neighbor(1) is not None)
        self.load.setEnabled(bool(group or source))
        self.edit.setEnabled(bool(group or (source and len(self.groups) < _MAX_GROUPS)))
        self.edit.setText("Copy…" if source else "Edit…")
        self.more.setEnabled(bool(group))
        self.more.setToolTip("Remove poses, replace, split, merge or delete this group.")
        self.add.setEnabled(bool(group and not group.get("frames") and self._valid
                                 and _cells(self.poses) - _cells(group["poses"])))
        self.undo.setEnabled(bool(self._undos))
        self.redo.setEnabled(bool(self._redos))
        self.save.setEnabled(self.groups != self._original)
        if self._valid:
            if len(self.groups) >= _MAX_GROUPS:
                text = f"This sheet has the maximum {_MAX_GROUPS} groups."
            elif not n:
                text = "Pick poses above or enter IDs, e.g. 16, 21–23, 24+25."
            elif not self.animate.isEnabled():
                text = "Use poses of the same width to make an animation."
            else:
                text = "Use a dash for ranges and + for pairs. Drag poses to reorder."
            self.hint.setText(text)
        if group:
            poses = group["poses"]
            ids = _ids(poses)
            info = f"{group.get('section', OTHER)}  ·  " + (ids if len(ids) <= 36 else ids[:35] + "…")
            self.member_info.setToolTip(ids)
        elif source:
            if source.playable and not _copyable(source):
                info = "Copy poses only. This motion needs the original playback settings."
            elif len(source.phases) > 1:
                info = "Read-only. Copy saves one cycle as a separate preview."
            else:
                info = f"{source.source}  ·  Read-only. Select poses or make a copy."
            self.member_info.setToolTip(_ids(source.poses))
        elif self._damaged:
            info = "Incomplete groups are kept unchanged."
        else:
            info = "Create a group or animation above to see it here."
        self.member_info.setText(info)

    def _refresh(self, row):
        names = [g["name"] for g in self.groups if id(g) not in self._damaged]
        counts = Counter(names + [a.name for a in self._actions])
        occurrences = Counter()

        def heading(name):
            occurrences[name] += 1
            return f"{name} ({occurrences[name]})" if counts[name] > 1 else name

        with QSignalBlocker(self.listing):
            self.listing.clear()
            for group in self.groups:
                if id(group) in self._damaged:
                    item = QListWidgetItem("Incomplete group · Check source")
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
                    self.listing.addItem(item)
                    continue
                n = len(group["poses"])
                extra = (f"{len(group['frames'])} steps" if group.get("frames")
                         else f"{n} pose" + ("s" if n != 1 else ""))
                item = QListWidgetItem(f"{heading(group['name'])}   ·   {extra}   ·   #{group['poses'][0][0]}")
                item.setToolTip(f"{group['name']} · {group.get('section', OTHER)} · {_ids(group['poses'])}")
                self.listing.addItem(item)
            for action in self._actions:
                count = len(action.poses)
                desc = f"{count} pose" + ("s" if count != 1 else "")
                item = QListWidgetItem(f"{heading(action.name)}   ·   {desc}   ·   #{action.poses[0][0]}")
                item.setToolTip(f"{action.name} · Read-only · {_ids(action.poses)}")
                item.setForeground(ink("muted"))
                self.listing.addItem(item)
            self.listing.setCurrentRow(min(row, self.listing.count() - 1))
        self._sync()

    def _commit(self, groups, row):
        # Snapshots share immutable entries. An operation always replaces a whole group.
        if groups == self.groups:
            return
        self._undos.append((self.groups, self.listing.currentRow()))
        self._redos.clear()
        self.groups = groups
        self._refresh(row)

    def _restore(self, source, destination):
        if source:
            destination.append((self.groups, self.listing.currentRow()))
            self.groups, row = source.pop()
            self._refresh(row)

    def _move(self, delta):
        index, neighbor = self.listing.currentRow(), self._neighbor(delta)
        if neighbor is not None:
            groups = list(self.groups)
            groups[index], groups[neighbor] = groups[neighbor], groups[index]
            self._commit(groups, neighbor)

    def _configure(self, group, title):
        animation = bool(group.get("frames"))
        editor = _Timeline(self, group) if animation else _GroupDetails(self, group, title)
        try:
            if editor.exec() != QDialog.DialogCode.Accepted or not _text(editor.name.text()):
                return None
            result = dict(group, name=_text(editor.name.text()), section=editor.section.currentText())
            if animation:
                ids = [i for i, ms in editor.sequence]
                span = editor.span
                poses = [list(range(i, i + span)) for i in dict.fromkeys(ids)]
                result.update(poses=poses, frames=ids, durations=[ms for i, ms in editor.sequence],
                              mode="loop" if editor.repeat.isChecked() else "once", flip=editor.flipped)
            return result
        finally:
            editor.deleteLater()

    def _create(self, *, animation=False):
        group = dict(id=uuid4().hex, name="", section=_SECTIONS[0], poses=deepcopy(self.poses))
        if self._source and self._source.section in _SECTIONS:
            group.update(section=self._source.section, name=self._source.name)
        if animation:
            group.update(frames=[p[0] for p in self.poses], durations=[150] * len(self.poses),
                         mode="loop", span=len(self.poses[0]))
            # Preserve authored timing and repeated occurrences when copying a clip.
            source = self._source
            if _copyable(source):
                clip = source.preview
                if clip.span == group["span"]:
                    group.update(frames=list(clip.frames), durations=list(clip.durations),
                                 mode="once" if clip.mode == "once" else "loop", flip=clip.flip)
        if created := self._configure(group, "Create group"):
            self._commit([*self.groups, created], len(self.groups))

    def _edit(self):
        if source := self._selected_source():
            self._load()
            if self.create.isEnabled():
                self._create(animation=_copyable(source) and self.animate.isEnabled())
            return
        group = self._current()
        if group and (updated := self._configure(group, "Edit group")):
            row = self.listing.currentRow()
            groups = list(self.groups)
            groups[row] = updated
            self._commit(groups, row)

    def _load(self):
        source = self._selected_source() or manual_action(self._current(), self.frame_count)
        self._pick([list(pose) for pose in source.poses], source=source)

    def _add(self, *, merge=None):
        row = self.listing.currentRow()
        group = self._current()
        extra = self.poses if merge is None else self.groups[merge]["poses"]
        poses = list(group["poses"])
        taken = _cells(poses)
        for p in extra:
            if taken.intersection(p) and p not in poses:
                self.hint.setText("Resolve differences between joined and separate cells first.")
                return
            if p not in poses:
                poses.append(p)
        groups = list(self.groups)
        groups[row] = dict(group, poses=poses)
        if merge is not None:
            groups.pop(merge)
            row -= int(merge < row)
        self._commit(groups, row)

    def _remove(self, *, split=False):
        group = self._current()
        ids = _cells(self.poses)
        keep = [p for p in group["poses"] if not ids.issuperset(p)]
        groups = list(self.groups)
        row = self.listing.currentRow()
        if split:
            new = dict(id=uuid4().hex, name="", section=group.get("section", OTHER),
                       poses=[p for p in group["poses"] if ids.issuperset(p)])
            if not (created := self._configure(new, "Split into a new group")):
                return
            groups.insert(row + 1, created)
        groups[row] = dict(group, poses=keep)
        self._commit(groups, row + int(split))

    def _replace(self):
        groups = list(self.groups)
        row = self.listing.currentRow()
        groups[row] = dict(groups[row], poses=deepcopy(self.poses))
        self._commit(groups, row)

    def _delete(self):
        group = self._current()
        row = self.listing.currentRow()
        if group.get("frames") and QMessageBox.question(
            self, "Remove preview?", f"Remove the saved preview “{group['name']}” and its timing?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        self._commit(self.groups[:row] + self.groups[row + 1:], row)

    def _more(self):
        menu = QMenu(self)
        group = self._current()
        row = self.listing.currentRow()
        if not group.get("frames"):
            ids = _cells(self.poses)
            poses = group["poses"]
            affected = [p for p in poses if ids.intersection(p)]
            subset = self._valid and 0 < len(affected) < len(poses) and ids.issuperset(_cells(affected))
            menu.addAction("Remove selected poses", self._remove).setEnabled(subset)
            menu.addAction("Split selected poses…", lambda: self._remove(split=True)).setEnabled(
                subset and len(self.groups) < _MAX_GROUPS)
            menu.addAction("Replace with selection", self._replace).setEnabled(
                self._valid and bool(self.poses) and self.poses != poses)
            merge = menu.addMenu("Merge into this group")
            for i, other in enumerate(self.groups):
                if i != row and id(other) not in self._damaged and not other.get("frames"):
                    name = other["name"].replace("&", "&&")
                    merge.addAction(f"{name} · #{other['poses'][0][0]}", lambda i=i: self._add(merge=i))
            merge.setEnabled(bool(merge.actions()))
            menu.addSeparator()
        menu.addAction("Remove saved preview…" if group.get("frames") else "Remove group", self._delete)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.more.mapToGlobal(self.more.rect().bottomLeft()))
