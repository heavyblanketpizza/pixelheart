"""A compact, keyboard-accessible picker for the six heart milestones."""

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter
from PySide6.QtWidgets import (
    QButtonGroup, QHBoxLayout, QPushButton, QSizePolicy, QStyle,
    QStyleOptionButton, QStylePainter, QWidget,
)

from .skin import COLORS, display_font, ui_font
from .theme import heart_icon


_MILESTONES = ((2, "Friends", "Friendship"), (4, "Friends", "Friendship"),
               (6, "Friends", "Friendship"), (8, "Close", "Close friendship"),
               (10, "Dating", "Dating"), (14, "Married", "Married"))
_ROMANCE_LOCKED_TIP = "Enable 'Open to romance' in About them to add dating and marriage scenes"


class _MilestoneButton(QPushButton):
    def __init__(self, hearts, phase, accessible_phase, icon, parent):
        super().__init__(parent)
        self.hearts, self.phase, self.accessible_phase = hearts, phase, accessible_phase
        self.heart = icon
        self._romance_locked = False
        self._count = 0
        self._ready_count = None
        self.setObjectName("romanceMilestone")
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(80)
        self.setFixedHeight(76)
        self.set_count(0)

    def sizeHint(self):
        return QSize(116, 76)

    def _update_labels(self):
        if self._count == 0:
            self.status = "Not started"
        elif self._ready_count is None:
            self.status = f"{self._count} {'scene' if self._count == 1 else 'scenes'}"
        else:
            ready = min(self._count, self._ready_count)
            drafts = self._count - ready
            if drafts == 0:
                self.status = f"{ready} ready"
            elif ready == 0:
                self.status = f"{drafts} {'draft' if drafts == 1 else 'drafts'}"
            else:
                self.status = f"{ready} ready · {drafts} draft"
        self.setEnabled(not (self._romance_locked and self._count == 0))
        summary = f"{self.hearts} hearts · {self.accessible_phase} · {self.status}"
        if self._romance_locked and self._count == 0:
            self.setAccessibleName(f"{summary} · {_ROMANCE_LOCKED_TIP}")
            self.setToolTip(_ROMANCE_LOCKED_TIP)
        elif self._romance_locked:
            self.setAccessibleName(f"{summary} · {_ROMANCE_LOCKED_TIP}")
            self.setToolTip(f"{summary} · {_ROMANCE_LOCKED_TIP}")
        else:
            self.setAccessibleName(summary)
            self.setToolTip(summary)
        self.update()

    def set_count(self, count, ready=None):
        self._count = count
        self._ready_count = ready if isinstance(ready, int) and ready >= 0 else None
        self._update_labels()

    def set_romance_locked(self, locked):
        self._romance_locked = bool(locked)
        self._update_labels()

    def paintEvent(self, event):
        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        enabled, selected = self.isEnabled(), self.isChecked()
        ink = COLORS["disabled"] if not enabled else COLORS["text"]
        muted = COLORS["disabled"] if not enabled else COLORS["muted"]
        if enabled and selected:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.fillRect(
                QRect(6, self.height() - 5, max(0, self.width() - 12), 3),
                QColor(COLORS["accent"]),
            )
            painter.restore()
        pad_x = 8
        inner_w = max(1, self.width() - pad_x * 2)
        number_font = display_font(20, bold=False)
        painter.setFont(number_font)
        painter.setPen(QColor(ink))
        number = str(self.hearts)
        width = QFontMetrics(number_font).horizontalAdvance(number)
        x = max(pad_x, (self.width() - width - 23) // 2)
        painter.drawText(QRect(x, 7, width, 24), Qt.AlignmentFlag.AlignCenter, number)
        self.heart.paint(painter, QRect(x + width + 5, 10, 18, 18),
                         Qt.AlignmentFlag.AlignCenter, QIcon.Mode.Normal if enabled else QIcon.Mode.Disabled)
        painter.setFont(ui_font(12, semibold=True))
        phase_text = painter.fontMetrics().elidedText(self.phase, Qt.TextElideMode.ElideRight, inner_w)
        painter.drawText(QRect(pad_x, 32, inner_w, 18), Qt.AlignmentFlag.AlignCenter, phase_text)
        painter.setFont(ui_font(11))
        painter.setPen(QColor(muted))
        raw_status = "Romance off" if self._romance_locked and self._count == 0 else self.status
        status_text = painter.fontMetrics().elidedText(raw_status, Qt.TextElideMode.ElideRight, inner_w)
        painter.drawText(QRect(pad_x, 50, inner_w, 18), Qt.AlignmentFlag.AlignCenter, status_text)


class HeartMilestones(QWidget):
    """Choose a heart milestone; programmatic updates never emit selected."""

    selected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._romanceable = True
        self.setObjectName("romanceMilestones")
        self.setAccessibleName("Romance heart milestones")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        icon = heart_icon(36)
        for hearts, phase, accessible_phase in _MILESTONES:
            button = _MilestoneButton(hearts, phase, accessible_phase, icon, self)
            self.buttons[hearts] = button
            self.group.addButton(button, hearts)
            layout.addWidget(button, 1)
        self.group.idClicked.connect(self.selected.emit)

    def set_romanceable(self, romanceable):
        self._romanceable = bool(romanceable)
        for hearts in (10, 14):
            self.buttons[hearts].set_romance_locked(not self._romanceable)

    def set_current(self, hearts):
        self.group.setExclusive(False)
        for value, button in self.buttons.items():
            button.setChecked(value == hearts)
        self.group.setExclusive(True)

    def set_counts(self, counts, ready_counts=None):
        for hearts, button in self.buttons.items():
            count = counts.get(hearts, 0)
            ready = ready_counts.get(hearts, 0) if ready_counts is not None else None
            button.set_count(count if isinstance(count, int) and count >= 0 else 0, ready=ready)
