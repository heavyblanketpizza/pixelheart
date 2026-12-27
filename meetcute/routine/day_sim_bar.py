"""Compact Day Simulator bar with live day playback, festival jump, and 'Why?' cascade explainer."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.game_clock import clock_label
from meetcute_core.routine import ACTIVE_FESTIVAL_BY_ID, SEASONS, WEEKDAY_NAMES
from meetcute_core.routine_sim import DayQuery, DaySimulationResult, RuleEvalStep
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, label


_WEATHER_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Sun", "sunny"),
    ("Rain", "rainy"),
    ("Green Rain", "green_rain"),
)

_STATUS_BADGE: dict[str, tuple[str, str]] = {
    "won": ("WON", "success"),
    "followed_goto": ("GOTO", "info"),
    "overridden": ("OVERRIDDEN", "warning"),
    "skipped": ("SKIPPED", "warning"),
    "disabled": ("DISABLED", "muted"),
    "not_applicable": ("DIDN'T APPLY", "muted"),
}


def _qt_escape(text: str) -> str:
    return str(text or "").replace("&", "&&")


def _clock_int_to_slider_index(clock_time: int) -> int:
    clamped = max(600, min(2600, int(clock_time)))
    hours, minutes = divmod(clamped, 100)
    total_mins = max(360, min(1560, hours * 60 + min(50, (minutes // 10) * 10)))
    return (total_mins - 360) // 10


def _slider_index_to_clock_int(index: int) -> int:
    total_mins = 360 + max(0, min(120, int(index))) * 10
    hours, minutes = divmod(total_mins, 60)
    return hours * 100 + minutes


def _short_clock_label(clock_time: int) -> str:
    hours, minutes = divmod(max(600, min(2600, int(clock_time))), 100)
    return clock_label(hours * 60 + minutes).replace(" (next day)", "+")


def _set_tone(widget: QWidget, tone: str) -> None:
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class CascadeExplainerDialog(QDialog):
    """Plain-English 'Why this rule won' 15-tier Stardew 1.6 schedule cascade explainer."""

    ruleJumpRequested = Signal(str)

    def __init__(
        self,
        result: DaySimulationResult,
        *,
        npc_name: str = "",
        on_select_rule: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._result = result
        self._on_select_rule = on_select_rule
        title_npc = f" · {npc_name}" if npc_name else ""
        self.setWindowTitle(f"Why This Rule Won{title_npc}")
        self.setMinimumSize(560, 460)
        self.resize(680, 560)
        self.setAccessibleName("Why this rule won schedule cascade explainer")
        self._build_ui()

    def _build_ui(self) -> None:
        res = self._result
        q = res.query
        weekday_full = WEEKDAY_NAMES.get(q.effective_weekday(), q.effective_weekday())
        weather_text = {
            "sunny": "Sunny",
            "rainy": "Rainy",
            "green_rain": "Green Rain",
        }.get(q.weather.lower(), q.weather.title())
        rel_text = "Married" if q.married else "Single"
        year_parity = "Odd" if (max(1, q.year) % 2 == 1) else "Even"

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        header_card = QFrame()
        header_card.setObjectName("panel")
        hl = QVBoxLayout(header_card)
        hl.setContentsMargins(12, 10, 12, 10)
        hl.setSpacing(4)
        hl.addWidget(
            label(
                f"{q.season.title()} {q.day} ({weekday_full}), Year {q.year} ({year_parity}) · "
                f"{weather_text} · {rel_text} · {q.hearts}♥",
                "sectionTitle",
                True,
            )
        )
        hl.addWidget(
            label(
                f"How Stardew Valley 1.6 picks today's schedule — evaluated from highest priority to lowest. "
                f"Active outfit: {res.outfit_context.title()}.",
                "muted",
                True,
            )
        )
        root.addWidget(header_card)

        if res.active_festival_id:
            fest = ACTIVE_FESTIVAL_BY_ID.get(res.active_festival_id)
            fest_name = fest.name if fest else res.active_festival_id
            if res.active_festival_attends:
                banner = label(
                    f"Active Festival Override: {fest_name} (Year {res.active_festival_year} map: {res.active_festival_map}). "
                    "Active festivals replace all daily schedule rules for the day.",
                    "notice",
                    True,
                )
                _set_tone(banner, "success")
            else:
                banner = label(
                    f"Active Festival Day: {fest_name}, but this character is set not to attend. "
                    "Normal schedule evaluation continues below.",
                    "notice",
                    True,
                )
                _set_tone(banner, "warning")
            root.addWidget(banner)

        if res.resort_eligible:
            resort_banner = label(
                "Ginger Island Resort eligible today (sunny non-festival day with resort open; uses Beach outfit).",
                "notice",
                True,
            )
            _set_tone(resort_banner, "info")
            root.addWidget(resort_banner)

        if res.spouse_patio_active:
            patio_banner = label(
                "Spouse Patio Active: Sunny non-winter Saturday with no matching marriage schedule places your spouse outdoors on the patio.",
                "notice",
                True,
            )
            _set_tone(patio_banner, "info")
            root.addWidget(patio_banner)

        if res.stay_home_reason and not res.active_festival_attends:
            stay_banner = label(f"Stay-home result: {res.stay_home_reason}", "notice", True)
            _set_tone(stay_banner, "warning")
            root.addWidget(stay_banner)

        if res.goto_trace and len(res.goto_trace) > 1:
            chain_banner = label("GOTO Jump Chain: " + "  →  ".join(res.goto_trace), "notice", True)
            _set_tone(chain_banner, "info")
            root.addWidget(chain_banner)

        if res.warnings:
            warn_banner = label("\n".join(f"• {w}" for w in res.warnings[:4]), "notice", True)
            _set_tone(warn_banner, "warning")
            root.addWidget(warn_banner)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 2, 4, 2)
        bl.setSpacing(6)

        self.other_toggle_btn: QToolButton | None = None
        self.other_rules_container: QWidget | None = None

        if not res.cascade:
            bl.addWidget(label("No schedules exist yet. Add a schedule in Daily to simulate.", "muted", True))
        else:
            won_steps = [s for s in res.cascade if s.status == "won"]
            goto_steps = [s for s in res.cascade if s.status == "followed_goto"]
            matched_other = sorted(
                [s for s in res.cascade if s.status in ("overridden", "skipped")],
                key=lambda s: (s.tier, s.schedule_key.casefold(), s.rule_name.casefold()),
            )
            unmatched_steps = sorted(
                [s for s in res.cascade if s.status not in ("won", "followed_goto", "overridden", "skipped")],
                key=lambda s: (s.tier, s.schedule_key.casefold(), s.rule_name.casefold()),
            )

            for step in won_steps:
                bl.addWidget(self._build_step_row(step, indented=False))
            for step in goto_steps:
                bl.addWidget(self._build_step_row(step, indented=True))

            if matched_other:
                if won_steps or goto_steps:
                    div = QFrame()
                    div.setObjectName("workspaceSeparator")
                    bl.addWidget(div)
                bl.addWidget(label("Also matched today (lower priority or skipped)", "eyebrow"))
                for step in matched_other:
                    bl.addWidget(self._build_step_row(step, indented=False))

            if unmatched_steps:
                if won_steps or goto_steps or matched_other:
                    div2 = QFrame()
                    div2.setObjectName("workspaceSeparator")
                    bl.addWidget(div2)
                toggle = QToolButton()
                toggle.setObjectName("painterToggle")
                toggle.setCheckable(True)
                toggle.setChecked(False)
                count_n = len(unmatched_steps)
                toggle.setText(f"▸ Other rules that didn't apply ({count_n})")
                toggle.setAccessibleName(f"Toggle {count_n} other rules that did not apply")
                container = QWidget()
                cl_other = QVBoxLayout(container)
                cl_other.setContentsMargins(0, 4, 0, 0)
                cl_other.setSpacing(6)
                for step in unmatched_steps:
                    cl_other.addWidget(self._build_step_row(step, indented=False))
                container.setVisible(False)

                def _toggle_other(checked: bool, btn: QToolButton = toggle, box: QWidget = container, n: int = count_n) -> None:
                    btn.setText(("▾ " if checked else "▸ ") + f"Other rules that didn't apply ({n})")
                    box.setVisible(checked)

                toggle.toggled.connect(_toggle_other)
                self.other_toggle_btn = toggle
                self.other_rules_container = container
                bl.addWidget(toggle, 0, Qt.AlignmentFlag.AlignLeft)
                bl.addWidget(container)

        bl.addStretch(1)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        if res.winning_rule is not None:
            jump_btn = button(
                _qt_escape(f"Edit Winning Rule ({res.winning_key or res.winning_rule.name})"),
                lambda: self._jump_to(res.winning_rule.id if res.winning_rule else ""),
                "primary",
            )
            footer.addWidget(jump_btn)
        footer.addStretch(1)
        close_btn = button("Close", self.accept, "quiet")
        close_btn.setDefault(True)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def _jump_to(self, rule_id: str) -> None:
        if not rule_id:
            return
        self.ruleJumpRequested.emit(rule_id)
        if self._on_select_rule is not None:
            self._on_select_rule(rule_id)
        self.accept()

    def _build_step_row(self, step: RuleEvalStep, *, indented: bool) -> QWidget:
        wrapper = QWidget()
        wl = QHBoxLayout(wrapper)
        wl.setContentsMargins(20 if indented else 0, 0, 0, 0)
        wl.setSpacing(0)

        card_frame = QFrame()
        card_frame.setObjectName("card")
        if step.status == "won":
            _set_tone(card_frame, "success")
        elif step.status == "followed_goto":
            _set_tone(card_frame, "info")
        elif step.status in ("overridden", "skipped"):
            _set_tone(card_frame, "warning")

        cl = QVBoxLayout(card_frame)
        cl.setContentsMargins(10, 7, 10, 7)
        cl.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)

        prefix = "↳ " if indented else ""
        title_lbl = label(f"{prefix}{step.rule_name or step.schedule_key or 'Unnamed rule'}", "fieldLabel")
        if step.status in ("skipped", "overridden", "disabled"):
            font = QFont(title_lbl.font())
            font.setStrikeOut(True)
            title_lbl.setFont(font)
            title_lbl.setStyleSheet(f"color: {COLORS['muted']};")
        elif step.status == "not_applicable":
            title_lbl.setStyleSheet(f"color: {COLORS['muted']};")
        top.addWidget(title_lbl, 1)

        if step.schedule_key:
            top.addWidget(label(step.schedule_key, "badge"))

        status_text, status_tone = _STATUS_BADGE.get(step.status, (step.status.upper(), "muted"))
        status_pill = label(status_text, "badge")
        if status_tone != "muted":
            _set_tone(status_pill, status_tone)
        top.addWidget(status_pill)

        if self._on_select_rule is not None and step.rule_id:
            open_btn = QToolButton()
            open_btn.setText("Open")
            open_btn.setObjectName("painterToggle")
            open_btn.setAccessibleName(f"Jump to rule {step.rule_name}")
            open_btn.clicked.connect(lambda _=False, rid=step.rule_id: self._jump_to(rid))
            top.addWidget(open_btn)

        cl.addLayout(top)
        cl.addWidget(label(step.reason, "muted", True))
        wl.addWidget(card_frame, 1)
        return wrapper


_COMPACT_BREAKPOINT = 740


class DaySimBar(QFrame):
    """Responsive live Day Simulator bar (1-row >= 740px, 2-row < 740px) with Play Day, time scrubber, winner pill & 'Why?'."""

    queryChanged = Signal(object)       # DayQuery
    timeScrubbed = Signal(int)          # Stardew int clock (600..2600)
    whyRequested = Signal()
    winnerClicked = Signal(str, str)    # (kind: "festival"|"rule", id)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("daySimBar")
        self.setFixedHeight(38)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Day simulator toolbar")
        self._loading = False
        self._last_result: DaySimulationResult | None = None
        self._winner_target: tuple[str, str] = ("", "")
        self._compact_two_row: bool | None = None

        self._play_timer = QTimer(self)
        self._play_timer.setInterval(260)
        self._play_timer.timeout.connect(self._tick_play_day)

        self._build_ui()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            f"QFrame#daySimBar {{ background: {COLORS['highlight']}; border-bottom: 1px solid {COLORS['rule']}; }}"
            f"QFrame#daySimBar QComboBox, QFrame#daySimBar QSpinBox {{"
            f"  border-image: none; background: {COLORS['input']}; border: 1px solid {COLORS['cedar_button']};"
            f"  border-radius: 4px; padding: 2px 6px; min-height: 24px; max-height: 28px;"
            f"}}"
            f"QFrame#daySimBar QComboBox {{ padding-right: 20px; }}"
            f"QFrame#daySimBar QSpinBox {{ padding-right: 16px; }}"
            f"QFrame#daySimBar QComboBox:focus, QFrame#daySimBar QSpinBox:focus {{ border: 1.5px solid {COLORS['cedar_dark']}; }}"
            "QFrame#daySimBar QToolButton#painterToggle { min-height: 22px; max-height: 28px; padding: 2px 7px; }"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 3, 6, 3)
        root.setSpacing(4)

        self._row1_layout = QHBoxLayout()
        self._row1_layout.setContentsMargins(0, 0, 0, 0)
        self._row1_layout.setSpacing(5)
        root.addLayout(self._row1_layout)

        self._row2_host = QWidget(self)
        self._row2_layout = QHBoxLayout(self._row2_host)
        self._row2_layout.setContentsMargins(0, 0, 0, 0)
        self._row2_layout.setSpacing(5)
        self._row2_host.hide()
        root.addWidget(self._row2_host)

        self.season_combo = QComboBox(self)
        self.season_combo.setAccessibleName("Simulated season")
        for s in SEASONS:
            self.season_combo.addItem(s.title(), s)
        self.season_combo.setFixedWidth(88)
        install_wheel_guard(self.season_combo)
        self.season_combo.currentIndexChanged.connect(self._emit_query)

        self.day_spin = QSpinBox(self)
        self.day_spin.setRange(1, 28)
        self.day_spin.setValue(1)
        self.day_spin.setPrefix("Day ")
        self.day_spin.setFixedWidth(80)
        self.day_spin.setToolTip("Day of month (1–28)")
        self.day_spin.setAccessibleName("Simulated day of month")
        install_wheel_guard(self.day_spin)
        self.day_spin.valueChanged.connect(self._on_day_changed)

        self.weekday_label = label("Mon", "muted")
        self.weekday_label.setParent(self)
        self.weekday_label.setFixedWidth(28)
        self.weekday_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.year_btn = QToolButton(self)
        self.year_btn.setObjectName("painterToggle")
        self.year_btn.setCheckable(True)
        self.year_btn.setText("Y1")
        self.year_btn.setFixedWidth(40)
        self.year_btn.setToolTip("Toggle Odd Year (Year 1) vs Even Year (Year 2) festival maps and Green Rain")
        self.year_btn.setAccessibleName("Toggle simulated Year 1 or Year 2")
        self.year_btn.toggled.connect(self._on_year_toggled)

        self.weather_combo = QComboBox(self)
        self.weather_combo.setAccessibleName("Simulated weather")
        for caption, key in _WEATHER_OPTIONS:
            self.weather_combo.addItem(caption, key)
        self.weather_combo.setFixedWidth(100)
        install_wheel_guard(self.weather_combo)
        self.weather_combo.currentIndexChanged.connect(self._emit_query)

        self.married_btn = QToolButton(self)
        self.married_btn.setObjectName("painterToggle")
        self.married_btn.setCheckable(True)
        self.married_btn.setText("Single")
        self.married_btn.setFixedWidth(68)
        self.married_btn.setToolTip("Toggle unmarried vs married schedule branch")
        self.married_btn.setAccessibleName("Toggle simulated married state")
        self.married_btn.toggled.connect(self._on_married_toggled)

        self.hearts_spin = QSpinBox(self)
        self.hearts_spin.setRange(0, 14)
        self.hearts_spin.setValue(0)
        self.hearts_spin.setSuffix(" ♥")
        self.hearts_spin.setFixedWidth(74)
        self.hearts_spin.setToolTip("Simulated friendship hearts (0–14)")
        self.hearts_spin.setAccessibleName("Simulated friendship hearts")
        install_wheel_guard(self.hearts_spin)
        self.hearts_spin.valueChanged.connect(self._emit_query)

        # Play Day toggle + Time scrubber (6:00 AM .. 2:00 AM)
        self.play_day_btn = QToolButton(self)
        self.play_day_btn.setObjectName("painterToggle")
        self.play_day_btn.setCheckable(True)
        self.play_day_btn.setText("▶")
        self.play_day_btn.setFixedWidth(28)
        self.play_day_btn.setToolTip("Play through the simulated day from 6:00 AM to 2:00 AM")
        self.play_day_btn.setAccessibleName("Play or pause simulated day clock")
        self.play_day_btn.toggled.connect(self._on_play_day_toggled)

        self.time_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.time_slider.setRange(0, 120)
        self.time_slider.setValue(_clock_int_to_slider_index(900))
        self.time_slider.setMinimumWidth(48)
        self.time_slider.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.time_slider.setToolTip("Scrub time of day (6:00 AM to 2:00 AM)")
        self.time_slider.setAccessibleName("Simulated time of day scrubber")
        self.time_slider.valueChanged.connect(self._on_slider_changed)

        self.clock_readout = label(_short_clock_label(900), "fieldLabel")
        self.clock_readout.setParent(self)
        self.clock_readout.setFixedWidth(60)
        self.clock_readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.winner_pill = QToolButton(self)
        self.winner_pill.setText("No rule")
        self.winner_pill.setObjectName("painterToggle")
        self.winner_pill.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.winner_pill.setMaximumWidth(180)
        self.winner_pill.setAccessibleName("Winning schedule rule for simulated day")
        self.winner_pill.clicked.connect(self._on_winner_clicked)

        self.why_btn = QToolButton(self)
        self.why_btn.setObjectName("painterToggle")
        self.why_btn.setText("Why?")
        self.why_btn.setToolTip("See why this schedule won today")
        self.why_btn.setAccessibleName("Open why this rule won cascade explainer")
        self.why_btn.clicked.connect(self.whyRequested.emit)

        self._row1_widgets: tuple[QWidget, ...] = (
            self.season_combo,
            self.day_spin,
            self.weekday_label,
            self.year_btn,
            self.weather_combo,
            self.married_btn,
            self.hearts_spin,
        )
        self._row2_widgets: tuple[tuple[QWidget, int], ...] = (
            (self.play_day_btn, 0),
            (self.time_slider, 1),
            (self.clock_readout, 0),
            (self.winner_pill, 0),
            (self.why_btn, 0),
        )
        self._apply_responsive_mode(max(self.width(), _COMPACT_BREAKPOINT))

    def _apply_responsive_mode(self, width: int) -> None:
        compact = width < _COMPACT_BREAKPOINT
        if compact != self._compact_two_row:
            while self._row1_layout.count():
                self._row1_layout.takeAt(0)
            while self._row2_layout.count():
                self._row2_layout.takeAt(0)

            for widget in self._row1_widgets:
                self._row1_layout.addWidget(widget)

            if compact:
                self._row1_layout.addStretch(1)
                for widget, stretch in self._row2_widgets:
                    self._row2_layout.addWidget(widget, stretch)
                self._row2_host.setVisible(True)
                self.setFixedHeight(70)
            else:
                for widget, stretch in self._row2_widgets:
                    self._row1_layout.addWidget(widget, stretch)
                self._row2_host.setVisible(False)
                self.setFixedHeight(38)

            self._compact_two_row = compact
            self.updateGeometry()

        if self._compact_two_row:
            self.weekday_label.setVisible(width >= 530)
            self.winner_pill.setVisible(width >= 420)
            self.winner_pill.setMaximumWidth(150 if width < 620 else 180)
        else:
            self.weekday_label.setVisible(width >= 960)
            self.winner_pill.setVisible(width >= 850)
            self.winner_pill.setMaximumWidth(120 if width < 1000 else 180)

    def minimumSizeHint(self) -> QSize:
        return QSize(420, 70 if self._compact_two_row else 38)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_responsive_mode(self.width())

    def stop_playback(self) -> None:
        self._play_timer.stop()
        with QSignalBlocker(self.play_day_btn):
            self.play_day_btn.setChecked(False)
            self.play_day_btn.setText("▶")

    def _on_play_day_toggled(self, checked: bool) -> None:
        self.play_day_btn.setText("■" if checked else "▶")
        if checked:
            if self.time_slider.value() >= 118:
                self.time_slider.setValue(0)
            self._play_timer.start()
        else:
            self._play_timer.stop()

    def _tick_play_day(self) -> None:
        nxt = self.time_slider.value() + 2  # +20 Stardew mins per tick
        if nxt > 120:
            self.stop_playback()
            return
        self.time_slider.setValue(nxt)

    def _on_day_changed(self, _value: int) -> None:
        self.weekday_label.setText(self.query().effective_weekday())
        self._emit_query()

    def _on_year_toggled(self, checked: bool) -> None:
        self.year_btn.setText("Y2" if checked else "Y1")
        self._emit_query()

    def _on_married_toggled(self, checked: bool) -> None:
        self.married_btn.setText("Married" if checked else "Single")
        self._emit_query()

    def _on_slider_changed(self, idx: int) -> None:
        clock_int = _slider_index_to_clock_int(idx)
        self.clock_readout.setText(_short_clock_label(clock_int))
        if not self._loading:
            self.timeScrubbed.emit(clock_int)

    def _on_winner_clicked(self) -> None:
        kind, tid = self._winner_target
        if kind and tid:
            self.winnerClicked.emit(kind, tid)
        else:
            self.whyRequested.emit()

    def _emit_query(self, *_args) -> None:
        if not self._loading:
            self.queryChanged.emit(self.query())

    def query(self) -> DayQuery:
        married = self.married_btn.isChecked()
        return DayQuery(
            season=self.season_combo.currentData() or "spring",
            day=self.day_spin.value(),
            year=2 if self.year_btn.isChecked() else 1,
            weather=self.weather_combo.currentData() or "sunny",
            married=married,
            hearts=self.hearts_spin.value(),
            relationship="married" if married else "unmarried",
        )

    def set_query(self, query: DayQuery, *, emit: bool = False) -> None:
        self._loading = True
        try:
            with QSignalBlocker(self.season_combo):
                idx = self.season_combo.findData(query.season)
                if idx >= 0:
                    self.season_combo.setCurrentIndex(idx)
            with QSignalBlocker(self.day_spin):
                self.day_spin.setValue(max(1, min(28, int(query.day))))
            self.weekday_label.setText(query.effective_weekday())
            is_y2 = max(1, int(query.year)) % 2 == 0
            with QSignalBlocker(self.year_btn):
                self.year_btn.setChecked(is_y2)
                self.year_btn.setText("Y2" if is_y2 else "Y1")
            with QSignalBlocker(self.weather_combo):
                w_idx = self.weather_combo.findData(query.weather)
                self.weather_combo.setCurrentIndex(w_idx if w_idx >= 0 else 0)
            married = bool(query.married)
            with QSignalBlocker(self.married_btn):
                self.married_btn.setChecked(married)
                self.married_btn.setText("Married" if married else "Single")
            with QSignalBlocker(self.hearts_spin):
                self.hearts_spin.setValue(max(0, min(14, int(query.hearts))))
        finally:
            self._loading = False
        if emit:
            self.queryChanged.emit(self.query())

    def current_time(self) -> int:
        return _slider_index_to_clock_int(self.time_slider.value())

    def set_time(self, clock_time: int, *, emit: bool = False) -> None:
        idx = _clock_int_to_slider_index(clock_time)
        self._loading = True
        try:
            with QSignalBlocker(self.time_slider):
                self.time_slider.setValue(idx)
            self.clock_readout.setText(_short_clock_label(_slider_index_to_clock_int(idx)))
        finally:
            self._loading = False
        if emit:
            self.timeScrubbed.emit(self.current_time())

    def set_simulation_result(self, result: DaySimulationResult) -> None:
        self._last_result = result
        if result.active_festival_id and result.active_festival_attends:
            fest = ACTIVE_FESTIVAL_BY_ID.get(result.active_festival_id)
            fname = fest.name if fest else result.active_festival_id
            text = f"★ {fname} (Y{result.active_festival_year})"
            bg, bd, fg = COLORS["gold_soft"], COLORS["gold"], COLORS["gold_ink"]
            self._winner_target = ("festival", result.active_festival_id)
            tip = f"Active festival overrides daily schedules — click to open {fname}."
        elif result.winning_rule is not None:
            key = result.winning_key or result.winning_rule.resolved_schedule_key()
            label_name = result.winning_rule.name or key
            text = label_name if len(label_name) <= 22 else (key or label_name[:20] + "…")
            bg, bd, fg = COLORS["success_soft"], COLORS["success_rule"], COLORS["success"]
            self._winner_target = ("rule", result.winning_rule.id)
            tip = f"Winning schedule: {result.winning_rule.name} ({result.winning_key}) — click to select."
        elif result.spouse_patio_active:
            text = "Spouse Patio"
            bg, bd, fg = COLORS["gold_soft"], COLORS["gold_rule"], COLORS["gold_ink"]
            self._winner_target = ("", "")
            tip = result.stay_home_reason
        else:
            text = "Stays home"
            bg, bd, fg = COLORS["warning_soft"], COLORS["warning_rule"], COLORS["warning"]
            self._winner_target = ("", "")
            tip = result.stay_home_reason or "No schedule rule applies today."

        self.winner_pill.setText(_qt_escape(text))
        self.winner_pill.setToolTip(tip)
        self.winner_pill.setStyleSheet(
            f"QToolButton {{ border-image: none; background: {bg}; border: 1px solid {bd}; "
            f"border-radius: 4px; color: {fg}; font-weight: 600; padding: 2px 8px; min-height: 22px; max-height: 28px; }}"
        )

    def last_result(self) -> DaySimulationResult | None:
        return self._last_result
