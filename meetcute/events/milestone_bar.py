"""Single-row Heart Ribbon (38px), Studio Top Bar (38px), and 5-Step Progress Bar (36px).

Handcrafted Meetcute Stardew chrome with zero OS color emojis:
- EventRibbon (38px): 2, 4, 6, 8, 10, 14 heart pills using Meetcute's pixel
  heart icon, calm warm-parchment pills with a 2px crimson bottom active
  accent, crisp painted status dot (sage = Included, warm amber = Draft, crimson
  = Blocked, none = Empty), subtle (N) count for multi-part milestones, plus
  Special (special events) menu and secondary cedar + New button. Fits cleanly at 660px+.
- StepProgressBar (36px): 5 calm clickable guided steps (`1 When & where`,
  `2 Cast & stage`, `3 Dialogue`, `4 Action & animation`, `5 Watch & finish`)
  with warm parchment active paper fill + 2px crimson bottom bar, subtle `›`
  separators, and tiny sage/amber status dots. Fits cleanly inside 680px+.
- StudioTopBar (38px): display_font(16) inline editable event title,
  conditional Part switcher, Art & Clips library button with subtle amber
  placeholder count badge, unified Draft / Included in mod status pill with
  pixel status dot, and compact icon-only overflow menu.
"""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFontMetrics, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
)

from meetcute_core.locations import location_name
from meetcute_core.romance import ROMANCE_HEARTS
from meetcute_core.story import StoryEvent
from meetcute_core.story_compiler import EventReadiness
from .icons import event_icon, status_dot_icon, status_dot_pixmap
from .trigger_popover import format_event_clock_short
from ..schedule_time import install_wheel_guard
from ..skin import COLORS, display_font, display_font_family, easy_read_enabled, ui_font
from ..theme import heart_icon


_SPECIAL_CATEGORY_LABELS: tuple[tuple[str, str], ...] = (
    ("intro", "0-heart intro"),
    ("custom_hearts", "Custom hearts"),
    ("festival", "Festival / seasonal"),
    ("marriage", "Post-marriage / anniversary"),
    ("repeatable", "Repeatable"),
    ("special", "Special & follow-up"),
)

_WEATHER_SHORT = {
    "sunny": "Sunny",
    "rainy": "Rain",
    "storm": "Storm",
    "snow": "Snow",
    "wind": "Windy",
    "green_rain": "Green Rain",
}


def is_standard_milestone_event(event: StoryEvent) -> bool:
    """Return True when event belongs directly on one of the 6 standard heart pills."""
    if event.category in ("intro", "festival", "special"):
        return False
    if event.trigger.repeat == "daily":
        return False
    return event.hearts in ROMANCE_HEARTS


def special_group_for_event(event: StoryEvent) -> str:
    """Classify a non-standard event into its More (special events) dropdown bucket."""
    if event.trigger.repeat == "daily":
        return "repeatable"
    if event.category == "intro" or event.hearts == 0:
        return "intro"
    if event.category == "festival":
        return "festival"
    if event.category == "marriage" and event.hearts != 14:
        return "marriage"
    if event.hearts is not None and event.hearts not in ROMANCE_HEARTS:
        return "custom_hearts"
    return "special"


def _heart_count_text(hearts: int | None) -> str:
    if hearts is None:
        return "Any hearts"
    return "1 heart" if hearts == 1 else f"{hearts} hearts"


def summarize_trigger_pill(event: StoryEvent) -> str:
    """Build a calm, plain-English When summary for the top bar pill."""
    tr = event.trigger
    parts: list[str] = []
    if event.hearts is not None:
        parts.append(_heart_count_text(event.hearts))
    elif tr.min_hearts is not None:
        parts.append(_heart_count_text(tr.min_hearts))
    else:
        parts.append("Any hearts")

    parts.append(location_name(event.trigger_location) or event.trigger_location or "Town")

    weathers = [w for w in tr.weathers if w != "any"]
    if weathers:
        parts.append("/".join(_WEATHER_SHORT.get(w, w.title()) for w in weathers[:2]))
    if tr.seasons and len(tr.seasons) < 4:
        parts.append("/".join(s[:3].title() for s in tr.seasons[:2]))

    start_s = format_event_clock_short(tr.time_start)
    end_s = format_event_clock_short(tr.time_end)
    parts.append(f"{start_s}–{end_s}")

    if tr.repeat == "daily":
        parts.append("Daily")
    return " · ".join(parts)


