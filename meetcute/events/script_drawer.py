"""Collapsible Stardew Script & Content Patcher Patches Drawer + Raw Command Editor.

- ScriptDrawer: Collapsed by default (`</> Stardew Script & Content Patcher Patches`).
  Tab 1 ("Compiled Event Script") shows live Stardew 1.6.15 scripts grouped by
  Data/Events/<Location> and Data/Events/Temp, syntax-highlighted and synced to
  the selected Step.
  Tab 2 ("Content Patcher Patches") shows the formatted Content Patcher 2.x JSON
  preview (pre-story Load patches, asset Load patches, and EditData event patches).
- RawCommandEditor: Power-user raw command input with verified 1.6.15 command
  hints and a hard block on `attachCharacterToTempSprite` (MF-2).
"""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import re
from typing import Any
import uuid

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import EventAssetPack, parse_event_assets
from meetcute_core.story import (
    Beat,
    DialogueAnchor,
    PauseAnchor,
    RawCommand,
    StoryEvent,
    parse_event,
)
from meetcute_core.story_compiler import compile_event, compile_event_pack
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, label
from .icons import event_icon, event_icon_pixmap

_ATTACH_TEMP_SPRITE_RE = re.compile(r"\battachCharacterToTempSprite\b", re.IGNORECASE)

_VERIFIED_1615_COMMANDS: tuple[tuple[str, str, str], ...] = (
    ("pause", "pause 600", "Wait for N milliseconds before the next command."),
    ("speak", 'speak $npc "Hello there!$h"', "Show character portrait dialogue box."),
    ("message", 'message "A quiet breeze drifts across the pier."', "Show portraitless narration dialogue box."),
    ("textAboveHead", 'textAboveHead $npc "Over here!"', "Float a short speech bubble above a character."),
    ("faceDirection", "faceDirection $npc 2 true", "Rotate character (0=up, 1=right, 2=down, 3=left; trailing true continues immediately)."),
    ("move", "move $npc 2 0 1 true", "Walk orthogonal dx/dy tiles, ending in facing direction."),
    ("advancedMove", "advancedMove $npc false 2 0 0 2 2 100", "Multi-segment path with optional pauses and looping."),
    ("stopAdvancedMoves", "stopAdvancedMoves next", "Stop active looping patrols immediately or at the next tile."),
    ("waitForAllStationary", "waitForAllStationary", "Wait until all background walkers finish moving."),
    ("proceedPosition", "proceedPosition $npc", "Wait until a character finishes walking (or passes tile x y)."),
    ("showFrame", "showFrame $npc 16", "Hold a specific sprite frame (append true to flip horizontally)."),
    ("showKissFrame", "showKissFrame $npc false", "Display an NPC's Stardew 1.6 kiss pose frame."),
    ("animate", "animate $npc false true 180 16 17 18 19", "Play a sprite frame sequence."),
    ("stopAnimation", "stopAnimation $npc", "Stop a looping sprite animation cleanly."),
    ("emote", "emote $npc 20 true", "Show an emote bubble (20=heart, 32=happy, 16=!, 8=?)."),
    ("jump", "jump $npc 8", "Make a character hop with optional upward velocity."),
    ("shake", "shake $npc 1000", "Shake a character for N milliseconds."),
    ("playMusic", "playMusic sweet", "Switch background music track (or 'none' / 'continue')."),
    ("playSound", "playSound dwop", "Play a sound cue immediately."),
    ("viewport", "viewport 20 15 clamp true", "Snap camera to tile (or viewport -100 -100 true unfreeze to follow farmer)."),
    ("viewport move", "viewport move 1 0 3000", "Pan camera at integer velocity (vx, vy) for N milliseconds."),
    ("globalFade", "globalFade 0.007", "Fade screen to black."),
    ("globalFadeToClear", "globalFadeToClear 0.007", "Fade screen back to visible."),
    ("ambientLight", "ambientLight 0 0 0", "Set subtractive ambient lighting (0 0 0 = full bright; keep channels <= 254)."),
    ("glow", "glow 110 198 255 true", "Tint the screen with a color wash (works outdoors in rain)."),
    ("stopGlowing", "stopGlowing", "Clear an active held glow tint."),
    ("screenFlash", "screenFlash 0.8", "Brief white flash across the screen."),
    ("doAction", "doAction 10 8", "Trigger a map tile action (like toggling a lamp or door)."),
    ("addLantern", "addLantern 735 12 10 4", "Place a warm light pool at tile (x, y) with radius."),
    ("removeTemporarySprites", "removeTemporarySprites", "Clear all temporary sprites and animated effects."),
)


