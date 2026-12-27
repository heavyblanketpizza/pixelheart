"""Pre-Flight Readiness Popover, Inline SMAPI Test Card, and SMAPI Test Popover.

- ReadinessPopover: Plain-English diagnostics from `validate_event` with
  clickable 1-click Fix buttons emitting `fixRequested(FixAction)`, plus
  explicit user-controlled `Include this event in exported mod` toggle
  (never silently demoting Ready -> Draft).
- SmapiTestCard(QFrame): Calm inline widget designed for Step 5 (`Watch & finish`):
  1. Export & install directly to Mods + open Mods folder.
  2. Verified 2-line SMAPI console box (`patch reload <ModId>` / `debug ebi <EventId>`)
     + `Copy commands` + `Copy natural-trigger setup` via `meetcute_core/playtesting.py`.
  3. 1-click `Check latest SMAPI log` via `read_latest_smapi_log_for_mod`.
- SmapiTestPopover(QDialog): Modal wrapper around `SmapiTestCard` with readiness
  summary row so existing callers stay DRY with zero duplicated SMAPI logic.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QFontDatabase
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import EventAssetPack, parse_event_assets
from meetcute_core.playtesting import (
    SmapiLogReport,
    build_event_hot_reload_commands,
    build_event_natural_trigger_commands,
    read_latest_smapi_log_for_mod,
)
from meetcute_core.story import (
    StoryEvent,
    event_game_id,
    exported_mod_id,
    exported_npc_id,
    parse_event,
)
from meetcute_core.story_compiler import EventReadiness, validate_event
from ..skin import COLORS
from ..widgets import button, label
from .icons import event_icon, event_icon_pixmap, status_dot_pixmap


def _mono_font(size: int = 12) -> QFont:
    installed = set(QFontDatabase.families())
    for candidate in ("Menlo", "SF Mono", "Consolas", "DejaVu Sans Mono", "Courier New"):
        if candidate in installed:
            font = QFont(candidate)
            font.setPixelSize(size)
            return font
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPixelSize(size)
    return font


_CARD_QUIET_BTN_CSS = (
    f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
    f"border: 1px solid {COLORS['cedar_button']}; border-radius: 6px; "
    f"padding: 3px 5px; min-height: 24px; min-width: 0px; "
    f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
    f"QPushButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
    f"QPushButton:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
)


def _clear_layout(layout: QVBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


def _divider() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setFixedHeight(1)
    line.setStyleSheet(f"background: {COLORS['rule']}; border: none;")
    return line


class ReadinessPopover(QDialog):
    """Plain-English Pre-Flight Readiness Checker with clickable 1-click Fix buttons."""

    fixRequested = Signal(object)
    statusToggled = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._readiness = EventReadiness(level="ready")
        self._fix_buttons: list[QPushButton] = []
        self._loading = False
        self.setWindowTitle("Event Readiness Check — MEETC#TE")
        self.setMinimumSize(480, 380)
        self.setAccessibleName("Event readiness diagnostics")
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.title_label = label("Pre-Flight Readiness Check", "sectionTitle")
        head.addWidget(self.title_label, 1)
        self.level_dot = label("", None)
        self.level_dot.setFixedSize(10, 10)
        self.level_dot.setPixmap(status_dot_pixmap("ready", 10))
        head.addWidget(self.level_dot)
        self.level_badge = label("All checks passed", "badge")
        self.level_badge.setProperty("tone", "success")
        head.addWidget(self.level_badge)
        root.addLayout(head)

        status_card = QFrame()
        status_card.setObjectName("panel")
        sc_lay = QVBoxLayout(status_card)
        sc_lay.setContentsMargins(12, 10, 12, 10)
        sc_lay.setSpacing(4)
        self.ready_toggle = QCheckBox("Include this event in exported mod")
        self.ready_toggle.setAccessibleName("Include this event in exported mod")
        self.ready_toggle.setToolTip(
            "You control whether this event exports. Editing it will never silently switch it back to Draft."
        )
        self.ready_toggle.toggled.connect(self._on_status_toggled)
        sc_lay.addWidget(self.ready_toggle)
        sc_lay.addWidget(
            label(
                "Unchecked events stay saved safely as Drafts and are skipped during export.",
                "hint",
                True,
            )
        )
        root.addWidget(status_card)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.issues_host = QWidget()
        self.issues_layout = QVBoxLayout(self.issues_host)
        self.issues_layout.setContentsMargins(0, 0, 4, 0)
        self.issues_layout.setSpacing(8)
        self.scroll.setWidget(self.issues_host)
        root.addWidget(self.scroll, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        self.close_btn = button("Done", self.accept)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

    def set_readiness(
        self,
        readiness: EventReadiness,
        *,
        status: str = "draft",
        event_name: str = "",
    ) -> None:
        self._loading = True
        try:
            self._readiness = readiness
            self.title_label.setText(f"Readiness · {event_name}" if event_name else "Pre-Flight Readiness Check")
            self.ready_toggle.setChecked(status == "ready")

            err_n = len(readiness.errors)
            warn_n = len(readiness.warnings)
            if readiness.level == "blocked":
                self.level_dot.setPixmap(status_dot_pixmap("blocked", 10))
                self.level_badge.setText(f"{err_n} fix{'es' if err_n != 1 else ''} needed")
                self.level_badge.setProperty("tone", "error")
            elif readiness.level == "warnings":
                self.level_dot.setPixmap(status_dot_pixmap("draft", 10))
                self.level_badge.setText(f"{warn_n} suggestion{'s' if warn_n != 1 else ''}")
                self.level_badge.setProperty("tone", "warning")
            else:
                self.level_dot.setPixmap(status_dot_pixmap("ready", 10))
                self.level_badge.setText("All checks passed")
                self.level_badge.setProperty("tone", "success")
            self.level_badge.style().unpolish(self.level_badge)
            self.level_badge.style().polish(self.level_badge)

            self._rebuild_issue_cards()
        finally:
            self._loading = False

    def issue_count(self) -> int:
        return len(self._readiness.issues)

    def fix_buttons(self) -> list[QPushButton]:
        return list(self._fix_buttons)

    def _rebuild_issue_cards(self) -> None:
        self._fix_buttons.clear()
        _clear_layout(self.issues_layout)

        if not self._readiness.issues:
            ok_card = QFrame()
            ok_card.setObjectName("panel")
            ok_card.setProperty("tone", "success")
            ok_lay = QHBoxLayout(ok_card)
            ok_lay.setContentsMargins(12, 10, 12, 10)
            ok_lay.setSpacing(8)
            ok_icon = label("", None)
            ok_icon.setFixedSize(14, 14)
            ok_icon.setPixmap(event_icon_pixmap("check", 14))
            ok_lay.addWidget(ok_icon, 0, Qt.AlignmentFlag.AlignTop)
            ok_lay.addWidget(label("Everything checks out. No blocking issues or warnings.", "fieldLabel", True), 1)
            self.issues_layout.addWidget(ok_card)
            self.issues_layout.addStretch()
            return

        for issue in self._readiness.issues:
            card = QFrame()
            card.setObjectName("panel")
            tone = "error" if issue.level == "error" else "warning" if issue.level == "warning" else "info"
            card.setProperty("tone", tone)
            card_lay = QVBoxLayout(card)
            card_lay.setContentsMargins(12, 10, 12, 10)
            card_lay.setSpacing(6)
            icon_name = "error" if issue.level == "error" else "warning" if issue.level == "warning" else "info"
            msg_row = QHBoxLayout()
            msg_row.setContentsMargins(0, 0, 0, 0)
            msg_row.setSpacing(8)
            icon_lbl = label("", None)
            icon_lbl.setFixedSize(14, 14)
            icon_lbl.setPixmap(event_icon_pixmap(icon_name, 14))
            msg_row.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)
            msg = label(issue.message, None, True)
            msg_row.addWidget(msg, 1)
            card_lay.addLayout(msg_row)
            if issue.fix_action is not None:
                btn_row = QHBoxLayout()
                btn_row.setContentsMargins(0, 0, 0, 0)
                fix_btn = button(
                    issue.fix_action.label.replace("&", "&&"),
                    lambda _=False, fa=issue.fix_action: self.fixRequested.emit(fa),
                    "primary" if issue.level == "error" else None,
                )
                fix_btn.setAccessibleName(f"Fix: {issue.fix_action.label}")
                self._fix_buttons.append(fix_btn)
                btn_row.addWidget(fix_btn)
                btn_row.addStretch()
                card_lay.addLayout(btn_row)
            self.issues_layout.addWidget(card)
        self.issues_layout.addStretch()

    def _on_status_toggled(self, checked: bool) -> None:
        if not self._loading:
            self.statusToggled.emit("ready" if checked else "draft")


class SmapiTestCard(QFrame):
    """Calm inline SMAPI test card for Step 5 (and wrapped by SmapiTestPopover)."""

    exportInstallRequested = Signal()
    openModsFolderRequested = Signal()
    commandsCopied = Signal(str)

    def __init__(
        self,
        *,
        export_install_callback: Callable[[], bool] | None = None,
        mods_folder: Path | str | None = None,
        show_readiness_row: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self._export_install_callback = export_install_callback
        self._mods_folder = Path(mods_folder) if mods_folder else None
        self._show_readiness_row = bool(show_readiness_row)
        self._mod_id = ""
        self._npc_id = ""
        self._internal_name = ""
        self._event_id = ""
        self._event_name = ""
        self._log_path: Path | None = None
        self._hot_reload_pair: tuple[str, str] = ("", "")
        self._natural_commands: list[str] = []

        self.setObjectName("smapiTestCard")
        self.setAccessibleName("Test this heart event in Stardew Valley")
        self._build_ui()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            f"QFrame#smapiTestCard {{ background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 8px; }}"
        )
        root = QVBoxLayout(self)
        if self._show_readiness_row:
            root.setContentsMargins(12, 12, 12, 12)
            root.setSpacing(10)
        else:
            root.setContentsMargins(8, 8, 8, 8)
            root.setSpacing(7)

        self.readiness_row_widget = QWidget()
        r_row = QHBoxLayout(self.readiness_row_widget)
        r_row.setContentsMargins(0, 0, 0, 0)
        r_row.setSpacing(6)
        r_row.addWidget(label("Health check:", "fieldLabel"))
        self.readiness_dot = label("", None)
        self.readiness_dot.setFixedSize(10, 10)
        self.readiness_dot.setPixmap(status_dot_pixmap("ready", 10))
        r_row.addWidget(self.readiness_dot)
        self.readiness_label = label("All checks passed", "badge")
        self.readiness_label.setProperty("tone", "success")
        r_row.addWidget(self.readiness_label)
        r_row.addStretch()
        self.readiness_row_widget.setVisible(self._show_readiness_row)
        root.addWidget(self.readiness_row_widget)

        self._readiness_divider = _divider()
        self._readiness_divider.setVisible(self._show_readiness_row)
        root.addWidget(self._readiness_divider)

        self.exp_card = QFrame()
        self.exp_card.setFrameShape(QFrame.Shape.NoFrame)
        self.exp_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        el = QVBoxLayout(self.exp_card)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(6)
        el.addWidget(label("Export to Stardew Valley", "fieldLabel", True))
        exp_row = QHBoxLayout()
        exp_row.setContentsMargins(0, 0, 0, 0)
        exp_row.setSpacing(6)
        self.export_install_btn = button("Export && install to Mods", self._on_export_install)
        self.export_install_btn.setStyleSheet(_CARD_QUIET_BTN_CSS)
        self.export_install_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.export_install_btn.setMinimumWidth(0)
        self.export_install_btn.setAccessibleName("Export and install mod pack directly to Stardew Valley Mods folder")
        self.open_mods_btn = button("Mods", self._on_open_mods)
        self.open_mods_btn.setStyleSheet(_CARD_QUIET_BTN_CSS)
        self.open_mods_btn.setIcon(event_icon("folder", 13))
        self.open_mods_btn.setIconSize(QSize(13, 13))
        self.open_mods_btn.setAccessibleName("Open Mods folder")
        self.open_mods_btn.setToolTip("Open your Stardew Valley Mods folder")
        exp_row.addWidget(self.export_install_btn, 1)
        exp_row.addWidget(self.open_mods_btn)
        el.addLayout(exp_row)

        self.install_status_label = label("Not installed yet this session", "hint", True)
        el.addWidget(self.install_status_label)
        root.addWidget(self.exp_card)

        root.addWidget(_divider())

        self.cmd_card = QFrame()
        self.cmd_card.setFrameShape(QFrame.Shape.NoFrame)
        self.cmd_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        cl = QVBoxLayout(self.cmd_card)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(6)
        cl.addWidget(label("Paste in SMAPI console to hot-reload and play", "fieldLabel", True))

        self.hot_reload_box = QPlainTextEdit()
        self.hot_reload_box.setReadOnly(True)
        self.hot_reload_box.setFont(_mono_font(11))
        self.hot_reload_box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.hot_reload_box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.hot_reload_box.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.hot_reload_box.setFixedHeight(66)
        self.hot_reload_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.hot_reload_box.setAccessibleName("Verified 2-line SMAPI hot-reload commands")
        cl.addWidget(self.hot_reload_box)

        copy_row = QHBoxLayout()
        copy_row.setContentsMargins(0, 0, 0, 0)
        copy_row.setSpacing(5)
        self.copy_hot_reload_btn = button("Copy reload && play", self.copy_hot_reload_commands)
        self.copy_hot_reload_btn.setStyleSheet(_CARD_QUIET_BTN_CSS)
        self.copy_hot_reload_btn.setIcon(event_icon("copy", 12))
        self.copy_hot_reload_btn.setIconSize(QSize(12, 12))
        self.copy_hot_reload_btn.setMinimumWidth(0)
        self.copy_hot_reload_btn.setAccessibleName("Copy 2-line SMAPI hot-reload commands")
        self.copy_hot_reload_btn.setToolTip("Copy patch reload and debug ebi commands")

        self.copy_natural_btn = button("Copy trigger test", self.copy_natural_trigger_commands)
        self.copy_natural_btn.setStyleSheet(_CARD_QUIET_BTN_CSS)
        self.copy_natural_btn.setIcon(event_icon("copy", 12))
        self.copy_natural_btn.setIconSize(QSize(12, 12))
        self.copy_natural_btn.setMinimumWidth(0)
        self.copy_natural_btn.setAccessibleName("Copy natural-trigger setup debug commands")
        self.copy_natural_btn.setToolTip("Copy debug commands to test natural trigger conditions in-game")
        copy_row.addWidget(self.copy_hot_reload_btn, 11)
        copy_row.addWidget(self.copy_natural_btn, 10)
        cl.addLayout(copy_row)

        self.copy_feedback = label("", "hint", True)
        self.copy_feedback.setVisible(False)
        cl.addWidget(self.copy_feedback)

        cl.addWidget(
            label(
                "Dialogue, timing, and staging hot-reload live. Brand-new custom locations need a Stardew restart.",
                "hint",
                True,
            )
        )
        root.addWidget(self.cmd_card)

        root.addWidget(_divider())

        self.log_card = QFrame()
        self.log_card.setFrameShape(QFrame.Shape.NoFrame)
        ll = QVBoxLayout(self.log_card)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        log_head = QHBoxLayout()
        log_head.setContentsMargins(0, 0, 0, 0)
        log_head.setSpacing(6)
        log_head.addWidget(label("SMAPI log", "fieldLabel"))
        log_head.addStretch(1)
        self.read_log_btn = button("Check latest SMAPI log", self._on_read_log)
        self.read_log_btn.setStyleSheet(_CARD_QUIET_BTN_CSS)
        self.read_log_btn.setMinimumWidth(0)
        self.read_log_btn.setAccessibleName("Read latest SMAPI log automatically")
        log_head.addWidget(self.read_log_btn)
        ll.addLayout(log_head)

        self.log_status = label("Check SMAPI-latest.txt for errors or warnings after testing.", "hint", True)
        ll.addWidget(self.log_status)

        self.log_output = QPlainTextEdit()
        self.log_output.setReadOnly(True)
        self.log_output.setFont(_mono_font(11))
        self.log_output.setMinimumHeight(96)
        self.log_output.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.log_output.setVisible(self._show_readiness_row)
        self.log_output.setAccessibleName("Filtered SMAPI log output")
        ll.addWidget(self.log_output, 1)
        root.addWidget(self.log_card, 1)

    def set_export_install_callback(self, callback: Callable[[], bool] | None) -> None:
        self._export_install_callback = callback

    def set_mods_folder(self, mods_folder: Path | str | None) -> None:
        self._mods_folder = Path(mods_folder) if mods_folder else None

    def set_install_status(self, text: str) -> None:
        self.install_status_label.setText(text or "Not installed yet this session")

    def set_event_context(
        self,
        event: StoryEvent | dict[str, Any],
        *,
        character: dict[str, Any],
        assets: EventAssetPack | dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        readiness: EventReadiness | None = None,
        last_installed_text: str = "",
        log_path: str | Path | None = None,
        mod_id: str | None = None,
        event_game_id_override: str | None = None,
    ) -> None:
        ev = parse_event(event, world=world, character=character)
        pack = parse_event_assets(assets)
        self._event_name = ev.name or "Untitled event"
        self._mod_id = str(mod_id or exported_mod_id(character))
        self._npc_id = exported_npc_id(character)
        self._internal_name = str(character.get("internal_name") or "")
        self._event_id = (
            str(event_game_id_override)
            if event_game_id_override
            else event_game_id(ev, character).replace("{{ModId}}", self._mod_id)
        )
        self._log_path = Path(log_path) if log_path else None

        if last_installed_text:
            self.install_status_label.setText(last_installed_text)

        rd = readiness if readiness is not None else validate_event(ev, pack, character=character, world=world)
        if rd.level == "blocked":
            self.readiness_dot.setPixmap(status_dot_pixmap("blocked", 10))
            self.readiness_label.setText(f"{len(rd.errors)} fix{'es' if len(rd.errors) != 1 else ''} needed")
            self.readiness_label.setProperty("tone", "error")
        elif rd.level == "warnings":
            self.readiness_dot.setPixmap(status_dot_pixmap("draft", 10))
            self.readiness_label.setText(f"{len(rd.warnings)} suggestion{'s' if len(rd.warnings) != 1 else ''}")
            self.readiness_label.setProperty("tone", "warning")
        else:
            self.readiness_dot.setPixmap(status_dot_pixmap("ready", 10))
            self.readiness_label.setText("All checks passed")
            self.readiness_label.setProperty("tone", "success")
        self.readiness_label.style().unpolish(self.readiness_label)
        self.readiness_label.style().polish(self.readiness_label)

        self._hot_reload_pair = build_event_hot_reload_commands(self._mod_id, self._event_id)
        self.hot_reload_box.setPlainText("\n".join(self._hot_reload_pair))

        tr = ev.trigger
        first_season = tr.seasons[0] if tr.seasons else None
        first_weekday = tr.weekdays[0] if tr.weekdays else None
        first_weather = next((w for w in tr.weathers if w != "any"), None)
        self._natural_commands = build_event_natural_trigger_commands(
            event_id=self._event_id,
            mod_id=self._mod_id,
            npc_id=self._npc_id,
            location=ev.trigger_location,
            entry_tiles=tr.entry_tiles,
            min_hearts=tr.min_hearts,
            friendship_points=tr.min_friendship_points,
            relationship=tr.relationship,
            season=first_season,
            weekday=first_weekday,
            time=tr.time_start,
            weather=first_weather,
            prerequisite_event_ids=tr.prerequisite_event_ids,
        )

    def hot_reload_commands(self) -> tuple[str, str]:
        return self._hot_reload_pair

    def natural_trigger_commands(self) -> list[str]:
        return list(self._natural_commands)

    def copy_hot_reload_commands(self) -> str:
        payload = "\n".join(self._hot_reload_pair)
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(payload)
        self.copy_feedback.setText("Copied 2-line hot-reload commands.")
        self.copy_feedback.setVisible(True)
        self.commandsCopied.emit(payload)
        return payload

    def copy_natural_trigger_commands(self) -> str:
        payload = "\n".join(self._natural_commands)
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(payload)
        self.copy_feedback.setText(f"Copied {len(self._natural_commands)} natural-trigger setup command(s).")
        self.copy_feedback.setVisible(True)
        self.commandsCopied.emit(payload)
        return payload

    def read_latest_log(self, log_path: str | Path | None = None) -> SmapiLogReport:
        target = log_path if log_path is not None else self._log_path
        report = read_latest_smapi_log_for_mod(
            self._mod_id or "MeetCute",
            npc_id=self._npc_id or None,
            internal_name=self._internal_name or None,
            log_path=target,
        )
        if not report.found:
            self.log_status.setText("No SMAPI-latest.txt log found yet. Launch Stardew Valley via SMAPI first.")
            self.log_output.setPlainText("")
        else:
            err_n, warn_n = len(report.errors), len(report.warnings)
            self.log_status.setText(
                f"Read {report.log_path.name if report.log_path else 'SMAPI-latest.txt'}: "
                f"{err_n} error(s), {warn_n} warning(s)."
            )
            self.log_output.setPlainText(
                "\n".join(report.lines)
                or "No errors, warnings, or entries for this mod were found in SMAPI-latest.txt."
            )
            self.log_output.setVisible(True)
        return report

    def _on_export_install(self) -> None:
        self.exportInstallRequested.emit()
        if self._export_install_callback is not None:
            ok = bool(self._export_install_callback())
            self.install_status_label.setText("Installed just now" if ok else "Export / install cancelled")

    def _on_open_mods(self) -> None:
        self.openModsFolderRequested.emit()
        if self._mods_folder and self._mods_folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._mods_folder)))

    def _on_read_log(self) -> None:
        self.read_latest_log()


class SmapiTestPopover(QDialog):
    """Modal Test in Stardew Valley dialog wrapping SmapiTestCard to stay DRY."""

    exportInstallRequested = Signal()
    openModsFolderRequested = Signal()
    commandsCopied = Signal(str)

    def __init__(
        self,
        *,
        export_install_callback: Callable[[], bool] | None = None,
        mods_folder: Path | str | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Test in Stardew Valley — MEETC#TE")
        self.setMinimumSize(580, 600)
        self.setAccessibleName("Test this heart event in Stardew Valley")

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        self.heading = label("Test in Stardew Valley", "sectionTitle")
        root.addWidget(self.heading)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        self.card = SmapiTestCard(
            export_install_callback=export_install_callback,
            mods_folder=mods_folder,
            show_readiness_row=True,
        )
        self.card.exportInstallRequested.connect(self.exportInstallRequested.emit)
        self.card.openModsFolderRequested.connect(self.openModsFolderRequested.emit)
        self.card.commandsCopied.connect(self.commandsCopied.emit)

        # Forward direct widget references for callers and tests
        self.readiness_dot = self.card.readiness_dot
        self.readiness_label = self.card.readiness_label
        self.exp_card = self.card.exp_card
        self.export_install_btn = self.card.export_install_btn
        self.open_mods_btn = self.card.open_mods_btn
        self.install_status_label = self.card.install_status_label
        self.cmd_card = self.card.cmd_card
        self.hot_reload_box = self.card.hot_reload_box
        self.copy_hot_reload_btn = self.card.copy_hot_reload_btn
        self.copy_natural_btn = self.card.copy_natural_btn
        self.copy_feedback = self.card.copy_feedback
        self.log_card = self.card.log_card
        self.read_log_btn = self.card.read_log_btn
        self.log_status = self.card.log_status
        self.log_output = self.card.log_output

        scroll.setWidget(self.card)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        self.close_btn = button("Close", self.accept)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

    def set_event_context(
        self,
        event: StoryEvent | dict[str, Any],
        *,
        character: dict[str, Any],
        assets: EventAssetPack | dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        readiness: EventReadiness | None = None,
        last_installed_text: str = "",
        log_path: str | Path | None = None,
    ) -> None:
        self.card.set_event_context(
            event,
            character=character,
            assets=assets,
            world=world,
            readiness=readiness,
            last_installed_text=last_installed_text,
            log_path=log_path,
        )
        self.heading.setText(f'Test "{self.card._event_name}" in Stardew Valley')

    def hot_reload_commands(self) -> tuple[str, str]:
        return self.card.hot_reload_commands()

    def natural_trigger_commands(self) -> list[str]:
        return self.card.natural_trigger_commands()

    def copy_hot_reload_commands(self) -> str:
        return self.card.copy_hot_reload_commands()

    def copy_natural_trigger_commands(self) -> str:
        return self.card.copy_natural_trigger_commands()

    def read_latest_log(self, log_path: str | Path | None = None) -> SmapiLogReport:
        return self.card.read_latest_log(log_path)