class _MilestonePill(QToolButton):
    """Compact heart-milestone pill with Meetcute heart icon, status dot, and bottom crimson accent."""

    def __init__(self, hearts: int, parent=None):
        super().__init__(parent)
        self.hearts = int(hearts)
        self._dot_state: str = "empty"
        self._locked: bool = False
        self.setCheckable(True)
        self.setFixedHeight(28)
        self.setMinimumWidth(48)
        self.setObjectName("milestonePill")
        self.setAccessibleName(f"{hearts} heart milestone")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setIconSize(QSize(14, 14))
        self.setIcon(heart_icon(14))
        self.setFont(ui_font(12, semibold=True))
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._apply_style(active=False, locked=False, has_dot=False)

    def dot_state(self) -> str:
        return self._dot_state

    def is_locked(self) -> bool:
        return self._locked

    def configure(
        self,
        *,
        active: bool,
        dot_state: str,
        count: int,
        locked: bool,
        tooltip: str,
    ) -> None:
        self._dot_state = "empty" if locked else dot_state
        self._locked = bool(locked)
        has_dot = self._dot_state in ("ready", "draft", "blocked")
        label_text = f"{self.hearts} ({count})" if count > 1 else str(self.hearts)

        with QSignalBlocker(self):
            self.setText(label_text)
            self.setChecked(active)
            self.setEnabled(not locked)
            self.setToolTip(tooltip)
            self.setIcon(event_icon("lock", 13, tone="muted") if locked else heart_icon(14))
            self.setFont(ui_font(12, bold=active, semibold=not active))
            self._apply_style(active=active, locked=locked, has_dot=has_dot)
        self.update()

    def _apply_style(self, *, active: bool, locked: bool, has_dot: bool) -> None:
        pad_right = 17 if has_dot else 8
        pad_left = 7
        if locked:
            self.setStyleSheet(
                f"QToolButton {{ border-image: none; background: {COLORS['page']}; "
                f"border: 1px solid {COLORS['rule']}; border-radius: 6px; "
                f"padding: 2px {pad_right}px 2px {pad_left}px; min-height: 0px; min-width: 0px; "
                f"color: {COLORS['disabled']}; }}"
            )
            return
        if active:
            self.setStyleSheet(
                f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
                f"border: 1px solid {COLORS['cedar_button']}; border-radius: 6px; "
                f"padding: 2px {pad_right}px 3px {pad_left}px; min-height: 0px; min-width: 0px; "
                f"color: {COLORS['text']}; }}"
                f"QToolButton:hover {{ border-image: none; background: {COLORS['paper']}; "
                f"border-color: {COLORS['cedar_dark']}; }}"
            )
            return
        self.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 6px; "
            f"padding: 2px {pad_right}px 2px {pad_left}px; min-height: 0px; min-width: 0px; "
            f"color: {COLORS['text'] if has_dot else COLORS['muted']}; }}"
            f"QToolButton:hover {{ border-image: none; background: {COLORS['hover']}; "
            f"border-color: {COLORS['rule_strong']}; color: {COLORS['text']}; }}"
            f"QToolButton:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
        )

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        # Crisp 2px bottom crimson accent tucked cleanly inside the rounded border
        if self.isChecked() and self.isEnabled():
            painter.fillRect(
                4,
                self.height() - 3,
                max(0, self.width() - 8),
                2,
                QColor(COLORS["accent"]),
            )

        # Subtle painted status dot on the right for milestones that have events
        if self._dot_state in ("ready", "draft", "blocked") and not self._locked:
            dpr = max(1.0, float(self.devicePixelRatioF()))
            dot = status_dot_pixmap(self._dot_state, 7, dpr=dpr)
            if not dot.isNull():
                x = self.width() - 13
                y = (self.height() - 7) // 2 - (1 if self.isChecked() else 0)
                painter.drawPixmap(x, y, dot)
        painter.end()