def _monospace_font(size: int = 12) -> QFont:
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPixelSize(size)
    return font


class _StardewScriptHighlighter(QSyntaxHighlighter):
    """Cozy farmhouse syntax highlighting for compiled Stardew 1.6.15 event scripts."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._header_fmt = QTextCharFormat()
        self._header_fmt.setForeground(QColor(COLORS["cedar_dark"]))
        self._header_fmt.setFontWeight(QFont.Weight.Bold)

        self._temp_fmt = QTextCharFormat()
        self._temp_fmt.setForeground(QColor(COLORS["accent"]))
        self._temp_fmt.setFontWeight(QFont.Weight.Bold)

        self._cmd_fmt = QTextCharFormat()
        self._cmd_fmt.setForeground(QColor(COLORS["primary"]))
        self._cmd_fmt.setFontWeight(QFont.Weight.Bold)

        self._str_fmt = QTextCharFormat()
        self._str_fmt.setForeground(QColor(COLORS["warning"]))

        self._sync_fmt = QTextCharFormat()
        self._sync_fmt.setForeground(QColor(COLORS["gold_ink"]))
        self._sync_fmt.setFontWeight(QFont.Weight.Bold)

    def highlightBlock(self, text: str) -> None:
        stripped = text.strip()
        if stripped.startswith("=== Data/Events/Temp"):
            self.setFormat(0, len(text), self._temp_fmt)
            return
        if stripped.startswith("=== Data/Events/") or stripped.startswith("Key:"):
            self.setFormat(0, len(text), self._header_fmt)
            return
        if stripped in ("beginSimultaneousCommand", "endSimultaneousCommand") or stripped.startswith("setSkipActions"):
            self.setFormat(0, len(text), self._sync_fmt)
            return
        m = re.match(r"^(\s*)([A-Za-z][A-Za-z0-9_]*)", text)
        if m:
            self.setFormat(m.start(2), m.end(2) - m.start(2), self._cmd_fmt)
        for qm in re.finditer(r'"[^"]*"', text):
            self.setFormat(qm.start(), qm.end() - qm.start(), self._str_fmt)


class RawCommandEditor(QWidget):
    """Clean raw Stardew 1.6.15 command editor with hints and hard block on attachCharacterToTempSprite."""

    changed = Signal()
    applied = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False
        self._validation_error = ""
        self.setAccessibleName("Raw Stardew command editor")
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        root.addWidget(label("Stardew 1.6.15 Hint:", "fieldLabel"))
        hint_row = QHBoxLayout()
        hint_row.setSpacing(6)
        self.hint_combo = QComboBox()
        self.hint_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.hint_combo.setMinimumContentsLength(10)
        self.hint_combo.setAccessibleName("Verified Stardew 1.6.15 command hint")
        for name, example, desc in _VERIFIED_1615_COMMANDS:
            self.hint_combo.addItem(f"{name} — {example}", (example, desc))
        install_wheel_guard(self.hint_combo)
        self.hint_combo.currentIndexChanged.connect(self._update_hint_description)
        hint_row.addWidget(self.hint_combo, 1)

        self.insert_hint_btn = button("Insert", self._insert_selected_hint)
        self.insert_hint_btn.setAccessibleName("Insert selected command template")
        hint_row.addWidget(self.insert_hint_btn)
        root.addLayout(hint_row)

        self.hint_desc_label = label("", "hint", True)
        root.addWidget(self.hint_desc_label)

        self.commands_edit = QPlainTextEdit()
        self.commands_edit.setFont(_monospace_font(12))
        self.commands_edit.setMinimumHeight(96)
        self.commands_edit.setPlaceholderText("One Stardew event command per line (e.g. playSound dwop)")
        self.commands_edit.setAccessibleName("Raw Stardew event commands")
        self.commands_edit.textChanged.connect(self._on_text_changed)
        root.addWidget(self.commands_edit)

        self.error_banner = label("", "notice", True)
        self.error_banner.setProperty("tone", "error")
        self.error_banner.setVisible(False)
        root.addWidget(self.error_banner)

        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("Optional reminder note for this step")
        self.note_edit.setAccessibleName("Optional raw command note")
        self.note_edit.textChanged.connect(self._emit_changed)
        root.addWidget(self.note_edit)

        opts_row = QHBoxLayout()
        opts_row.setSpacing(6)
        self.blocking_check = QCheckBox("Wait for command")
        self.blocking_check.setToolTip("Wait for this command to finish before moving to the next step.")
        self.blocking_check.setChecked(True)
        self.blocking_check.toggled.connect(self._emit_changed)
        opts_row.addWidget(self.blocking_check)
        opts_row.addStretch()

        self.apply_btn = button("Apply Commands", self._on_apply, "primary")
        self.apply_btn.setAccessibleName("Apply raw Stardew commands")
        opts_row.addWidget(self.apply_btn)
        root.addLayout(opts_row)

        self._update_hint_description()
        self._revalidate()

    def load_raw_command(self, cmd: RawCommand) -> None:
        self._loading = True
        try:
            self.commands_edit.setPlainText("\n".join(cmd.commands))
            self.note_edit.setText(cmd.note)
            self.blocking_check.setChecked(bool(cmd.blocking))
        finally:
            self._loading = False
        self._revalidate()

    def set_commands(self, commands: list[str] | tuple[str, ...]) -> None:
        self.commands_edit.setPlainText("\n".join(commands))

    def parsed_commands(self) -> tuple[str, ...]:
        out: list[str] = []
        for raw_line in self.commands_edit.toPlainText().splitlines():
            for piece in raw_line.split("/"):
                cleaned = piece.strip()
                if cleaned:
                    out.append(cleaned)
        return tuple(out)

    def is_valid(self) -> bool:
        return not bool(self._validation_error)

    def validation_error(self) -> str:
        return self._validation_error

    def build_raw_command(self, cmd_id: str = "") -> RawCommand:
        if not self.is_valid():
            raise ValueError(self._validation_error)
        return RawCommand(
            id=cmd_id or str(uuid.uuid4()),
            blocking=self.blocking_check.isChecked(),
            commands=self.parsed_commands(),
            note=self.note_edit.text().strip(),
        )

    def _update_hint_description(self) -> None:
        data = self.hint_combo.currentData()
        if data:
            self.hint_desc_label.setText(data[1])

    def _insert_selected_hint(self) -> None:
        data = self.hint_combo.currentData()
        if not data:
            return
        example = data[0]
        cur = self.commands_edit.toPlainText().rstrip()
        new_text = f"{cur}\n{example}" if cur else example
        self.commands_edit.setPlainText(new_text)

    def _revalidate(self) -> None:
        cmds = self.parsed_commands()
        error = ""
        for cmd in cmds:
            if _ATTACH_TEMP_SPRITE_RE.search(cmd):
                error = (
                    "Blocked: attachCharacterToTempSprite permanently hangs Stardew Valley 1.6.15 "
                    "(infinite engine loop). Use a Creature / Vehicle / Cameo or synced walk instead."
                )
                break
        self._validation_error = error
        self.error_banner.setText(error)
        self.error_banner.setVisible(bool(error))
        self.apply_btn.setEnabled(not bool(error))

    def _on_text_changed(self) -> None:
        self._revalidate()
        self._emit_changed()

    def _emit_changed(self, *_args) -> None:
        if not self._loading:
            self.changed.emit()

    def _on_apply(self) -> None:
        if not self.is_valid():
            return
        self.applied.emit(self.build_raw_command())


class ScriptDrawer(QWidget):
    """Collapsible drawer displaying live compiled 1.6.15 Stardew scripts and Content Patcher JSON."""

    toggled = Signal(bool)
    stepLineClicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._expanded = False
        self._command_lines: list[str] = []
        self._step_line_map: dict[tuple[int, int], list[int]] = {}
        self.setAccessibleName("Stardew script and Content Patcher patches drawer")
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.toggle_btn = QToolButton()
        self.toggle_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle_btn.setIcon(event_icon("code", 14))
        self.toggle_btn.setIconSize(QSize(14, 14))
        self.toggle_btn.setText("Stardew Script && Content Patcher Patches ▸")
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.setChecked(False)
        self.toggle_btn.setObjectName("painterToggle")
        self.toggle_btn.setAccessibleName("Toggle Stardew Script and Content Patcher Patches drawer")
        self.toggle_btn.toggled.connect(self.set_expanded)
        bar.addWidget(self.toggle_btn)

        self.summary_badge = label("", "badge")
        self.summary_badge.setVisible(False)
        bar.addWidget(self.summary_badge)
        bar.addStretch()

        self.copy_btn = button("Copy Active Tab", self._copy_active)
        self.copy_btn.setIcon(event_icon("copy", 13))
        self.copy_btn.setIconSize(QSize(13, 13))
        self.copy_btn.setVisible(False)
        bar.addWidget(self.copy_btn)
        root.addLayout(bar)

        self.body_frame = QFrame()
        self.body_frame.setObjectName("panel")
        self.body_frame.setVisible(False)
        bl = QVBoxLayout(self.body_frame)
        bl.setContentsMargins(8, 6, 8, 8)
        bl.setSpacing(6)

        self.tabs = QTabWidget()
        self.tabs.setAccessibleName("Compiled output views")

        self.script_view = QPlainTextEdit()
        self.script_view.setReadOnly(True)
        self.script_view.setFont(_monospace_font(12))
        self.script_view.setMinimumHeight(160)
        self.script_view.setAccessibleName("Compiled Stardew 1.6.15 event script")
        self._highlighter = _StardewScriptHighlighter(self.script_view.document())
        self.script_view.cursorPositionChanged.connect(self._on_cursor_moved)
        self.tabs.addTab(self.script_view, "Compiled Event Script")

        self.patches_view = QPlainTextEdit()
        self.patches_view.setReadOnly(True)
        self.patches_view.setFont(_monospace_font(12))
        self.patches_view.setMinimumHeight(160)
        self.patches_view.setAccessibleName("Generated Content Patcher JSON patches")
        self.tabs.addTab(self.patches_view, "Content Patcher Patches")

        bl.addWidget(self.tabs, 1)
        root.addWidget(self.body_frame)

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        self.toggle_btn.blockSignals(True)
        self.toggle_btn.setChecked(self._expanded)
        self.toggle_btn.blockSignals(False)
        arrow = "▾" if self._expanded else "▸"
        self.toggle_btn.setText(f"Stardew Script && Content Patcher Patches {arrow}")
        self.body_frame.setVisible(self._expanded)
        self.copy_btn.setVisible(self._expanded)
        self.toggled.emit(self._expanded)

    def compiled_script_text(self) -> str:
        return self.script_view.toPlainText()

    def patches_json_text(self) -> str:
        return self.patches_view.toPlainText()

    def update_event(
        self,
        event: StoryEvent | dict[str, Any],
        assets: EventAssetPack | dict[str, Any] | None = None,
        *,
        character: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        project_root: str | Path | None = None,
    ) -> None:
        ev = parse_event(event, world=world, character=character)
        pack = parse_event_assets(assets)
        char = character or {"id": ev.id, "internal_name": "NPC", "events": [ev]}
        try:
            compiled = compile_event(ev, pack, character=char, world=world)
        except Exception as exc:
            self.script_view.setPlainText(f"Could not compile event preview: {exc}")
            self.patches_view.setPlainText("{}")
            self.summary_badge.setVisible(False)
            return

        lines: list[str] = []
        loc_order = sorted(
            compiled.entries_by_location.keys(),
            key=lambda loc: (0 if loc == compiled.trigger_location else (1 if loc == "Temp" else 2), loc),
        )
        for loc in loc_order:
            entries = compiled.entries_by_location[loc]
            lines.append(f"=== Data/Events/{loc} ===")
            for key, script in entries.items():
                lines.append(f"Key: {key}")
                for cmd in script.split("/"):
                    lines.append(f"  {cmd}")
                lines.append("")
        self._command_lines = lines
        self.script_view.setPlainText("\n".join(lines).rstrip())
        self._index_step_lines(ev)

        preview_ev = replace(ev, status="ready")
        preview_char = {**char, "events": [preview_ev]}
        try:
            pack_out = compile_event_pack(preview_char, pack, world=world, project_root=project_root)
            ordered_patches = [
                *pack_out.pre_story_patches,
                *pack_out.asset_load_patches,
                *pack_out.event_patches,
            ]
            payload = {"Format": "2.0.0", "Changes": ordered_patches}
            self.patches_view.setPlainText(json.dumps(payload, indent=2, ensure_ascii=False))
            has_temp = "Temp" in compiled.entries_by_location
            badge_parts = [f"{len(ordered_patches)} patch(es)"]
            if has_temp:
                badge_parts.append("includes Data/Events/Temp")
            self.summary_badge.setText(" · ".join(badge_parts))
            self.summary_badge.setVisible(True)
        except Exception as exc:
            self.patches_view.setPlainText(json.dumps({"error": str(exc)}, indent=2))
            self.summary_badge.setVisible(False)

    def highlight_step(self, step_index: int, scene_index: int = 0, beat: Beat | None = None) -> list[int]:
        """Highlight the compiled script line(s) matching the selected Step."""
        matched = list(self._step_line_map.get((scene_index, step_index), ()))
        if not matched and beat is not None:
            matched = self._find_lines_for_beat(beat)
        selections: list[QTextEdit.ExtraSelection] = []
        doc = self.script_view.document()
        for line_no in matched:
            block = doc.findBlockByNumber(line_no)
            if not block.isValid():
                continue
            sel = QTextEdit.ExtraSelection()
            sel.format.setBackground(QColor(COLORS["gold_soft"]))
            sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            sel.cursor = QTextCursor(block)
            sel.cursor.clearSelection()
            selections.append(sel)
        self.script_view.setExtraSelections(selections)
        if matched:
            block = doc.findBlockByNumber(matched[0])
            if block.isValid():
                self.script_view.setTextCursor(QTextCursor(block))
                self.script_view.centerCursor()
        return matched

    def _find_lines_for_beat(self, beat: Beat, *, start_from: int = 0) -> list[int]:
        needle: str | None = None
        if isinstance(beat.anchor, DialogueAnchor) and beat.anchor.text.strip():
            needle = beat.anchor.text.strip()[:28]
        elif isinstance(beat.anchor, PauseAnchor):
            needle = f"pause {beat.anchor.duration_ms}"
        elif isinstance(beat.anchor, RawCommand) and beat.anchor.commands:
            needle = beat.anchor.commands[0][:28]
        if needle:
            for idx in range(start_from, len(self._command_lines)):
                if needle in self._command_lines[idx]:
                    return [idx]
        return []

    def _index_step_lines(self, ev: StoryEvent) -> None:
        self._step_line_map.clear()
        cursor = 0
        for s_idx, cut in enumerate(ev.scenes):
            for b_idx, beat in enumerate(cut.beats):
                found = self._find_lines_for_beat(beat, start_from=cursor)
                if found:
                    self._step_line_map[(s_idx, b_idx)] = found
                    cursor = found[-1] + 1

    def _on_cursor_moved(self) -> None:
        line_no = self.script_view.textCursor().blockNumber()
        for (_s_idx, b_idx), line_list in self._step_line_map.items():
            if line_no in line_list:
                self.stepLineClicked.emit(b_idx)
                return

    def _copy_active(self) -> None:
        text = self.compiled_script_text() if self.tabs.currentIndex() == 0 else self.patches_json_text()
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self.copy_btn.setText("Copied!")


class ScriptInspectorDialog(QDialog):
    """Spacious 760x540 dialog wrapper around an always-expanded ScriptDrawer."""

    stepLineClicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Stardew Script & Content Patcher Patches — MEETC#TE")
        self.setMinimumSize(620, 420)
        self.resize(760, 540)
        self.setAccessibleName("Stardew script and Content Patcher patches inspector")

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(8)
        icon_lbl = label("", None)
        icon_lbl.setFixedSize(16, 16)
        icon_lbl.setPixmap(event_icon_pixmap("code", 16))
        header.addWidget(icon_lbl)
        self.heading_label = label("Stardew Script & Content Patcher Patches", "sectionTitle")
        header.addWidget(self.heading_label, 1)
        root.addLayout(header)

        self.drawer = ScriptDrawer(self)
        self.drawer.set_expanded(True)
        self.drawer.toggle_btn.setVisible(False)
        self.drawer.stepLineClicked.connect(self.stepLineClicked.emit)
        root.addWidget(self.drawer, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        self.close_btn = button("Close", self.accept)
        self.close_btn.setAccessibleName("Close script inspector dialog")
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

    def update_event(
        self,
        event: StoryEvent | dict[str, Any],
        assets: EventAssetPack | dict[str, Any] | None = None,
        *,
        character: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        project_root: str | Path | None = None,
    ) -> None:
        self.drawer.update_event(
            event,
            assets,
            character=character,
            world=world,
            project_root=project_root,
        )

    def highlight_step(self, step_index: int, scene_index: int = 0, beat: Beat | None = None) -> list[int]:
        return self.drawer.highlight_step(step_index, scene_index=scene_index, beat=beat)
