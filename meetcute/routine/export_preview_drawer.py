"""Read-only Live Export Preview drawer/dialog for Stardew Valley 1.6 routine output."""
from __future__ import annotations

from collections.abc import Callable, Mapping
import json
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QPlainTextEdit,
    QScrollArea,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import EventAssetPack
from meetcute_core.routine import RoutinePack
from meetcute_core.routine_compiler import CompiledRoutine, compile_routine_pack
from meetcute_core.routine_sim import validate_routine_pack
from meetcute_core.story import exported_mod_id, exported_npc_id
from ..widgets import button, label


def _pretty_json(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _set_tone(widget: QWidget, tone: str) -> None:
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class ExportPreviewDrawer(QDialog):
    """Tabbed read-only inspector for compiled schedule, animations, festival patches, and checks."""

    issueFocused = Signal(str)

    def __init__(
        self,
        character: Mapping[str, Any],
        pack: RoutinePack,
        *,
        event_assets: EventAssetPack | None = None,
        appearances: Mapping[str, Any] | None = None,
        outfit_frame_counts: Mapping[str, int] | None = None,
        issues: list[dict[str, str]] | None = None,
        on_focus_issue: Callable[[str], None] | None = None,
        initial_tab: int = 0,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._character = dict(character) if isinstance(character, Mapping) else {}
        self._pack = pack
        self._assets = event_assets
        self._appearances = appearances
        self._outfit_frame_counts = outfit_frame_counts
        self._on_focus_issue = on_focus_issue
        self._compiled: CompiledRoutine | None = None
        self._issues: list[dict[str, str]] = list(issues) if issues is not None else []

        self.setWindowTitle("Export Preview — Stardew Valley 1.6 Content Patcher")
        self.setMinimumSize(640, 480)
        self.resize(780, 580)
        self.setAccessibleName("Routine export preview dialog")
        self._build_ui()
        self.refresh_preview(
            self._character,
            self._pack,
            event_assets=self._assets,
            appearances=self._appearances,
            outfit_frame_counts=self._outfit_frame_counts,
            issues=issues,
        )
        if 0 <= initial_tab < self.tabs.count():
            self.tabs.setCurrentIndex(initial_tab)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.summary_label = label("Live Stardew Valley 1.6 Content Patcher 2.4+ preview", "sectionTitle")
        head.addWidget(self.summary_label, 1)
        self.status_badge = label("Ready", "badge")
        head.addWidget(self.status_badge)
        root.addLayout(head)

        self.tabs = QTabWidget()
        self.tabs.setAccessibleName("Compiled routine export tabs")
        root.addWidget(self.tabs, 1)

        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        mono.setPointSize(max(10, mono.pointSize()))

        self.schedule_view = QPlainTextEdit()
        self.schedule_view.setReadOnly(True)
        self.schedule_view.setFont(mono)
        self.schedule_view.setAccessibleName("Compiled assets schedule JSON")
        self.tabs.addTab(self.schedule_view, "assets/schedule.json")

        self.anim_view = QPlainTextEdit()
        self.anim_view.setReadOnly(True)
        self.anim_view.setFont(mono)
        self.anim_view.setAccessibleName("Compiled Data animationDescriptions JSON")
        self.tabs.addTab(self.anim_view, "Data/animationDescriptions")

        self.patches_view = QPlainTextEdit()
        self.patches_view.setReadOnly(True)
        self.patches_view.setFont(mono)
        self.patches_view.setAccessibleName("Compiled Content Patcher festival and special patches JSON")
        self.tabs.addTab(self.patches_view, "Data/Festivals/* && Patches")

        self.checks_scroll = QScrollArea()
        self.checks_scroll.setWidgetResizable(True)
        self.checks_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.checks_host = QWidget()
        self.checks_layout = QVBoxLayout(self.checks_host)
        self.checks_layout.setContentsMargins(6, 6, 6, 6)
        self.checks_layout.setSpacing(6)
        self.checks_scroll.setWidget(self.checks_host)
        self.tabs.addTab(self.checks_scroll, "Checks (0)")

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.meta_hint = label("", "muted")
        footer.addWidget(self.meta_hint, 1)
        self.copy_btn = button("Copy Tab JSON", self._copy_active_tab, "quiet")
        footer.addWidget(self.copy_btn)
        close_btn = button("Close", self.accept, "primary")
        close_btn.setDefault(True)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def compiled_routine(self) -> CompiledRoutine | None:
        return self._compiled

    def refresh_preview(
        self,
        character: Mapping[str, Any],
        pack: RoutinePack,
        *,
        event_assets: EventAssetPack | None = None,
        appearances: Mapping[str, Any] | None = None,
        outfit_frame_counts: Mapping[str, int] | None = None,
        issues: list[dict[str, str]] | None = None,
    ) -> None:
        self._character = dict(character) if isinstance(character, Mapping) else {}
        self._pack = pack
        self._assets = event_assets
        self._appearances = appearances
        self._outfit_frame_counts = outfit_frame_counts

        npc_id = exported_npc_id(self._character) if self._character else "CustomNPC"
        mod_id = exported_mod_id(self._character) if self._character else "MeetCute.CustomNPC"
        compiled = compile_routine_pack(
            self._character,
            pack,
            npc_id=npc_id,
            mod_id=mod_id,
            event_assets=event_assets,
            appearances=appearances,
        )
        self._compiled = compiled

        if issues is None:
            computed_issues = validate_routine_pack(
                pack,
                character=self._character,
                event_assets=event_assets,
                outfit_frame_counts=outfit_frame_counts,
            )
        else:
            computed_issues = list(issues)
        for cw in compiled.warnings:
            computed_issues.append({"level": "warning", "field": "routine", "message": cw})
        self._issues = computed_issues

        sched_sections = [
            f"// assets/schedule.json  ({len(compiled.schedule_entries)} entries)",
            _pretty_json(compiled.schedule_entries),
        ]
        if compiled.schedule_strings:
            sched_sections.append(f"\n// assets/schedule_dialogue.json  ({len(compiled.schedule_strings)} localized lines)")
            sched_sections.append(_pretty_json(compiled.schedule_strings))
        self.schedule_view.setPlainText("\n".join(sched_sections))

        anim_sections = [
            f"// Data/animationDescriptions  ({len(compiled.animation_descriptions)} entries)",
            _pretty_json(compiled.animation_descriptions),
        ]
        if compiled.animation_strings:
            anim_sections.append(f"\n// Strings/animationDescriptions  ({len(compiled.animation_strings)} strings)")
            anim_sections.append(_pretty_json(compiled.animation_strings))
        self.anim_view.setPlainText("\n".join(anim_sections))

        patch_payload: dict[str, Any] = {"Patches": compiled.patches}
        if compiled.npc_fields:
            patch_payload["Data/Characters_Fields"] = compiled.npc_fields
        if compiled.dialogue_entries:
            patch_payload[f"Characters/Dialogue/{npc_id}"] = compiled.dialogue_entries
        self.patches_view.setPlainText(_pretty_json(patch_payload))

        self._rebuild_checks()

        errors = sum(1 for item in self._issues if item.get("level") == "error")
        warnings = sum(1 for item in self._issues if item.get("level") == "warning")
        self.tabs.setTabText(3, f"Checks ({len(self._issues)})")
        if errors:
            self.status_badge.setText(f"{errors} error{'s' if errors != 1 else ''}")
            _set_tone(self.status_badge, "error")
        elif warnings:
            self.status_badge.setText(f"{warnings} warning{'s' if warnings != 1 else ''}")
            _set_tone(self.status_badge, "warning")
        else:
            self.status_badge.setText("Ready")
            _set_tone(self.status_badge, "success")

        self.meta_hint.setText(
            f"NPC ID: {npc_id} · {len(compiled.schedule_entries)} schedule keys · "
            f"{len(compiled.animation_descriptions)} animations · {len(compiled.patches)} CP patches"
        )

    def _rebuild_checks(self) -> None:
        while self.checks_layout.count():
            item = self.checks_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        if not self._issues:
            ok = label("All Stardew Valley 1.6 routine, animation, and festival checks passed!", "notice", True)
            _set_tone(ok, "success")
            self.checks_layout.addWidget(ok)
            self.checks_layout.addStretch(1)
            return

        for issue in self._issues:
            lvl = str(issue.get("level") or "warning")
            field_path = str(issue.get("field") or "")
            message = str(issue.get("message") or "")

            row_card = QFrame()
            row_card.setObjectName("card")
            _set_tone(row_card, "error" if lvl == "error" else ("warning" if lvl == "warning" else "info"))
            rl = QHBoxLayout(row_card)
            rl.setContentsMargins(10, 8, 10, 8)
            rl.setSpacing(8)

            badge = label(lvl.upper(), "badge")
            _set_tone(badge, "error" if lvl == "error" else ("warning" if lvl == "warning" else "info"))
            rl.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)

            text_col = QVBoxLayout()
            text_col.setContentsMargins(0, 0, 0, 0)
            text_col.setSpacing(2)
            text_col.addWidget(label(message, wrap=True))
            if field_path:
                text_col.addWidget(label(field_path, "hint"))
            rl.addLayout(text_col, 1)

            if field_path:
                jump = QToolButton()
                jump.setText("Fix →")
                jump.setObjectName("painterToggle")
                jump.setAccessibleName(f"Jump to {field_path}")
                jump.clicked.connect(lambda _=False, fp=field_path: self._jump_to_issue(fp))
                rl.addWidget(jump, 0, Qt.AlignmentFlag.AlignTop)

            self.checks_layout.addWidget(row_card)

        self.checks_layout.addStretch(1)

    def _jump_to_issue(self, field_path: str) -> None:
        self.issueFocused.emit(field_path)
        if self._on_focus_issue is not None:
            self._on_focus_issue(field_path)
        self.accept()

    def _copy_active_tab(self) -> None:
        current = self.tabs.currentWidget()
        if isinstance(current, QPlainTextEdit):
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(current.toPlainText())
                self.meta_hint.setText("Copied JSON to clipboard.")