class EventRibbon(QFrame):
    """Single-row 38px heart-milestone ribbon with Special events menu and secondary + New button."""

    milestoneSelected = Signal(int)
    specialEventSelected = Signal(str)
    newEventRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("eventRibbon")
        self.setFixedHeight(38)
        self.setAccessibleName("Heart event milestone ribbon")
        self._romanceable = True
        self._selected_hearts: int | None = 2
        self._selected_event_id: str = ""
        self._events: list[StoryEvent] = []
        self._readiness: dict[str, EventReadiness] = {}
        self.milestone_buttons: dict[int, _MilestonePill] = {}
        self.heart_buttons = self.milestone_buttons
        self._build_ui()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            f"QFrame#eventRibbon {{ background: {COLORS['highlight']}; "
            f"border-bottom: 1px solid {COLORS['rule']}; }}"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 5, 10, 5)
        row.setSpacing(4)

        for hearts in ROMANCE_HEARTS:
            btn = _MilestonePill(hearts)
            btn.clicked.connect(lambda _=False, h=hearts: self.milestoneSelected.emit(h))
            self.milestone_buttons[hearts] = btn
            row.addWidget(btn)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setFixedHeight(16)
        sep.setStyleSheet(f"color: {COLORS['rule']};")
        row.addWidget(sep)

        self.special_button = QToolButton()
        self.special_btn = self.special_button
        self.special_button.setFixedHeight(28)
        self.special_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.special_button.setIcon(event_icon("star", 13))
        self.special_button.setIconSize(QSize(13, 13))
        self.special_button.setText("Special ▾")
        self.special_button.setFont(ui_font(12, semibold=True))
        self.special_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.special_button.setAccessibleName("Special, seasonal, intro, and custom heart events")
        self.special_button.setToolTip("Special, intro, seasonal, and custom heart events")
        self.special_button.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; border: 1px solid {COLORS['rule']}; "
            f"border-radius: 6px; padding: 2px 9px; min-height: 0px; min-width: 0px; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['rule_strong']}; }}"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        self.special_menu = QMenu(self.special_button)
        self.special_button.setMenu(self.special_menu)
        row.addWidget(self.special_button)

        row.addStretch(1)

        self.new_button = QPushButton("New")
        self.new_btn = self.new_button
        self.new_button.setFixedHeight(28)
        self.new_button.setIcon(event_icon("plus", 12))
        self.new_button.setIconSize(QSize(12, 12))
        self.new_button.setFont(ui_font(12, semibold=True))
        self.new_button.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {COLORS['paper']}; border: 1px solid {COLORS['cedar_button']}; "
            f"border-radius: 6px; padding: 2px 10px; min-height: 0px; min-width: 0px; color: {COLORS['text']}; }}"
            f"QPushButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            f"QPushButton:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
            f"QPushButton:disabled {{ border-image: none; background: {COLORS['page']}; border-color: {COLORS['rule']}; color: {COLORS['disabled']}; }}"
        )
        self.new_button.setAccessibleName("Create a new heart event")
        self.new_button.setToolTip("Create a new event at this heart milestone")
        self.new_button.clicked.connect(self._on_new_clicked)
        row.addWidget(self.new_button)

    def set_new_button_visible(self, visible: bool) -> None:
        self.new_button.setVisible(bool(visible))

    def _on_new_clicked(self) -> None:
        if self._selected_hearts in ROMANCE_HEARTS:
            self.newEventRequested.emit(self._selected_hearts)
        else:
            self.newEventRequested.emit("special")

    def update_ribbon(
        self,
        events: list[StoryEvent],
        readiness_map: dict[str, EventReadiness],
        *,
        selected_hearts: int | None,
        selected_event_id: str = "",
        romanceable: bool = True,
    ) -> None:
        self._events = list(events)
        self._readiness = dict(readiness_map)
        self._selected_hearts = selected_hearts
        self._selected_event_id = selected_event_id
        self._romanceable = bool(romanceable)

        by_heart: dict[int, list[StoryEvent]] = {h: [] for h in ROMANCE_HEARTS}
        specials: list[StoryEvent] = []
        for ev in events:
            if is_standard_milestone_event(ev) and ev.hearts in by_heart:
                by_heart[ev.hearts].append(ev)
            else:
                specials.append(ev)

        for hearts in ROMANCE_HEARTS:
            btn = self.milestone_buttons[hearts]
            bucket = by_heart[hearts]
            locked = (not self._romanceable) and hearts in (10, 14) and not bucket
            active = (selected_hearts == hearts) and not locked

            if locked:
                dot_state = "empty"
                tip = "Enable 'Open to romance' in About them to add dating and marriage events."
            elif not bucket:
                dot_state = "empty"
                tip = f"{hearts}-heart milestone (empty — click to start one)"
            else:
                has_blocked = any(
                    (rd := readiness_map.get(ev.id)) is not None and rd.level == "blocked"
                    for ev in bucket
                )
                has_warn = any(
                    (rd := readiness_map.get(ev.id)) is not None and rd.level == "warnings"
                    for ev in bucket
                )
                all_ready = all(ev.status == "ready" for ev in bucket)
                if has_blocked:
                    dot_state = "blocked"
                    tip = f"{hearts}-heart milestone ({len(bucket)} event(s) — needs attention)"
                elif all_ready and not has_warn:
                    dot_state = "ready"
                    tip = f"{hearts}-heart milestone ({len(bucket)} ready)"
                elif all_ready and has_warn:
                    dot_state = "draft"
                    tip = f"{hearts}-heart milestone ({len(bucket)} ready with notes)"
                else:
                    dot_state = "draft"
                    tip = f"{hearts}-heart milestone ({len(bucket)} draft)"

            btn.configure(
                active=active,
                dot_state=dot_state,
                count=len(bucket),
                locked=locked,
                tooltip=tip,
            )

        self.special_menu.clear()
        grouped: dict[str, list[StoryEvent]] = {k: [] for k, _ in _SPECIAL_CATEGORY_LABELS}
        for ev in specials:
            grouped[special_group_for_event(ev)].append(ev)

        if specials:
            for key, heading in _SPECIAL_CATEGORY_LABELS:
                items = grouped[key]
                if not items:
                    continue
                hdr = self.special_menu.addAction(heading.replace("&", "&&"))
                hdr.setEnabled(False)
                for ev in items:
                    rd = readiness_map.get(ev.id)
                    if rd is not None and rd.level == "blocked":
                        state = "blocked"
                    elif ev.status == "ready" and (rd is None or rd.level == "ready"):
                        state = "ready"
                    else:
                        state = "draft"
                    h_txt = f"{_heart_count_text(ev.hearts)} · " if ev.hearts is not None else ""
                    title = (ev.name or "Untitled event").replace("&", "&&")
                    act = self.special_menu.addAction(
                        status_dot_icon(state, 8),
                        f"{h_txt}{title}",
                        lambda _=False, eid=ev.id: self.specialEventSelected.emit(eid),
                    )
                    act.setCheckable(True)
                    act.setChecked(ev.id == selected_event_id)
            self.special_menu.addSeparator()
        else:
            empty_act = self.special_menu.addAction("No special events yet")
            empty_act.setEnabled(False)
            self.special_menu.addSeparator()

        create_menu = self.special_menu.addMenu("New special event")
        create_menu.setIcon(event_icon("plus", 12))
        for key, heading in (
            ("intro", "0-heart intro event"),
            ("custom_hearts", "Custom heart level…"),
            ("festival", "Festival / seasonal event"),
            ("marriage", "Post-marriage / anniversary"),
            ("repeatable", "Repeatable daily event"),
            ("special", "Special / follow-up event"),
        ):
            create_menu.addAction(
                heading,
                lambda _=False, cat=key: self.newEventRequested.emit(cat),
            )

        self.special_button.setText(f"Special ({len(specials)}) ▾" if specials else "Special ▾")
        can_add = len(events) < 100 and (
            selected_hearts not in (10, 14) or self._romanceable or selected_hearts is None
        )
        self.new_button.setEnabled(can_add)


