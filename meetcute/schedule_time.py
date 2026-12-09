"""Game-clock choices, including Stardew's hours after midnight."""

import re

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QComboBox, QSpinBox
from PySide6.QtGui import QValidator

from meetcute_core.game_clock import clock_label, game_minutes, game_time  # noqa: F401


class _WheelGuard(QObject):
    """Ignore mouse-wheel events on unfocused combo/spin controls so scrolling doesn't mutate values."""

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Wheel:
            focused = watched.hasFocus()
            if not focused and hasattr(watched, "lineEdit") and watched.lineEdit() is not None:
                focused = watched.lineEdit().hasFocus()
            if not focused:
                event.ignore()
                return True
        return False


def install_wheel_guard(widget):
    """Prevent accidental mouse-wheel edits on unfocused QComboBox/QSpinBox controls."""
    if widget.property("_wheelGuardInstalled"):
        return widget
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    guard = _WheelGuard(widget)
    widget.installEventFilter(guard)
    widget.setProperty("_wheelGuardInstalled", True)
    return widget


class ScheduleTime(QComboBox):
    """Only valid ten-minute choices; retain invalid legacy text for review."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEditable(False)
        self.setMaxVisibleItems(14)
        for minutes in range(360, 1561, 10):
            self.addItem(clock_label(minutes), game_time(minutes))
        self.setToolTip("Stardew game time, in ten-minute steps. The day ends at 2:00 AM.")
        self.currentIndexChanged.connect(self._prune_legacy)
        install_wheel_guard(self)

    def _prune_legacy(self, index):
        if 0 <= index < 121 and self.count() > 121:
            blocked = self.blockSignals(True)
            try:
                while self.count() > 121:
                    self.removeItem(self.count() - 1)
            finally:
                self.blockSignals(blocked)

    def setText(self, text):

        while self.count() > 121:
            self.removeItem(self.count() - 1)
        minutes = game_minutes(text)
        if minutes is None:
            self.addItem(f"{text} · review", str(text))
            self.setItemData(self.count() - 1, "Choose a valid game time to replace this saved value.", Qt.ItemDataRole.ToolTipRole)
            self.setCurrentIndex(self.count() - 1)
        else:
            self.setCurrentIndex(self.findData(game_time(minutes)))

    def text(self):
        return self.currentData()


class EventTime(QSpinBox):
    """Display a clock while retaining the event format's integer game time."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRange(600, 2600)
        self.setSingleStep(10)
        self.setToolTip("Game time in ten-minute steps. 24:00–26:00 is after midnight.")
        install_wheel_guard(self)

    def textFromValue(self, value):
        return f"{value // 100:02d}:{value % 100:02d}"

    def valueFromText(self, text):
        minutes = game_minutes(text)
        return int(game_time(minutes)) if minutes is not None else self.value()

    def validate(self, text, position):
        if game_minutes(text) is not None:
            state = QValidator.State.Acceptable
        elif re.fullmatch(r"\d{0,2}:?\d{0,2}", text):
            state = QValidator.State.Intermediate
        else:
            state = QValidator.State.Invalid
        return state, text, position

    def stepBy(self, steps):
        if not steps:
            return
        raw = self.value()
        minutes = (raw // 100) * 60 + (raw % 100)
        if steps > 0:
            target = ((minutes // 10) + steps) * 10
        else:
            target = (((minutes - 1) // 10) + steps + 1) * 10
        minutes = max(360, min(1560, target))
        self.setValue(int(game_time(minutes)))