def _crisp_more_icon(size: int = 14) -> QIcon:
    """Paint three crisp solid pixel dots for the Row 2 overflow menu (never hollow font glyphs)."""
    icon = QIcon()
    logical = max(12, int(size))
    dot = max(2, logical // 5)
    gap = max(2, dot)
    total_w = dot * 3 + gap * 2
    start_x = (logical - total_w) // 2
    cy = (logical - dot) // 2
    for mode, ink_key in (
        (QIcon.Mode.Normal, "text"),
        (QIcon.Mode.Active, "text"),
        (QIcon.Mode.Selected, "text"),
        (QIcon.Mode.Disabled, "disabled"),
    ):
        ink = QColor(COLORS[ink_key])
        for ratio in (1.0, 2.0):
            phys = int(round(logical * ratio))
            pix = QPixmap(phys, phys)
            pix.fill(Qt.GlobalColor.transparent)
            pix.setDevicePixelRatio(ratio)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            for idx in range(3):
                p.fillRect(start_x + idx * (dot + gap), cy, dot, dot, ink)
            p.end()
            icon.addPixmap(pix, mode)
    return icon


def _paint_step_status_glyph(painter: QPainter, state: str, x: int, y: int) -> None:
    """Paint a crisp integer-pixel checkmark, warning mark, or open ring for StepProgressBar."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    if state == "done":
        ink = QColor(COLORS["primary"])
        # Crisp 9x9 pixel checkmark
        for px, py in (
            (1, 5), (2, 6), (3, 7),
            (2, 5), (3, 6), (4, 6),
            (4, 5), (5, 4), (6, 3), (7, 2), (8, 1),
            (5, 5), (6, 4), (7, 3), (8, 2),
        ):
            painter.fillRect(x + px, y + py, 1, 1, ink)
    elif state == "warning":
        bg = QColor(COLORS["gold"])
        ink = QColor(COLORS["gold_ink"])
        # Crisp 9x9 amber badge with exclamation mark
        painter.fillRect(x + 2, y + 0, 5, 1, ink)
        painter.fillRect(x + 1, y + 1, 7, 1, bg)
        painter.fillRect(x + 0, y + 2, 9, 5, bg)
        painter.fillRect(x + 1, y + 7, 7, 1, bg)
        painter.fillRect(x + 2, y + 8, 5, 1, ink)
        painter.fillRect(x + 4, y + 2, 1, 3, ink)
        painter.fillRect(x + 4, y + 6, 1, 1, ink)
    elif state == "todo":
        ring = QColor(COLORS["rule_strong"])
        # Crisp 7x7 open ring centered inside the 9x9 badge slot
        rx, ry = x + 1, y + 1
        painter.fillRect(rx + 2, ry + 0, 3, 1, ring)
        painter.fillRect(rx + 2, ry + 6, 3, 1, ring)
        painter.fillRect(rx + 0, ry + 2, 1, 3, ring)
        painter.fillRect(rx + 6, ry + 2, 1, 3, ring)
        painter.fillRect(rx + 1, ry + 1, 1, 1, ring)
        painter.fillRect(rx + 5, ry + 1, 1, 1, ring)
        painter.fillRect(rx + 1, ry + 5, 1, 1, ring)
        painter.fillRect(rx + 5, ry + 5, 1, 1, ring)
    painter.restore()


class _StepPill(QToolButton):
    """Single guided-step pill for StepProgressBar with crimson active underline and crisp status icon."""

    def __init__(self, index: int, title: str, parent=None):
        super().__init__(parent)
        self.step_index = int(index)
        self.step_title = title
        self._state = "todo"
        self._active = False
        self.setCheckable(True)
        self.setFixedHeight(28)
        self.setObjectName("stepProgressPill")
        self.setText(f"{self.step_index + 1}  {title.replace('&', '&&')}")
        self.setAccessibleName(f"Step {self.step_index + 1}: {title}")
        self.setToolTip(f"Step {self.step_index + 1}: {title}")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.configure(active=False, state="todo")

    def step_state(self) -> str:
        return self._state

    def configure(self, *, active: bool, state: str) -> None:
        self._active = bool(active)
        self._state = state if state in ("done", "active", "warning", "todo") else "todo"
        has_badge = self._state in ("done", "warning") or (self._state == "todo" and not self._active)
        with QSignalBlocker(self):
            self.setChecked(self._active)
            self.setFont(ui_font(11, bold=self._active, semibold=not self._active))
            self._apply_style(active=self._active, has_dot=has_badge)
        self.update()

    def _apply_style(self, *, active: bool, has_dot: bool) -> None:
        pad_right = 12 if has_dot else 5
        pad_left = 4
        weight = 700 if active else 600
        if active:
            self.setStyleSheet(
                f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
                f"border: 1px solid {COLORS['cedar_button']}; border-radius: 6px; "
                f"padding: 2px {pad_right}px 3px {pad_left}px; min-height: 0px; min-width: 0px; "
                f"font-size: 11px; font-weight: {weight}; color: {COLORS['text']}; }}"
                f"QToolButton:hover {{ border-image: none; background: {COLORS['paper']}; "
                f"border-color: {COLORS['cedar_dark']}; }}"
            )
            return
        ink = COLORS["text"] if self._state in ("done", "warning") else COLORS["muted"]
        self.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; "
            f"border: 1px solid transparent; border-radius: 6px; "
            f"padding: 2px {pad_right}px 2px {pad_left}px; min-height: 0px; min-width: 0px; "
            f"font-size: 11px; font-weight: {weight}; color: {ink}; }}"
            f"QToolButton:hover {{ border-image: none; background: {COLORS['hover']}; "
            f"border-color: {COLORS['rule']}; color: {COLORS['text']}; }}"
            f"QToolButton:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
        )

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        if self._active:
            painter.fillRect(
                4,
                self.height() - 3,
                max(0, self.width() - 8),
                2,
                QColor(COLORS["accent"]),
            )

        if self._state in ("done", "warning") or (self._state == "todo" and not self._active):
            gx = self.width() - 11
            gy = (self.height() - 9) // 2 - (1 if self._active else 0)
            _paint_step_status_glyph(painter, self._state, gx, gy)
        painter.end()


_STEP_DEFINITIONS: tuple[tuple[int, str], ...] = (
    (0, "When & where"),
    (1, "Cast & stage"),
    (2, "Dialogue"),
    (3, "Action & animation"),
    (4, "Watch & finish"),
)


class StepProgressBar(QFrame):
    """Sleek 36px 5-step guided stepper bar fitting cleanly inside 680px+."""

    stepSelected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("stepProgressBar")
        self.setFixedHeight(36)
        self.setAccessibleName("Guided heart event steps")
        self._current_step = 0
        self._states: dict[int, str] = {i: "todo" for i, _ in _STEP_DEFINITIONS}
        self.step_buttons: list[_StepPill] = []
        self._separators: list[QLabel] = []
        self._build_ui()
        self._refresh_pills()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            f"QFrame#stepProgressBar {{ background: {COLORS['highlight']}; "
            f"border-bottom: 1px solid {COLORS['rule']}; }}"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 4, 3, 4)
        row.setSpacing(1)

        for idx, title in _STEP_DEFINITIONS:
            if idx > 0:
                sep = QLabel("›")
                sep.setAlignment(Qt.AlignmentFlag.AlignCenter)
                sep.setFixedWidth(5)
                sep.setStyleSheet(
                    f"background: transparent; color: {COLORS['rule_strong']}; font-size: 12px; font-weight: 600;"
                )
                self._separators.append(sep)
                row.addWidget(sep)

            pill = _StepPill(idx, title)
            pill.clicked.connect(lambda _=False, i=idx: self._on_pill_clicked(i))
            self.step_buttons.append(pill)
            row.addWidget(pill)

        row.addStretch(1)

    def _on_pill_clicked(self, index: int) -> None:
        self.set_current_step(index)
        self.stepSelected.emit(index)

    def current_step(self) -> int:
        return self._current_step

    def step_state(self, index: int) -> str:
        return self._states.get(int(index), "todo")

    def set_current_step(self, index: int) -> None:
        clamped = max(0, min(len(self.step_buttons) - 1, int(index)))
        self._current_step = clamped
        self._refresh_pills()

    def set_step_states(self, states: dict[int, str]) -> None:
        for idx in range(len(self.step_buttons)):
            raw = states.get(idx, self._states.get(idx, "todo"))
            if raw == "active":
                self._current_step = idx
                self._states[idx] = "active"
            elif raw in ("done", "warning", "todo"):
                self._states[idx] = raw
            else:
                self._states[idx] = "todo"
        self._refresh_pills()

    def _refresh_pills(self) -> None:
        for idx, pill in enumerate(self.step_buttons):
            active = idx == self._current_step
            state = self._states.get(idx, "todo")
            pill.configure(active=active, state=state)


class StudioTopBar(QFrame):
    """Single-row 38px event header with editable title, Part switcher, Art & Clips, Status pill, and overflow menu."""

    titleChanged = Signal(str)
    partSelected = Signal(str)
    artClipsClicked = Signal()
    whenClicked = Signal()
    readinessClicked = Signal()
    playClicked = Signal()
    testInGameClicked = Signal()
    storyNotesRequested = Signal()
    startersDissectorRequested = Signal()
    duplicateEventRequested = Signal()
    toggleScriptDrawerRequested = Signal()
    deleteEventRequested = Signal()

    def __init__(self, parent=None, *, step_mode: bool = False):
        super().__init__(parent)
        self.setObjectName("studioTopBar")
        self.setFixedHeight(38)
        self.setAccessibleName("Current heart event controls")
        self._loading = False
        self._step_mode = False
        self._placeholder_count = 0
        self._full_when_text = "2 hearts · Town · 6 AM–Midnight"
        self._build_ui()
        if step_mode:
            self.set_step_mode(True)

    def _build_ui(self) -> None:
        self.setStyleSheet(
            f"QFrame#studioTopBar {{ background: {COLORS['paper']}; "
            f"border-bottom: 1px solid {COLORS['rule']}; }}"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 4, 10, 4)
        row.setSpacing(6)

        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Untitled heart event")
        self.title_edit.setAccessibleName("Heart event title")
        self.title_edit.setToolTip("Click to rename this heart event")
        self.title_edit.setFont(display_font(16))
        self.title_edit.setMinimumWidth(96)
        self.title_edit.setMaximumWidth(460)
        self.title_edit.setFixedHeight(28)
        self.title_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        disp_family = display_font_family()
        disp_weight = 700 if easy_read_enabled() else 400
        self.title_edit.setStyleSheet(
            f'QLineEdit {{ border-image: none; background: transparent; border: 1px solid transparent; '
            f'border-bottom: 1px dashed {COLORS["rule"]}; '
            f'border-radius: 5px; padding: 1px 6px; font-family: "{disp_family}"; font-size: 16px; '
            f'font-weight: {disp_weight}; color: {COLORS["text"]}; }}'
            f'QLineEdit:hover {{ border-image: none; background: {COLORS["hover"]}; border: 1px solid {COLORS["rule_strong"]}; }}'
            f'QLineEdit:focus {{ border-image: none; background: {COLORS["input"]}; border: 1px solid {COLORS["cedar_dark"]}; }}'
        )
        self.title_edit.textChanged.connect(self._on_title_edited)
        self.title_edit.editingFinished.connect(lambda: self.title_edit.setCursorPosition(0))
        row.addWidget(self.title_edit, 1)

        self.part_combo = QComboBox()
        self.part_combo.setFixedHeight(26)
        self.part_combo.setAccessibleName("Part switcher for this heart milestone")
        self.part_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.part_combo.setMinimumContentsLength(8)
        install_wheel_guard(self.part_combo)
        self.part_combo.currentIndexChanged.connect(self._on_part_changed)
        self.part_combo.setVisible(False)
        row.addWidget(self.part_combo)

        self.when_button = QPushButton("2 hearts · Town · 6 AM–Midnight ▾")
        self.when_btn = self.when_button
        self.when_button.setFixedHeight(26)
        self.when_button.setIcon(event_icon("calendar", 14))
        self.when_button.setIconSize(QSize(14, 14))
        self.when_button.setFont(ui_font(12, semibold=False))
        self.when_button.setAccessibleName("When this heart event plays")
        self.when_button.setToolTip("Edit when and where this event triggers in Stardew Valley")
        self.when_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.when_button.setMinimumWidth(80)
        self.when_button.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {COLORS['highlight']}; border: 1px solid {COLORS['rule']}; "
            f"border-radius: 6px; padding: 2px 9px; min-height: 0px; min-width: 0px; font-size: 12px; font-weight: 500; "
            f"color: {COLORS['text']}; text-align: left; }}"
            f"QPushButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['rule_strong']}; }}"
        )
        self.when_button.clicked.connect(self.whenClicked.emit)
        row.addWidget(self.when_button, 100)

        self._trailing_spacer = row.addStretch(1)
        self._row_layout = row

        self.art_clips_btn = QPushButton("Art && Clips")
        self.art_clips_btn.setFixedHeight(26)
        self.art_clips_btn.setFont(ui_font(12, semibold=True))
        self.art_clips_btn.setIconSize(QSize(13, 13))
        self.art_clips_btn.setAccessibleName("Open Art and Clips studio library")
        self.art_clips_btn.clicked.connect(self.artClipsClicked.emit)
        self.set_placeholder_count(0)
        row.addWidget(self.art_clips_btn)

        self.readiness_button = QPushButton("Draft ▾")
        self.readiness_btn = self.readiness_button
        self.readiness_button.setFixedHeight(26)
        self.readiness_button.setIcon(self._padded_dot_icon("draft"))
        self.readiness_button.setIconSize(QSize(12, 8))
        self.readiness_button.setFont(ui_font(12, semibold=True))
        self.readiness_button.setAccessibleName("Event publish status and checks")
        self.readiness_button.setToolTip("Check event health or toggle whether this event is included in the exported mod")
        self.readiness_button.clicked.connect(self.readinessClicked.emit)
        row.addWidget(self.readiness_button)

        self.play_button = QPushButton("Play")
        self.play_btn = self.play_button
        self.play_button.setFixedHeight(26)
        self.play_button.setObjectName("primary")
        self.play_button.setIcon(event_icon("play", 13, tone="light"))
        self.play_button.setIconSize(QSize(13, 13))
        self.play_button.setFont(ui_font(12, semibold=True))
        self.play_button.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {COLORS['primary']}; border: 1px solid {COLORS['primary_border']}; "
            f"border-radius: 6px; padding: 2px 11px; min-height: 0px; min-width: 0px; color: {COLORS['primary_text']}; }}"
            f"QPushButton:hover {{ border-image: none; background: {COLORS['primary_hover']}; }}"
            f"QPushButton:pressed {{ border-image: none; background: {COLORS['primary_pressed']}; }}"
        )
        self.play_button.setAccessibleName("Play or pause live stage preview")
        self.play_button.setToolTip("Play live scene on Stage (Space)")
        self.play_button.clicked.connect(self.playClicked.emit)
        row.addWidget(self.play_button)

        self.test_button = QPushButton("Test")
        self.test_btn = self.test_button
        self.test_button.setFixedHeight(26)
        self.test_button.setObjectName("quiet")
        self.test_button.setFont(ui_font(12, semibold=True))
        self.test_button.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {COLORS['paper']}; border: 1px solid {COLORS['cedar_button']}; "
            f"border-radius: 6px; padding: 2px 10px; min-height: 0px; min-width: 0px; color: {COLORS['text']}; }}"
            f"QPushButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            f"QPushButton:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
        )
        self.test_button.setAccessibleName("Test this heart event in Stardew Valley")
        self.test_button.setToolTip("Export, hot-reload in SMAPI, and inspect latest SMAPI log")
        self.test_button.clicked.connect(self.testInGameClicked.emit)
        row.addWidget(self.test_button)

        self.overflow_button = QToolButton()
        self.overflow_button.setFixedSize(30, 26)
        self.overflow_button.setIcon(_crisp_more_icon(14))
        self.overflow_button.setIconSize(QSize(14, 14))
        self.overflow_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.overflow_button.setAccessibleName("More event actions")
        self.overflow_button.setToolTip("More event actions")
        self.overflow_button.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {COLORS['page']}; border: 1px solid {COLORS['rule']}; "
            f"border-radius: 6px; padding: 2px 4px; min-height: 24px; min-width: 24px; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['rule_strong']}; }}"
            f"QToolButton:pressed {{ border-image: none; background: {COLORS['pressed']}; border-color: {COLORS['cedar_dark']}; }}"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        self.overflow_menu = QMenu(self.overflow_button)
        self.overflow_menu.addAction(
            event_icon("code", 14),
            "View Stardew script && patches…",
            self.toggleScriptDrawerRequested.emit,
        )
        self.overflow_menu.addAction(
            event_icon("search", 14),
            "Browse Stardew events…",
            self.startersDissectorRequested.emit,
        )
        self.overflow_menu.addAction(
            event_icon("book", 14),
            "Story notes…",
            self.storyNotesRequested.emit,
        )
        self.overflow_menu.addSeparator()
        self.overflow_menu.addAction(
            event_icon("copy", 14),
            "Duplicate event",
            self.duplicateEventRequested.emit,
        )
        self.overflow_menu.addSeparator()
        delete_act = QAction(event_icon("trash", 14), "Delete event", self.overflow_menu)
        delete_act.triggered.connect(self.deleteEventRequested.emit)
        self.overflow_menu.addAction(delete_act)
        self.overflow_button.setMenu(self.overflow_menu)
        row.addWidget(self.overflow_button)

    def placeholder_count(self) -> int:
        return self._placeholder_count

    def set_placeholder_count(self, count: int) -> None:
        self._placeholder_count = max(0, int(count))
        if self._placeholder_count > 0:
            self.art_clips_btn.setText(f"Art && Clips · {self._placeholder_count}")
            self.art_clips_btn.setIcon(self._padded_dot_icon("draft", dot_size=7, right_pad=4))
            self.art_clips_btn.setIconSize(QSize(11, 7))
            unit = "placeholder" if self._placeholder_count == 1 else "placeholders"
            self.art_clips_btn.setToolTip(
                f"Open Art & Clips library — {self._placeholder_count} {unit} ready to paint or build"
            )
            self.art_clips_btn.setStyleSheet(
                f"QPushButton {{ border-image: none; background: {COLORS['warning_soft']}; "
                f"border: 1px solid {COLORS['warning_rule']}; border-radius: 6px; "
                f"padding: 2px 9px; min-height: 0px; min-width: 0px; color: {COLORS['warning']}; }}"
                f"QPushButton:hover {{ border-image: none; background: {COLORS['gold_soft']}; border-color: {COLORS['cedar_dark']}; }}"
            )
        else:
            self.art_clips_btn.setText("Art && Clips")
            self.art_clips_btn.setIcon(event_icon("palette", 13))
            self.art_clips_btn.setIconSize(QSize(13, 13))
            self.art_clips_btn.setToolTip("Open Art & Clips library (animations, outfits, props, creatures, and private sets)")
            self.art_clips_btn.setStyleSheet(
                f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
                f"border: 1px solid {COLORS['cedar_button']}; border-radius: 6px; "
                f"padding: 2px 9px; min-height: 0px; min-width: 0px; color: {COLORS['text']}; }}"
                f"QPushButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
                f"QPushButton:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
            )

    def step_mode(self) -> bool:
        return self._step_mode

    def set_step_mode(self, enabled: bool) -> None:
        self._step_mode = bool(enabled)
        show_legacy = not self._step_mode
        self.when_button.setVisible(show_legacy)
        self.play_button.setVisible(show_legacy)
        self.test_button.setVisible(show_legacy)
        # In step mode, let title_edit expand naturally before pushing right-side controls
        if hasattr(self, "_row_layout"):
            self._row_layout.setStretchFactor(self.title_edit, 10 if self._step_mode else 0)
        # Keep icon-only overflow menu so Row 2 never duplicates Row 1's dropdown label
        self.overflow_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.overflow_button.setText("")
        self.overflow_button.setIcon(_crisp_more_icon(14))
        self.overflow_button.setFixedSize(30, 26)
        self.overflow_button.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {COLORS['page']}; border: 1px solid {COLORS['rule']}; "
            f"border-radius: 6px; padding: 2px 4px; min-height: 24px; min-width: 24px; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['rule_strong']}; }}"
            f"QToolButton:pressed {{ border-image: none; background: {COLORS['pressed']}; border-color: {COLORS['cedar_dark']}; }}"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        self._sync_title_width()

    def _on_title_edited(self, text: str) -> None:
        self.title_edit.setToolTip(f"{text}\nClick to rename this heart event" if text.strip() else "Click to rename this heart event")
        self._sync_title_width()
        if not self._loading:
            self.titleChanged.emit(text)

    def _sync_title_width(self) -> None:
        fm = QFontMetrics(self.title_edit.font())
        sample = self.title_edit.text() or self.title_edit.placeholderText() or "Untitled heart event"
        w = self.width()
        if self._step_mode:
            # Let the title expand generously into free top-bar room without squeezing right-side buttons
            right_used = (
                (self.part_combo.sizeHint().width() + 6 if self.part_combo.isVisible() else 0)
                + self.art_clips_btn.sizeHint().width()
                + self.readiness_button.sizeHint().width()
                + self.overflow_button.width()
                + 44
            )
            avail = max(140, w - right_used) if w > 0 else 360
            cap = min(460, avail)
            ideal = max(110, min(cap, fm.horizontalAdvance(sample) + 24))
            self.title_edit.setMinimumWidth(min(ideal, cap))
            self.title_edit.setMaximumWidth(ideal)
        else:
            if 0 < w < 740:
                cap = 175
            elif 0 < w < 980:
                cap = 235
            else:
                cap = 340
            target = max(84, min(cap, fm.horizontalAdvance(sample) + 22))
            self.title_edit.setMinimumWidth(target)
            self.title_edit.setMaximumWidth(target)

    @staticmethod
    def _padded_dot_icon(dot_state: str, dot_size: int = 8, right_pad: int = 4) -> QIcon:
        icon = QIcon()
        for ratio in (1.0, 2.0):
            src = status_dot_pixmap(dot_state, dot_size, dpr=ratio)
            if src.isNull():
                return QIcon()
            canvas = QPixmap(int((dot_size + right_pad) * ratio), int(dot_size * ratio))
            canvas.setDevicePixelRatio(ratio)
            canvas.fill(Qt.GlobalColor.transparent)
            p = QPainter(canvas)
            p.drawPixmap(0, 0, src)
            p.end()
            icon.addPixmap(canvas)
        return icon

    def _refresh_when_button_text(self) -> None:
        full = f"{self._full_when_text} ▾"
        self.when_button.setToolTip(
            f"{self._full_when_text}\nEdit when and where this event triggers in Stardew Valley"
        )
        fm = QFontMetrics(self.when_button.font())
        ideal_w = max(96, fm.horizontalAdvance(full) + 42)
        self.when_button.setMaximumWidth(ideal_w)
        avail = self.when_button.width() - 36
        if avail > 36 and fm.horizontalAdvance(full) > avail:
            elided = fm.elidedText(self._full_when_text, Qt.TextElideMode.ElideRight, max(24, avail - 14))
            self.when_button.setText(f"{elided} ▾")
            return
        self.when_button.setText(full)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_title_width()
        self._refresh_when_button_text()

    def _on_part_changed(self, index: int) -> None:
        if self._loading or index < 0:
            return
        eid = self.part_combo.itemData(index)
        if eid:
            self.partSelected.emit(str(eid))

    def set_compact_labels(self, compact: bool) -> None:
        self.test_button.setText("Test" if compact else "Test")

    def set_playing(self, playing: bool) -> None:
        if playing:
            self.play_button.setText("Pause")
            self.play_button.setIcon(event_icon("pause", 13, tone="light"))
        else:
            self.play_button.setText("Play")
            self.play_button.setIcon(event_icon("play", 13, tone="light"))

    def update_event(
        self,
        event: StoryEvent | None,
        readiness: EventReadiness | None = None,
        *,
        sibling_parts: list[StoryEvent] | None = None,
    ) -> None:
        self._loading = True
        try:
            has_ev = event is not None
            self.setVisible(has_ev)
            if event is None:
                return
            if self.title_edit.text() != event.name:
                with QSignalBlocker(self.title_edit):
                    self.title_edit.setText(event.name)
                    self.title_edit.setCursorPosition(0)
            self.title_edit.setToolTip(
                f"{event.name}\nClick to rename this heart event"
                if (event.name or "").strip()
                else "Click to rename this heart event"
            )
            self._sync_title_width()

            parts = sibling_parts or []
            show_parts = len(parts) > 1
            self.part_combo.setVisible(show_parts)
            if show_parts:
                with QSignalBlocker(self.part_combo):
                    self.part_combo.clear()
                    total = len(parts)
                    for idx, part in enumerate(parts):
                        title = part.name or "Untitled"
                        self.part_combo.addItem(f"Part {idx + 1} of {total} · {title}", part.id)
                    pos = self.part_combo.findData(event.id)
                    if pos >= 0:
                        self.part_combo.setCurrentIndex(pos)

            self._full_when_text = summarize_trigger_pill(event)
            self._refresh_when_button_text()
            self.update_readiness(event.status, readiness)
        finally:
            self._loading = False

    def update_readiness(self, status: str, readiness: EventReadiness | None) -> None:
        err_n = len(readiness.errors) if readiness is not None else 0
        warn_n = len(readiness.warnings) if readiness is not None else 0
        total_fixes = err_n + warn_n

        if status == "ready":
            status_word = "Included in mod"
            if err_n > 0:
                dot = "blocked"
                text = f"Included in mod · {err_n} fix{'es' if err_n != 1 else ''} ▾"
                bg, border, ink = COLORS["warning_soft"], COLORS["warning_rule"], COLORS["warning"]
            elif warn_n > 0:
                dot = "draft"
                text = f"Included in mod · {warn_n} note{'s' if warn_n != 1 else ''} ▾"
                bg, border, ink = COLORS["warning_soft"], COLORS["warning_rule"], COLORS["warning"]
            else:
                dot = "ready"
                text = "Included in mod ▾"
                bg, border, ink = COLORS["success_soft"], COLORS["success_rule"], COLORS["success"]
        else:
            status_word = "Draft"
            if err_n > 0:
                dot = "draft"
                text = f"Draft · {err_n} fix{'es' if err_n != 1 else ''} ▾"
                bg, border, ink = COLORS["warning_soft"], COLORS["warning_rule"], COLORS["warning"]
            else:
                dot = "draft"
                text = "Draft ▾"
                bg, border, ink = COLORS["highlight"], COLORS["rule"], COLORS["muted"]

        self.readiness_button.setIcon(self._padded_dot_icon(dot))
        self.readiness_button.setText(text)
        self.readiness_button.setToolTip(
            f"Publish status: {status_word} · {total_fixes} check item(s)"
        )
        self.readiness_button.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {bg}; border: 1px solid {border}; border-radius: 6px; "
            f"padding: 2px 9px; min-height: 0px; min-width: 0px; color: {ink}; }}"
            f"QPushButton:hover {{ border-image: none; border-color: {COLORS['rule_strong']}; }}"
        )
