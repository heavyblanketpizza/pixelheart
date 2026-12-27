"""Install the current NPC pack and keep observations from in-game testing."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import inspect
import io
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, NamedTuple
import zipfile

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QFont, QFontDatabase, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFrame, QSizePolicy, QToolButton, QWidget, QVBoxLayout, QHBoxLayout,
    QListWidget, QListWidgetItem, QPlainTextEdit, QScrollArea, QSplitter, QFileDialog, QStyle, QStyledItemDelegate,
)
from shiboken6 import isValid

from meetcute_core.exporting import EVENT_REPEATER_MIN_VERSION
from meetcute_core.hd_portraits import SCALE_UP_ID, SCALE_UP_URL, project_uses_hd_portraits, require_scale_up
from meetcute_core.installation import _compare_semver, _parse_semver, dependency_report
from meetcute_core.interior_runtime import INTERIORS_MIN_VERSION, INTERIORS_MOD_ID
from meetcute_core.playtesting import (
    playtest_cases, record_playtest, record_install, content_fingerprint,
    export_is_current, locate_smapi_latest_log,
)
from meetcute_core.smapi_log_parser import (
    ParsedSmapiLog,
    SmapiDiagnostic,
    analyze_latest_smapi_log,
    parse_smapi_log_for_mod,
)
from meetcute_core.story import StoryValidationError, exported_mod_id, exported_npc_id, story_repeat_events
from .dialogue_composer import WrapFlowLayout
from .game_connection import (
    CONTENT_PATCHER_MIN_VERSION, content_patcher_status, game_connection,
    interiors_runtime_status, open_find_game,
)
from .skin import COLORS, ui_font
from .widgets import label, button, card, prose

_NOTES_DEBOUNCE_MS = 250
_LOG_TAIL_BYTES = 2 * 1024 * 1024
_SMAPI_LINE = re.compile(r"^\[\d{2}:\d{2}:\d{2}\s+(TRACE|DEBUG|INFO|WARN|ERROR|ALERT)\s+([^\]]+)\]")
_STANDALONE_ERROR = re.compile(r"^(?:ERROR\b|Unhandled exception\b)", re.IGNORECASE)
_INTERIORS_IDS = {INTERIORS_MOD_ID.casefold(), "meetcute.interiors"}
_CP_ID = "pathoschild.contentpatcher"
_EVENT_REPEATER_ID = "misscoriel.eventrepeater"
_EVENT_REPEATER_MIN_SEMVER = _parse_semver(EVENT_REPEATER_MIN_VERSION)


def _needs_event_repeater(document: dict) -> bool:
    character = document.get("character", {})
    world = document.get("world", {})
    characters = [character] if isinstance(character, dict) else []
    for entry in world.get("characters", []):
        if isinstance(entry, dict) and isinstance(entry.get("character"), dict):
            characters.append(entry["character"])
    event_assets = document.get("event_assets")
    for person in characters:
        try:
            if story_repeat_events(person, event_assets=event_assets):
                return True
        except (ValueError, StoryValidationError):
            if any(
                isinstance(event, dict)
                and (
                    (
                        event.get("schema_version") == 2
                        and event.get("status") == "ready"
                        and isinstance(event.get("trigger"), dict)
                        and event["trigger"].get("repeat", "once") == "daily"
                    )
                    or (
                        isinstance(event.get("story"), dict)
                        and event["story"].get("stage") == "ready"
                        and event["story"].get("repeat", "once") == "daily"
                    )
                )
                for event in person.get("events", [])
            ):
                return True
    return False


def _proactive_manifest_dependencies(document: dict, project_file=None) -> list[dict]:
    world = document.get("world", {})
    deps = []
    by_id = {}
    for entry in world.get("dependencies", []):
        if not isinstance(entry, dict) or not entry.get("required", True):
            continue
        dep_id = str(entry.get("id", "")).strip()
        if not dep_id:
            continue
        minimum = str(entry.get("minimum_version", "")).strip()
        folded = dep_id.casefold()
        if folded in by_id:
            existing = by_id[folded]
            cur_v = _parse_semver(existing.get("MinimumVersion", ""))
            new_v = _parse_semver(minimum)
            if new_v is not None and (cur_v is None or _compare_semver(cur_v, new_v) < 0):
                existing["MinimumVersion"] = minimum
            elif not existing.get("MinimumVersion") and minimum:
                existing["MinimumVersion"] = minimum
        else:
            record = {"UniqueID": dep_id, "MinimumVersion": minimum, "IsRequired": True}
            by_id[folded] = record
            deps.append(record)
    if _needs_event_repeater(document):
        existing = by_id.get(_EVENT_REPEATER_ID)
        if existing is not None:
            cur_v = _parse_semver(existing.get("MinimumVersion", ""))
            if cur_v is None or (_EVENT_REPEATER_MIN_SEMVER is not None and _compare_semver(cur_v, _EVENT_REPEATER_MIN_SEMVER) < 0):
                existing["MinimumVersion"] = EVENT_REPEATER_MIN_VERSION
        else:
            record = {
                "UniqueID": _EVENT_REPEATER_ID,
                "MinimumVersion": EVENT_REPEATER_MIN_VERSION,
                "IsRequired": True,
            }
            by_id[_EVENT_REPEATER_ID] = record
            deps.append(record)
    if project_uses_hd_portraits(document, project_file):
        require_scale_up(deps)
    return deps


def _format_dependency_row(row: dict) -> tuple[str, str]:
    dep_id = str(row.get("id", ""))
    display = f"Event Repeater ({dep_id})" if dep_id.casefold() == _EVENT_REPEATER_ID else dep_id
    if dep_id.casefold() == SCALE_UP_ID.casefold():
        display = f"Scale Up Unofficial ({dep_id}) · HD portraits"
    status = row.get("status", "review")
    version = row.get("version", "")
    minimum = row.get("minimum_version", "")
    if status == "found":
        return ("ok", f"{display} · {version}" if version else f"{display} · Found")
    if status == "missing":
        suffix = f" {minimum}+" if minimum else ""
        return ("missing", f"{display} · Install{suffix}")
    if status == "old":
        return ("old", f"{display} · {version} (update to {minimum}+)")
    suffix = f" ({version})" if version else ""
    return ("review", f"{display} · Check version / duplicates{suffix}")


_MONOSPACE_CANDIDATES = (
    "Menlo", "SF Mono", "Monaco", "Consolas", "Cascadia Mono",
    "DejaVu Sans Mono", "Liberation Mono", "Courier New",
)


def _monospace_family() -> str:
    installed = {name.casefold(): name for name in QFontDatabase.families()}
    fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family().strip()
    if fixed and fixed.casefold() != "monospace" and fixed.casefold() in installed:
        return installed[fixed.casefold()]
    for candidate in _MONOSPACE_CANDIDATES:
        found = installed.get(candidate.casefold())
        if found:
            return found
    return ""


def default_mods_folder():
    install = game_connection().install()
    return str(install.mods) if install is not None else ""


def default_smapi_log_dir() -> str:
    if sys.platform == "win32" or os.name == "nt":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        candidate = base / "StardewValley" / "ErrorLogs"
    else:
        candidate = Path.home() / ".config" / "StardewValley" / "ErrorLogs"
    return str(candidate) if candidate.is_dir() else ""


def read_log_tail(path: str | Path, max_bytes: int = _LOG_TAIL_BYTES) -> str:
    """Read the last ``max_bytes`` of a log file without cutting into a line."""
    with Path(path).open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        if size > max_bytes:
            stream.seek(size - max_bytes)
            chunk = stream.read(max_bytes)
            newline = chunk.find(b"\n")
            if newline >= 0:
                chunk = chunk[newline + 1:]
        else:
            stream.seek(0)
            chunk = stream.read()
    return chunk.decode("utf-8", errors="replace")


def filter_smapi_log(text: str, character: dict, *, limit: int = 200) -> list[str]:
    """Keep lines about this character's pack and SMAPI ERROR entries (with stack traces)."""
    internal = str(character.get("internal_name", "")).strip()
    substrings = ["meetcute", "meetc#te", "pixelheart"]
    if internal:
        substrings.extend([
            exported_mod_id(character).casefold(),
            exported_npc_id(character).casefold(),
            f"[cp] {internal}".casefold(),
        ])
    name_pattern = (
        re.compile(rf"(?<![A-Za-z0-9]){re.escape(internal)}(?![A-Za-z0-9])", re.IGNORECASE)
        if internal else None
    )

    def mentions_pack(line: str) -> bool:
        folded = line.casefold()
        if any(term in folded for term in substrings):
            return True
        return bool(name_pattern and name_pattern.search(line))

    matches = []
    in_followed_block = False
    for line in text.splitlines():
        header = _SMAPI_LINE.match(line)
        if header is not None:
            level = header.group(1)
            is_pack = mentions_pack(line)
            if level == "ERROR":
                matches.append(line)
                in_followed_block = True
            elif is_pack:
                matches.append(line)
                in_followed_block = level in ("WARN", "ALERT")
            else:
                in_followed_block = False
        else:
            if in_followed_block:
                matches.append(line)
            elif mentions_pack(line) or _STANDALONE_ERROR.match(line.lstrip()):
                matches.append(line)
                in_followed_block = bool(_STANDALONE_ERROR.match(line.lstrip()))
    return matches[-limit:]


def _read_archive_manifest(payload: bytes, internal_name: str = "", installed_folder: str = "") -> dict:
    candidates = []
    if installed_folder:
        candidates.append(f"{installed_folder}/manifest.json")
    stripped = str(internal_name or "").strip()
    if stripped:
        candidates.append(f"[CP] {stripped}/manifest.json")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        for candidate in candidates:
            try:
                return json.loads(archive.read(candidate))
            except KeyError:
                continue
        fallback = next(
            (name for name in archive.namelist()
             if name.count("/") == 1 and name.casefold().endswith("/manifest.json")),
            None,
        )
        if fallback is None:
            raise ValueError("The exported archive is missing its manifest.json.")
        return json.loads(archive.read(fallback))


def _find_renamed_install_folders(document: dict, mods_dir: str | Path | None = None) -> list[Path]:
    character = document.get("character", {})
    internal = str(character.get("internal_name", "")).strip()
    if not internal:
        return []
    expected_name = f"[CP] {internal}"
    expected_folded = expected_name.casefold()
    creator = document.get("creator", {})
    candidates = []
    seen = set()

    def consider(folder: Path):
        try:
            if not folder.is_dir() or folder.is_symlink():
                return
            resolved = folder.resolve()
        except OSError:
            return
        if resolved in seen or not folder.name.startswith("[CP] "):
            return
        if folder.name.casefold() == expected_folded:
            return
        seen.add(resolved)
        candidates.append(folder)

    history_entries = list(creator.get("installations", []))
    last_install = creator.get("last_install")
    if isinstance(last_install, dict):
        history_entries.append(last_install)
    search_roots = []
    for entry in history_entries:
        raw = entry.get("path", "") if isinstance(entry, dict) else ""
        if raw:
            folder = Path(raw)
            consider(folder)
            if folder.parent.is_dir():
                search_roots.append(folder.parent)

    if mods_dir:
        mods_path = Path(mods_dir)
        if mods_path.is_dir():
            search_roots.append(mods_path)

    char_id = str(character.get("id", "")).strip()
    if char_id:
        suffix = "_" + hashlib.sha256(char_id.encode()).hexdigest()[:10]
        visited_roots = set()
        for root in search_roots:
            try:
                resolved_root = root.resolve()
            except OSError:
                continue
            if resolved_root in visited_roots:
                continue
            visited_roots.add(resolved_root)
            try:
                children = list(root.iterdir())
            except OSError:
                continue
            for child in children:
                if not child.name.startswith("[CP] ") or child.name.casefold() == expected_folded:
                    continue
                if not child.is_dir() or child.is_symlink():
                    continue
                for marker_name in (".meetcute-install.json", ".pixelheart-install.json"):
                    marker_path = child / marker_name
                    if not marker_path.is_file() or marker_path.is_symlink():
                        continue
                    try:
                        marker = json.loads(marker_path.read_text(encoding="utf-8", errors="replace"))
                    except (OSError, ValueError):
                        continue
                    mod_id = marker.get("mod_id", "") if isinstance(marker, dict) else ""
                    if isinstance(mod_id, str) and mod_id.endswith(suffix):
                        consider(child)
                        break

    return candidates


def _supports_keyword(func, name: str) -> bool:
    try:
        params = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


def _set_tone(widget, tone: str):
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)


def _set_style_name(widget, name: str):
    if widget.objectName() != name:
        widget.setObjectName(name)
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)


class _CasePresentation(NamedTuple):
    label: str
    color: str
    tone: str


def _case_presentation(case: dict) -> _CasePresentation:
    if case.get("stale"):
        return _CasePresentation("Out of date", COLORS["warning"], "warning")
    status = case.get("status", "untested")
    if status == "passed":
        return _CasePresentation("Passed", COLORS["success"], "success")
    if status == "failed":
        return _CasePresentation("Needs fix", COLORS["danger"], "error")
    return _CasePresentation("Not tested", COLORS["muted"], "info")


def _parse_playtest_item_text(text: str) -> tuple[str, str]:
    if " · " in text:
        status, title = text.split(" · ", 1)
        return status.strip(), title.strip()
    return "", text.strip()


def _status_pill_palette(status: str) -> tuple[str, str, str, str]:
    if status == "Passed":
        return COLORS["success_soft"], COLORS["success_rule"], COLORS["success"], "check"
    if status == "Needs fix":
        return COLORS["danger_soft"], COLORS["danger_rule"], COLORS["danger"], "dot"
    if status == "Out of date":
        return COLORS["warning_soft"], COLORS["warning_rule"], COLORS["warning"], "amber_dot"
    return COLORS["highlight"], COLORS["rule"], COLORS["muted"], "ring"


class PlaytestCheckDelegate(QStyledItemDelegate):

    def sizeHint(self, option, index) -> QSize:
        title_h = QFontMetrics(ui_font(13)).height()
        badge_h = QFontMetrics(ui_font(11, semibold=True)).height()
        height = max(40, title_h + 20, badge_h + 22)
        width = option.rect.width() if option.rect.width() > 0 else 260
        return QSize(width, height)

    def paint(self, painter: QPainter, option, index) -> None:
        raw = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        status, title = _parse_playtest_item_text(raw)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        card_rect = QRectF(option.rect).adjusted(2.5, 2.5, -2.5, -2.5)
        bg = COLORS["selected"] if selected else COLORS["hover"] if hovered else COLORS["paper"]
        border = COLORS["gold_rule"] if (selected or hovered) else COLORS["rule"]
        painter.setBrush(QColor(bg))
        painter.setPen(QPen(QColor(border), 1.5 if selected else 1.0))
        painter.drawRoundedRect(card_rect, 5.0, 5.0)

        inner = card_rect.adjusted(8.0, 4.0, -9.0, -4.0)
        title_left = inner.left()

        if status:
            pill_bg, pill_border, pill_ink, glyph = _status_pill_palette(status)
            badge_font = ui_font(11, semibold=True)
            badge_metrics = QFontMetrics(badge_font)
            pill_h = min(inner.height(), max(20.0, badge_metrics.height() + 6.0))
            pill_w = min(inner.width() * 0.48, badge_metrics.horizontalAdvance(status) + 29.0)
            pill_rect = QRectF(inner.left(), inner.center().y() - pill_h / 2.0, pill_w, pill_h)

            painter.setBrush(QColor(pill_bg))
            painter.setPen(QPen(QColor(pill_border), 1.0))
            painter.drawRoundedRect(pill_rect, pill_h / 2.0, pill_h / 2.0)

            cx, cy = pill_rect.left() + 9.5, pill_rect.center().y()
            if glyph == "check":
                check_pen = QPen(
                    QColor(pill_ink),
                    1.6,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
                painter.setPen(check_pen)
                painter.drawLine(QPointF(cx - 2.8, cy + 0.2), QPointF(cx - 0.6, cy + 2.4))
                painter.drawLine(QPointF(cx - 0.6, cy + 2.4), QPointF(cx + 3.0, cy - 2.2))
            elif glyph == "dot":
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(pill_ink))
                painter.drawEllipse(QPointF(cx, cy), 2.7, 2.7)
            elif glyph == "amber_dot":
                painter.setPen(QPen(QColor(pill_ink), 1.0))
                painter.setBrush(QColor(COLORS["gold"]))
                painter.drawEllipse(QPointF(cx, cy), 2.7, 2.7)
            else:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(pill_ink), 1.3))
                painter.drawEllipse(QPointF(cx, cy), 2.4, 2.4)

            painter.setFont(badge_font)
            painter.setPen(QColor(pill_ink))
            pill_text_rect = QRectF(
                pill_rect.left() + 17.5,
                pill_rect.top(),
                max(1.0, pill_rect.width() - 24.0),
                pill_rect.height(),
            )
            elided_status = badge_metrics.elidedText(
                status,
                Qt.TextElideMode.ElideRight,
                max(1, int(pill_text_rect.width())),
            )
            painter.drawText(pill_text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_status)
            title_left = pill_rect.right() + 9.0

        title_font = ui_font(13, semibold=selected)
        title_metrics = QFontMetrics(title_font)
        title_rect = QRectF(title_left, inner.top(), max(1.0, inner.right() - title_left), inner.height())
        painter.setFont(title_font)
        painter.setPen(QColor(COLORS["text"]))
        elided_title = title_metrics.elidedText(
            title,
            Qt.TextElideMode.ElideRight,
            max(1, int(title_rect.width())),
        )
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_title)
        painter.restore()


_SMAPI_CATEGORY_TITLES: dict[str, str] = {
    "event": "Heart events",
    "schedule": "Daily routine",
    "festival": "Festivals",
    "dialogue": "Conversations",
    "movie": "Movies",
    "gifts": "Gifts",
    "item": "Signature items",
    "mail": "Mailbox",
    "quest": "Quests",
    "social": "Social circle",
    "artwork": "Portraits & sprites",
    "home": "Home",
    "json": "Pack JSON",
    "content_patcher": "Content Patcher",
    "asset": "Mod assets",
    "smapi": "SMAPI",
}


def _smapi_category_caption(diagnostic: SmapiDiagnostic) -> str:
    base = _SMAPI_CATEGORY_TITLES.get(diagnostic.category, "SMAPI")
    patch = (diagnostic.patch_name or "").strip()
    if patch:
        if len(patch) > 48:
            patch = patch[:47].rstrip() + "\u2026"
        return f"{base} · {patch}"
    target = (diagnostic.target_asset or "").strip()
    if target and target.casefold() != base.casefold():
        return f"{base} · {target}"
    return base


def _format_log_age(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return path.name
    now = datetime.now(timezone.utc).timestamp()
    delta = max(0, int(now - mtime))
    if delta < 60:
        age = "just now"
    elif delta < 3600:
        mins = delta // 60
        age = f"{mins} min ago"
    elif delta < 86400:
        hrs = delta // 3600
        age = f"{hrs} hr ago"
    else:
        age = datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%d")
    return f"{path.name} · {age}"


class SmapiDiagnosticCard(QFrame):
    """Warm diagnostic card for one parsed SMAPI error or warning with optional studio jump."""

    def __init__(self, diagnostic: SmapiDiagnostic, on_jump, parent: QWidget | None = None):
        super().__init__(parent)
        self.diagnostic = diagnostic
        self._on_jump = on_jump
        self.setObjectName("smapiDiagnosticCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.setMinimumWidth(0)

        severity = diagnostic.severity
        if severity == "error":
            accent = COLORS["danger"]
            border = COLORS["danger_rule"]
            bg = COLORS["paper"]
            sev_label, tone = "Error", "error"
        elif severity == "warning":
            accent = COLORS["gold"]
            border = COLORS["warning_rule"]
            bg = COLORS["paper"]
            sev_label, tone = "Warning", "warning"
        else:
            accent = COLORS["cedar_button"]
            border = COLORS["rule"]
            bg = COLORS["paper"]
            sev_label, tone = "Note", "info"

        self.setStyleSheet(
            f"QFrame#smapiDiagnosticCard {{ border-image: none; background: {bg}; "
            f"border: 1px solid {border}; border-left: 4px solid {accent}; border-radius: 5px; }}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)

        self.severity_badge = label(sev_label, "badge")
        _set_tone(self.severity_badge, tone)
        header.addWidget(self.severity_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self.location_label = label(_smapi_category_caption(diagnostic), "muted", True)
        self.location_label.setMinimumWidth(0)
        header.addWidget(self.location_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.fix_button = None
        anchor = (diagnostic.studio_anchor or "").strip()
        if anchor:
            self.fix_button = button("Fix in studio →", lambda _=False, uri=anchor: self._on_jump(uri))
            self.fix_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            self.fix_button.setAccessibleName(f"Fix in studio for {diagnostic.summary}")
            self.fix_button.setToolTip(f"Open {anchor} directly in MEETC#TE")
            header.addWidget(self.fix_button, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header)

        self.summary_label = label(diagnostic.summary or "SMAPI diagnostic", "fieldLabel", True)
        self.summary_label.setMinimumWidth(0)
        root.addWidget(self.summary_label)

        self.explanation_label = label(diagnostic.explanation or "", "muted", True)
        self.explanation_label.setMinimumWidth(0)
        self.explanation_label.setVisible(bool((diagnostic.explanation or "").strip()))
        root.addWidget(self.explanation_label)

        self.raw_toggle_button = QToolButton()
        self.raw_toggle_button.setText("▸ Show raw log line")
        self.raw_toggle_button.setCheckable(True)
        self.raw_toggle_button.setChecked(False)
        self.raw_toggle_button.setAccessibleName("Toggle raw SMAPI log line")
        self.raw_toggle_button.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; border: none; "
            f"padding: 2px 0px; color: {COLORS['muted']}; font-size: 11px; font-weight: 600; text-align: left; }}"
            f"QToolButton:hover {{ color: {COLORS['text']}; }}"
        )
        self.raw_toggle_button.toggled.connect(self._toggle_raw)
        root.addWidget(self.raw_toggle_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.raw_line_view = QPlainTextEdit()
        self.raw_line_view.setMinimumWidth(0)
        self.raw_line_view.setReadOnly(True)
        self.raw_line_view.setPlainText(diagnostic.raw_line or "")
        mono = _monospace_family()
        if mono:
            self.raw_line_view.setFont(QFont(mono, 11))
            escaped = mono.replace('"', '\\"')
            self.raw_line_view.setStyleSheet(f'QPlainTextEdit {{ font-family: "{escaped}"; font-size: 11px; }}')
        self.raw_line_view.setMinimumHeight(46)
        self.raw_line_view.setMaximumHeight(84)
        self.raw_line_view.setVisible(False)
        root.addWidget(self.raw_line_view)

    def _toggle_raw(self, expanded: bool) -> None:
        self.raw_line_view.setVisible(expanded)
        self.raw_toggle_button.setText("▾ Hide raw log line" if expanded else "▸ Show raw log line")


class PlaytestPage(QWidget):
    jumpToAnchorRequested = Signal(str)
    contextChanged = Signal()

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.loading = False
        self.current_test = ""
        self.cases = []
        self._pending_note = None
        self._last_smapi_result: ParsedSmapiLog | None = None
        self._smapi_cards: list[SmapiDiagnosticCard] = []
        self._export_error_count = 0
        self._export_warning_count = 0
        self._last_context_snapshot: dict[str, Any] | None = None
        self._auto_scanned_fingerprint = ""
        self._custom_log_override = False
        self._last_scanned_mtime: float | None = None
        self._stacked_checklist: bool | None = None
        self._notes_timer = QTimer(self)
        self._notes_timer.setSingleShot(True)
        self._notes_timer.setInterval(_NOTES_DEBOUNCE_MS)
        self._notes_timer.timeout.connect(self.flush_notes)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 14, 10, 28)
        layout.setSpacing(16)

        setup, content = card("Set up the game once", "These tools let Stardew Valley load your character.")
        setup.setMinimumWidth(0)
        setup_steps = label(
            "1. Install SMAPI for your operating system.\n"
            f"2. Extract Content Patcher {CONTENT_PATCHER_MIN_VERSION}+ into your Mods folder.\n"
            "3. Install any extra mods your pack needs (such as MEETC#TE Interiors for designed rooms or Event Repeater for daily scenes).\n"
            "4. Launch Stardew Valley through SMAPI using a test save.",
            "muted", True,
        )
        setup_steps.setMinimumWidth(0)
        content.addWidget(setup_steps)
        links_host = QWidget(setup)
        links_host.setMinimumWidth(0)
        links = WrapFlowLayout(links_host, h_spacing=8, v_spacing=6)
        self.find_game_button = button("Find Stardew Valley…", lambda: open_find_game(self.window))
        links.addWidget(self.find_game_button)
        for title, url in (
            ("Get SMAPI", "https://smapi.io/"),
            ("Get Content Patcher", "https://www.nexusmods.com/stardewvalley/mods/1915"),
            ("Modding guide", "https://stardewvalleywiki.com/Modding:Player_Guide/Getting_Started"),
        ):
            links.addWidget(button(title, lambda checked=False, address=url: QDesktopServices.openUrl(QUrl(address)), "quiet"))
        content.addWidget(links_host)
        self.setup_panel = setup
        self.setup_panel.hide()
        self.setup_toggle = button("▸ Game setup && required tools", lambda: None, "quiet")
        self.setup_toggle.setCheckable(True)
        self.setup_toggle.setAccessibleName("Game setup and required tools")
        self.setup_toggle.toggled.connect(self.toggle_setup)

        export, content = card("Put this version in your game", "Export and install into your Mods folder, then launch Stardew Valley through SMAPI.")
        export.setMinimumWidth(0)
        self.export_status = label("No version exported yet.", "muted", True)
        self.export_status.setMinimumWidth(0)
        content.addWidget(self.export_status)
        self.duplicate_warning = label("", "notice", True)
        self.duplicate_warning.setMinimumWidth(0)
        _set_tone(self.duplicate_warning, "warning")
        self.duplicate_warning.hide()
        content.addWidget(self.duplicate_warning)
        self.dependency_status = label("", "notice", True)
        self.dependency_status.setMinimumWidth(0)
        self.dependency_status.hide()
        content.addWidget(self.dependency_status)
        self.get_scale_up = button("Get Scale Up Unofficial for HD portraits…",
                                   lambda: QDesktopServices.openUrl(QUrl(SCALE_UP_URL)), "quiet")
        self.get_scale_up.hide()
        content.addWidget(self.get_scale_up, 0, Qt.AlignmentFlag.AlignLeft)
        self._actions_host = QWidget(export)
        self._actions_host.setMinimumWidth(0)
        actions = WrapFlowLayout(self._actions_host, h_spacing=8, v_spacing=6)
        self.export_install_button = button("Export && install to Stardew", self.export_and_install, "primary")
        self.export_install_button.hide()
        actions.addWidget(self.export_install_button)
        self.export_button = button("Check && export…", self.export_mod, "primary")
        actions.addWidget(self.export_button)
        self.install_button = button("Install this version…", self.install_mod)
        actions.addWidget(self.install_button)
        self.open_mods_button = button("Open Mods folder", self.open_mods, "quiet")
        actions.addWidget(self.open_mods_button)
        content.addWidget(self._actions_host)
        self.install_hint = label("Only a previous copy of this character's pack is replaced; other mods stay untouched.", "hint", True)
        self.install_hint.setMinimumWidth(0)
        content.addWidget(self.install_hint)
        layout.addWidget(export)
        layout.addWidget(self.setup_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.setup_panel)

        tests, content = card("Try the story as a player", "Work through each check in a test save and record what you find.")
        tests.setMinimumWidth(0)
        summary_row = QHBoxLayout()
        self.progress_summary = label("0 of 0 checks passed", "badge")
        summary_row.addWidget(self.progress_summary)
        summary_row.addStretch()
        content.addLayout(summary_row)

        split = QSplitter(tests)
        split.setMinimumWidth(0)
        self._tests_splitter = split
        self.tests = QListWidget()
        self.tests.setWordWrap(False)
        self.tests.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.tests.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tests.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.tests.setMouseTracking(True)
        self.tests.setItemDelegate(PlaytestCheckDelegate(self.tests))
        self.tests.setStyleSheet(
            f"QListWidget {{ background: {COLORS['page']}; border: 1px solid {COLORS['rule']}; border-radius: 5px; padding: 3px; }} "
            f"QListWidget::item {{ border: none; padding: 0; background: transparent; }}"
        )
        self.tests.setAccessibleName("In-game playtest cases")
        self.tests.setMinimumWidth(180)
        self.tests.setMinimumHeight(200)
        split.addWidget(self.tests)
        detail = QWidget(split)
        detail.setMinimumWidth(0)
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(12, 4, 4, 4)
        detail_layout.setSpacing(10)
        self._detail_layout = detail_layout
        self.test_title = label("Select a playtest check", "sectionTitle", True)
        self.test_title.setMinimumWidth(0)
        self.test_title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.test_state_badge = label("", "badge")
        self.test_state_badge.hide()
        detail_layout.addWidget(self.test_title)
        detail_layout.addWidget(self.test_state_badge, 0, Qt.AlignmentFlag.AlignLeft)
        self.test_instruction = label("", "muted", True)
        self.test_instruction.setMinimumWidth(0)
        self.test_notes = prose("What happened? Record a blocked path, an awkward line, a missing expression, or a note to keep.", 90)
        self.test_notes.setMinimumWidth(0)
        self.test_notes.setAccessibleName("Playtest observations")
        self.test_notes.installEventFilter(self)
        detail_layout.addWidget(self.test_instruction)
        detail_layout.addWidget(self.test_notes)
        detail_actions_host = QWidget(detail)
        detail_actions_host.setMinimumWidth(0)
        row = WrapFlowLayout(detail_actions_host, h_spacing=8, v_spacing=6)
        self.pass_button = button("Worked as intended", lambda: self.save_test("passed"))
        self.fail_button = button("Needs a fix", lambda: self.save_test("failed"))
        row.addWidget(self.pass_button)
        row.addWidget(self.fail_button)
        detail_layout.addWidget(detail_actions_host)
        self.fix_button = button("Open related editor →", self.fix_test, "quiet")
        detail_layout.addWidget(self.fix_button, 0, Qt.AlignmentFlag.AlignLeft)
        detail_layout.addStretch()
        split.addWidget(detail)
        split.setCollapsible(0, False)
        split.setCollapsible(1, False)
        split.setSizes([320, 460])
        content.addWidget(split)
        layout.addWidget(tests)

        log, content = card(
            "Smart SMAPI Log Analyzer",
            "Automatically reads SMAPI-latest.txt for this character's mod issues with one-click studio fixes.",
        )
        log.setMinimumWidth(0)
        smapi_header = QHBoxLayout()
        smapi_header.setSpacing(8)
        self.smapi_status_badge = label("No SMAPI log yet", "badge")
        _set_tone(self.smapi_status_badge, "info")
        self.smapi_status_badge.setAccessibleName("SMAPI log status")
        smapi_header.addWidget(self.smapi_status_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.smapi_meta_label = label("Launch Stardew Valley through SMAPI once, or open a log file.", "muted", True)
        self.smapi_meta_label.setMinimumWidth(0)
        smapi_header.addWidget(self.smapi_meta_label, 1)
        content.addLayout(smapi_header)

        log_actions_host = QWidget(log)
        log_actions_host.setMinimumWidth(0)
        log_actions = WrapFlowLayout(log_actions_host, h_spacing=8, v_spacing=6)
        self.check_smapi_log_button = button("Check latest SMAPI log", lambda: self.scan_latest_smapi_log())
        self.check_smapi_log_button.setToolTip("Automatically scan your latest SMAPI-latest.txt for this character's issues.")
        log_actions.addWidget(self.check_smapi_log_button)
        self.open_log_file_button = button("Open log file…", self.read_log, "quiet")
        self.open_log_file_button.setToolTip("Choose a local SMAPI log file manually.")
        log_actions.addWidget(self.open_log_file_button)
        self.copy_log_button = button("Copy log summary", self.copy_log_summary, "quiet")
        self.copy_log_button.setEnabled(False)
        self.copy_log_button.setToolTip("Copy the filtered SMAPI log summary to your clipboard.")
        log_actions.addWidget(self.copy_log_button)
        content.addWidget(log_actions_host)

        self.smapi_empty_notice = label(
            "No SMAPI log checked yet. Launch Stardew through SMAPI, then click Check latest SMAPI log.",
            "notice",
            True,
        )
        self.smapi_empty_notice.setMinimumWidth(0)
        _set_tone(self.smapi_empty_notice, "info")
        content.addWidget(self.smapi_empty_notice)

        self.smapi_cards_host = QWidget(log)
        self.smapi_cards_host.setMinimumWidth(0)
        self.smapi_cards_layout = QVBoxLayout(self.smapi_cards_host)
        self.smapi_cards_layout.setContentsMargins(0, 0, 0, 0)
        self.smapi_cards_layout.setSpacing(8)
        self.smapi_cards_host.setVisible(False)
        content.addWidget(self.smapi_cards_host)

        self.raw_log_toggle = QToolButton()
        self.raw_log_toggle.setText("▸ Filtered log lines")
        self.raw_log_toggle.setCheckable(True)
        self.raw_log_toggle.setChecked(False)
        self.raw_log_toggle.setAccessibleName("Toggle filtered SMAPI log lines")
        self.raw_log_toggle.setStyleSheet(
            f"QToolButton {{ border-image: none; background: transparent; border: none; "
            f"padding: 2px 0px; color: {COLORS['muted']}; font-size: 12px; font-weight: 600; text-align: left; }}"
            f"QToolButton:hover {{ color: {COLORS['text']}; }}"
        )
        self.raw_log_toggle.toggled.connect(self._toggle_raw_log_summary)
        content.addWidget(self.raw_log_toggle, 0, Qt.AlignmentFlag.AlignLeft)

        self.log_summary = QPlainTextEdit()
        self.log_summary.setMinimumWidth(0)
        self.log_summary.setReadOnly(True)
        mono_family = _monospace_family()
        if mono_family:
            self.log_summary.setFont(QFont(mono_family))
            escaped = mono_family.replace('"', '\\"')
            self.log_summary.setStyleSheet(f'QPlainTextEdit {{ font-family: "{escaped}"; }}')
        self.log_summary.setPlaceholderText("Relevant log messages appear here. Logs stay on your computer.")
        self.log_summary.setMinimumHeight(110)
        self.log_summary.setMaximumHeight(180)
        self.log_summary.setVisible(False)
        self.log_summary.textChanged.connect(self._sync_copy_log_button)
        content.addWidget(self.log_summary)
        layout.addWidget(log)

        self.release_status = label("", "notice", True)
        self.release_status.setMinimumWidth(0)
        layout.addWidget(self.release_status)
        layout.addStretch()

        self.tests.currentRowChanged.connect(self.select_test)
        self.test_notes.textChanged.connect(self.save_test_notes)
        game_connection().changed.connect(self._on_game_changed)

    def _on_game_changed(self):
        if isValid(self) and hasattr(self.window, "document"):
            self.refresh_testing()

    def eventFilter(self, watched, event):
        if watched is self.test_notes and event.type() == QEvent.Type.FocusOut:
            self.flush_notes()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_responsive_layout(self.width())

    def _update_responsive_layout(self, width: int) -> None:
        stacked = width < 640
        if stacked == self._stacked_checklist:
            return
        self._stacked_checklist = stacked
        if stacked:
            self._tests_splitter.setOrientation(Qt.Orientation.Vertical)
            self.tests.setMinimumWidth(0)
            self._detail_layout.setContentsMargins(0, 8, 0, 4)
        else:
            self._tests_splitter.setOrientation(Qt.Orientation.Horizontal)
            self.tests.setMinimumWidth(180)
            self._detail_layout.setContentsMargins(12, 4, 4, 4)
            self._tests_splitter.setSizes([320, 460])
        self._fit_tests_height()

    def showEvent(self, event):
        super().showEvent(event)
        self._update_responsive_layout(self.width())
        if isValid(self) and hasattr(self.window, "document"):
            fp = self._current_doc_fingerprint()
            if self._last_smapi_result is None or (fp and fp != self._auto_scanned_fingerprint):
                self._auto_scanned_fingerprint = fp
                self.scan_latest_smapi_log(emit_context=True)

    def _current_doc_fingerprint(self) -> str:
        doc = getattr(self.window, "document", None)
        if not isinstance(doc, dict):
            return ""
        try:
            return content_fingerprint(doc)
        except Exception:
            return ""

    def changeEvent(self, event):
        super().changeEvent(event)
        if (
            event.type() == QEvent.Type.ActivationChange
            and self.isVisible()
            and self.isActiveWindow()
            and not self._custom_log_override
            and hasattr(self.window, "document")
        ):
            latest = locate_smapi_latest_log()
            latest_mtime = None
            if latest is not None:
                try:
                    latest_mtime = latest.stat().st_mtime
                except OSError:
                    latest_mtime = None
            if self._last_smapi_result is None or latest_mtime != self._last_scanned_mtime:
                self.scan_latest_smapi_log(emit_context=True)

    def hideEvent(self, event):
        self.flush_notes()
        super().hideEvent(event)

    def toggle_setup(self, expanded):
        self.setup_panel.setVisible(expanded)
        self.setup_toggle.setText(("▾ " if expanded else "▸ ") + "Game setup && required tools")

    def _toggle_raw_log_summary(self, expanded: bool) -> None:
        self.log_summary.setVisible(expanded)
        self.raw_log_toggle.setText("▾ Filtered log lines" if expanded else "▸ Filtered log lines")

    @property
    def smapi_error_count(self) -> int:
        return int(self._last_smapi_result.error_count) if self._last_smapi_result is not None else 0

    @property
    def smapi_warning_count(self) -> int:
        return int(self._last_smapi_result.warning_count) if self._last_smapi_result is not None else 0

    def last_smapi_result(self) -> ParsedSmapiLog | None:
        return self._last_smapi_result

    def diagnostic_cards(self) -> list[SmapiDiagnosticCard]:
        return list(self._smapi_cards)

    def set_export_issue_counts(self, error_count: int, warning_count: int) -> None:
        self._export_error_count = max(0, int(error_count))
        self._export_warning_count = max(0, int(warning_count))
        self._emit_context_if_changed()

    def workspace_context_fragment(self) -> dict[str, Any]:
        export_errors = self._export_error_count
        export_warnings = self._export_warning_count
        export_page = getattr(self.window, "export_page", None)
        issues = getattr(export_page, "issues", None)
        if isinstance(issues, (list, tuple)):
            export_errors = sum(1 for item in issues if isinstance(item, dict) and item.get("level") == "error")
            export_warnings = sum(1 for item in issues if isinstance(item, dict) and item.get("level") == "warning")
        return {
            "export_error_count": int(export_errors),
            "export_warning_count": int(export_warnings),
            "smapi_error_count": self.smapi_error_count,
            "selected_playtest_id": self.current_test or "",
        }

    def _emit_context_if_changed(self, *, force: bool = False) -> None:
        snap = self.workspace_context_fragment()
        if force or snap != self._last_context_snapshot:
            self._last_context_snapshot = dict(snap)
            self.contextChanged.emit()

    def refresh_from_external_edit(
        self,
        document: dict[str, Any],
        *,
        project_file: Path | str | None = None,
        game_root: Path | str | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> None:
        _ = (project_file, game_root, receipt)
        if isinstance(document, dict) and hasattr(self.window, "document"):
            self.window.document = document
        self.refresh_testing()

    def refresh(self):
        self.refresh_testing()

    def _dependency_notice(self, document: dict, current_install: bool) -> tuple[str, str, bool]:
        """Return the notice tone, message, and whether to offer the HD runtime."""
        connection = game_connection()
        install = connection.install()
        world = document.get("world", {})
        has_interiors = any(
            isinstance(loc, dict) and "interior" in loc
            for loc in world.get("locations", [])
        )
        installation = document.get("creator", {}).get("last_install", {})
        install_deps = installation.get("dependencies", []) if current_install else []
        proactive_deps = _proactive_manifest_dependencies(document, getattr(self.window, "project_file", None))

        rows = []
        seen_ids = set()
        offer_scale_up = False

        if install is not None:
            if install.smapi:
                rows.append(("ok", "SMAPI · Installed"))
            else:
                rows.append(("missing", "SMAPI · Install required"))
            cp_state = content_patcher_status(install.content_patcher)
            seen_ids.add(_CP_ID)
            if cp_state == "ok":
                rows.append(("ok", f"Content Patcher · {install.content_patcher}"))
            elif cp_state == "old":
                rows.append(("old", f"Content Patcher · {install.content_patcher} (update to {CONTENT_PATCHER_MIN_VERSION}+)"))
            elif cp_state == "review":
                rows.append(("review", f"Content Patcher · {install.content_patcher} (check {CONTENT_PATCHER_MIN_VERSION}+)"))
            else:
                rows.append(("missing", f"Content Patcher · Install {CONTENT_PATCHER_MIN_VERSION}+"))
            if has_interiors:
                seen_ids.update(_INTERIORS_IDS)
                interiors_ver = connection.interiors_runtime_version()
                interiors_state = interiors_runtime_status(interiors_ver)
                if interiors_state == "ok":
                    rows.append(("ok", f"MEETC#TE Interiors · {interiors_ver}"))
                elif interiors_state == "old":
                    rows.append(("old", f"MEETC#TE Interiors · {interiors_ver} (update to {INTERIORS_MIN_VERSION}+)"))
                elif interiors_state == "review":
                    rows.append(("review", f"MEETC#TE Interiors · {interiors_ver} (check {INTERIORS_MIN_VERSION}+)"))
                else:
                    rows.append(("missing", f"MEETC#TE Interiors · Install {INTERIORS_MOD_ID} {INTERIORS_MIN_VERSION}+ for designed rooms"))
            remaining_proactive = [
                entry for entry in proactive_deps if entry["UniqueID"].casefold() not in seen_ids
            ]
            if remaining_proactive:
                if install.mods.is_dir():
                    live_report = dependency_report(install.mods, {"Dependencies": remaining_proactive})
                else:
                    live_report = [
                        {
                            "id": entry["UniqueID"],
                            "minimum_version": entry.get("MinimumVersion", ""),
                            "version": "",
                            "status": "missing",
                        }
                        for entry in remaining_proactive
                    ]
                for row in live_report:
                    dep_id = str(row.get("id", ""))
                    if not dep_id or dep_id.casefold() in seen_ids:
                        continue
                    seen_ids.add(dep_id.casefold())
                    if dep_id.casefold() == SCALE_UP_ID.casefold():
                        offer_scale_up = row.get("status") != "found"
                    rows.append(_format_dependency_row(row))

        for row in install_deps:
            dep_id = str(row.get("id", ""))
            if not dep_id or dep_id.casefold() in seen_ids:
                continue
            seen_ids.add(dep_id.casefold())
            if dep_id.casefold() == SCALE_UP_ID.casefold():
                offer_scale_up = row.get("status") != "found"
            rows.append(_format_dependency_row(row))

        if not rows:
            notes = []
            if has_interiors:
                notes.append(f"MEETC#TE Interiors ({INTERIORS_MOD_ID} {INTERIORS_MIN_VERSION}+)")
            for entry in proactive_deps:
                dep_id = entry["UniqueID"]
                minimum = entry.get("MinimumVersion", "")
                if dep_id.casefold() == _EVENT_REPEATER_ID:
                    notes.append(f"Event Repeater ({dep_id} {minimum}+)" if minimum else f"Event Repeater ({dep_id})")
                elif dep_id.casefold() == SCALE_UP_ID.casefold():
                    offer_scale_up = True
                    notes.append(f"Scale Up Unofficial ({dep_id} {minimum}+) for HD portraits")
                else:
                    notes.append(f"{dep_id} {minimum}+" if minimum else dep_id)
            if notes:
                return (
                    "info",
                    f"This pack needs SMAPI, Content Patcher {CONTENT_PATCHER_MIN_VERSION}+, and "
                    + ", ".join(notes) + ".",
                    offer_scale_up,
                )
            return "", "", False

        needs_action = any(state != "ok" for state, _ in rows)
        tone = "warning" if needs_action else "success"
        heading = "Game tools & required mods — action needed:" if needs_action else "Game tools & required mods ready:"
        return tone, heading + "\n" + "\n".join(text for _, text in rows), offer_scale_up

    def _update_install_actions(self, path: str, revision: str, current: str):
        mods = default_mods_folder()
        connected = bool(mods)
        self.export_install_button.setVisible(connected)
        if connected:
            self.export_button.setText("Export ZIP…")
            _set_style_name(self.export_button, "")
            self.install_hint.setText(
                f"Installs into {mods}. Only a previous copy of this character's pack is replaced."
            )
            self.open_mods_button.setToolTip(f"Open {mods}")
        else:
            self.export_button.setText("Check && export…")
            _set_style_name(self.export_button, "primary")
            self.install_hint.setText(
                "Only a previous copy of this character's pack is replaced; other mods stay untouched."
            )
            self.open_mods_button.setToolTip("Open your Stardew Valley Mods folder")

        archive_exists = bool(path) and Path(path).is_file()
        can_install = bool(path) and revision == current and archive_exists
        self.install_button.setEnabled(can_install)
        if not path:
            self.install_button.setToolTip("Export a ZIP first before installing this version.")
        elif revision != current:
            self.install_button.setToolTip("You made changes since the last export. Export again before installing.")
        elif not archive_exists:
            self.install_button.setToolTip(
                f"The exported ZIP ({Path(path).name}) was moved or deleted. Export again to install it."
            )
        else:
            self.install_button.setToolTip(f"Install {Path(path).name} into a Stardew Valley Mods folder.")
        self._actions_host.updateGeometry()

    def _fit_tests_height(self):
        count = self.tests.count()
        row_h = self.tests.sizeHintForRow(0) if count else 40
        if row_h <= 0:
            row_h = 40
        max_rows = 5 if self._stacked_checklist else 10
        visible_rows = max(4 if self._stacked_checklist else 5, min(count, max_rows))
        chrome = self.tests.frameWidth() * 2 + 8
        target = visible_rows * row_h + chrome
        self.tests.setMinimumHeight(target)
        self.tests.setMaximumHeight(max(target, max_rows * row_h + chrome))

    def _tools_need_setup(self, *, _fingerprint=None) -> bool:
        document = getattr(self.window, "document", None)
        if not isinstance(document, dict):
            return False
        if game_connection().install() is None:
            return True
        current = _fingerprint or content_fingerprint(document)
        current_install = document.get("creator", {}).get("last_install", {}).get("fingerprint") == current
        tone, _, _ = self._dependency_notice(document, current_install)
        return tone == "warning"

    def _scroll_widget_into_view(self, widget):
        parent = self.parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(widget, 0, 20)
                return
            parent = parent.parentWidget()

    def _sync_copy_log_button(self):
        has_raw = bool(self.log_summary.toPlainText().strip())
        has_diags = bool(self._last_smapi_result and self._last_smapi_result.diagnostics)
        self.copy_log_button.setEnabled(has_raw or has_diags)

    def _formatted_diagnostics_summary(self) -> str:
        if self._last_smapi_result is None or not self._last_smapi_result.diagnostics:
            return ""
        lines = []
        for diag in self._last_smapi_result.diagnostics:
            tag = diag.severity.upper()
            anchor = f" [{diag.studio_anchor}]" if diag.studio_anchor else ""
            lines.append(f"[{tag}] {diag.summary}{anchor}")
            if diag.explanation:
                lines.append(f"  {diag.explanation}")
        return "\n".join(lines)

    def copy_log_summary(self):
        text = self.log_summary.toPlainText().strip() or self._formatted_diagnostics_summary().strip()
        if not text:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
            self.window.statusBar().showMessage("Copied SMAPI log summary to clipboard.", 5000)

    def _clear_smapi_cards(self) -> None:
        self._smapi_cards.clear()
        while self.smapi_cards_layout.count():
            item = self.smapi_cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _render_smapi_result(
        self,
        result: ParsedSmapiLog,
        *,
        update_raw_summary: bool = True,
        emit_context: bool = True,
    ) -> ParsedSmapiLog:
        self._last_smapi_result = result
        self._auto_scanned_fingerprint = self._current_doc_fingerprint()
        if result.found and result.log_path is not None:
            try:
                self._last_scanned_mtime = result.log_path.stat().st_mtime
            except OSError:
                self._last_scanned_mtime = None
        else:
            self._last_scanned_mtime = None
        self._clear_smapi_cards()

        if not result.found:
            self.smapi_status_badge.setText("No SMAPI log yet")
            _set_tone(self.smapi_status_badge, "info")
            self.smapi_meta_label.setText("Launch Stardew Valley through SMAPI once, or open a log file.")
            self.smapi_empty_notice.setText(
                "No SMAPI-latest.txt log found yet. Launch Stardew through SMAPI once, or use Open log file…"
            )
            _set_tone(self.smapi_empty_notice, "info")
            self.smapi_empty_notice.setVisible(True)
            self.smapi_cards_host.setVisible(False)
            if update_raw_summary:
                self.log_summary.clear()
        else:
            errors = result.error_count
            warnings = result.warning_count
            age_meta = _format_log_age(result.log_path)
            if errors > 0:
                err_word = "error" if errors == 1 else "errors"
                if warnings > 0:
                    warn_word = "warning" if warnings == 1 else "warnings"
                    self.smapi_status_badge.setText(f"{errors} {err_word} · {warnings} {warn_word}")
                else:
                    self.smapi_status_badge.setText(f"{errors} {err_word}")
                _set_tone(self.smapi_status_badge, "error")
            elif warnings > 0:
                warn_word = "warning" if warnings == 1 else "warnings"
                self.smapi_status_badge.setText(f"{warnings} {warn_word}")
                _set_tone(self.smapi_status_badge, "warning")
            else:
                self.smapi_status_badge.setText("0 mod issues")
                _set_tone(self.smapi_status_badge, "success")

            self.smapi_meta_label.setText(f"Checked {age_meta}" if age_meta else "Checked SMAPI log")

            if result.diagnostics:
                self.smapi_empty_notice.setVisible(False)
                for diag in result.diagnostics:
                    diag_card = SmapiDiagnosticCard(diag, self._on_diagnostic_jump, self.smapi_cards_host)
                    self.smapi_cards_layout.addWidget(diag_card)
                    self._smapi_cards.append(diag_card)
                self.smapi_cards_host.setVisible(True)
            else:
                self.smapi_empty_notice.setText(
                    "0 errors or warnings for this character in the checked SMAPI log."
                )
                _set_tone(self.smapi_empty_notice, "success")
                self.smapi_empty_notice.setVisible(True)
                self.smapi_cards_host.setVisible(False)

            if update_raw_summary:
                if result.raw_lines:
                    self.log_summary.setPlainText("\n".join(result.raw_lines))
                elif result.diagnostics:
                    self.log_summary.setPlainText("\n".join(d.raw_line for d in result.diagnostics if d.raw_line))
                else:
                    self.log_summary.clear()

        self._sync_copy_log_button()
        if emit_context:
            self._emit_context_if_changed()
        return result

    def _on_diagnostic_jump(self, anchor: str) -> None:
        clean = (anchor or "").strip()
        if clean:
            self.jumpToAnchorRequested.emit(clean)

    def _character_mod_identity(self) -> tuple[dict[str, Any], str, str, str]:
        document = getattr(self.window, "document", {}) if self.window is not None else {}
        character = document.get("character", {}) if isinstance(document, dict) else {}
        if not isinstance(character, dict):
            character = {}
        internal_name = str(character.get("internal_name", "") or "").strip()
        mod_id = exported_mod_id(character) if character else ""
        npc_id = exported_npc_id(character) if character else ""
        return character, mod_id, internal_name, npc_id

    def scan_latest_smapi_log(
        self,
        *,
        log_path: str | Path | None = None,
        emit_context: bool = True,
    ) -> ParsedSmapiLog:
        """Scan the latest SMAPI log via ``analyze_latest_smapi_log`` and render diagnostic cards."""
        self._custom_log_override = log_path is not None
        character, mod_id, internal_name, npc_id = self._character_mod_identity()
        install = game_connection().install()
        game_root = getattr(install, "root", None) if install is not None else None
        if not mod_id:
            result = ParsedSmapiLog(log_path=Path(log_path) if log_path else None, found=False)
            return self._render_smapi_result(result, update_raw_summary=True, emit_context=emit_context)
        try:
            result = analyze_latest_smapi_log(
                game_root,
                mod_id,
                npc_internal_name=internal_name,
                npc_id=npc_id,
                log_path=log_path,
                character=character,
            )
        except Exception:
            result = ParsedSmapiLog(log_path=Path(log_path) if log_path else None, found=False)
        return self._render_smapi_result(result, update_raw_summary=True, emit_context=emit_context)

    def analyze_log_text(
        self,
        text: str,
        *,
        log_path: str | Path | None = None,
        emit_context: bool = True,
        update_raw_summary: bool = True,
    ) -> ParsedSmapiLog:
        """Analyze raw SMAPI log text for the current character and render diagnostic cards."""
        self._custom_log_override = True
        character, mod_id, internal_name, npc_id = self._character_mod_identity()
        diagnostics = parse_smapi_log_for_mod(
            text or "",
            mod_id=mod_id,
            npc_internal_name=internal_name,
            npc_id=npc_id,
            character=character,
        )
        errors = sum(1 for item in diagnostics if item.severity == "error")
        warnings = sum(1 for item in diagnostics if item.severity == "warning")
        filtered = tuple(filter_smapi_log(text or "", character))
        result = ParsedSmapiLog(
            log_path=Path(log_path) if log_path is not None else None,
            found=True,
            diagnostics=diagnostics,
            error_count=errors,
            warning_count=warnings,
            raw_lines=filtered,
        )
        return self._render_smapi_result(
            result,
            update_raw_summary=update_raw_summary,
            emit_context=emit_context,
        )

    def refresh_testing(self):
        self.flush_notes()
        document = self.window.document
        creator = document.get("creator", {})
        export = creator.get("last_export", {})
        current = content_fingerprint(document)
        revision = export.get("fingerprint", export.get("revision", ""))
        path = export.get("path", "")
        archive_exists = bool(path) and Path(path).is_file()

        if not path:
            self.export_status.setText("No version exported yet.")
        elif revision != current:
            self.export_status.setText(
                f"Last export: {Path(path).name}\nThe project has changed since then. Export again before testing."
            )
        elif not archive_exists:
            self.export_status.setText(
                f"Last export: {Path(path).name}\nThat ZIP file was moved or deleted. Export again before installing."
            )
        else:
            self.export_status.setText(f"Exported: {Path(path).name} — up to date with your project.")

        self._update_install_actions(path, revision, current)

        duplicates = _find_renamed_install_folders(document, default_mods_folder())
        if duplicates:
            internal = str(document.get("character", {}).get("internal_name", "")).strip()
            names = ", ".join(folder.name for folder in duplicates)
            self.duplicate_warning.setText(
                f"Possible duplicate character in Mods: {names} still exists alongside [CP] {internal}. "
                "Remove the older folder from Mods so Stardew Valley doesn't load two copies of this character."
            )
            self.duplicate_warning.show()
        else:
            self.duplicate_warning.hide()

        installation = creator.get("last_install", {})
        current_install = installation.get("fingerprint") == current
        dep_tone, dep_text, offer_scale_up = self._dependency_notice(document, current_install)
        self.get_scale_up.setVisible(offer_scale_up)
        if dep_text:
            self.dependency_status.setText(dep_text)
            _set_tone(self.dependency_status, dep_tone)
            self.dependency_status.show()
        else:
            self.dependency_status.hide()

        selected = self.current_test
        self.loading = True
        self.tests.clear()
        self.cases = playtest_cases(document)
        for case in self.cases:
            state_label, color_hex, _ = _case_presentation(case)
            item = QListWidgetItem(f"{state_label} · {case['title']}")
            item.setForeground(QBrush(QColor(color_hex)))
            item.setData(Qt.ItemDataRole.UserRole, case)
            item.setToolTip(f"{state_label} · {case['title']}")
            self.tests.addItem(item)
            if case["id"] == selected:
                self.tests.setCurrentItem(item)
        self.loading = False
        self._fit_tests_height()
        if self.tests.currentRow() < 0 and self.tests.count():
            self.tests.setCurrentRow(0)
        else:
            self.select_test(self.tests.currentRow(), _fingerprint=current)

        total = len(self.cases)
        passed = sum(case["status"] == "passed" and not case.get("stale") for case in self.cases)
        failed = sum(case["status"] == "failed" and not case.get("stale") for case in self.cases)
        stale = sum(bool(case.get("stale")) for case in self.cases)

        self.progress_summary.setText(f"{passed} of {total} checks passed")
        if total and passed == total:
            _set_tone(self.progress_summary, "success")
            self.release_status.setText(f"All {total} checks passed for this version.")
            _set_tone(self.release_status, "success")
        elif failed:
            _set_tone(self.progress_summary, "error")
            self.release_status.setText(f"{passed} of {total} checks passed · {failed} marked as needing a fix.")
            _set_tone(self.release_status, "error")
        elif stale:
            _set_tone(self.progress_summary, "warning")
            self.release_status.setText(f"{passed} of {total} checks passed · {stale} out of date after recent edits.")
            _set_tone(self.release_status, "warning")
        else:
            _set_tone(self.progress_summary, "info")
            self.release_status.setText(f"{passed} of {total} checks passed for the current version.")
            _set_tone(self.release_status, "info")

        self._emit_context_if_changed()

    def select_test(self, index, *, _fingerprint=None):
        if self.loading:
            return
        self.flush_notes()
        self.loading = True
        enabled = 0 <= index < len(getattr(self, "cases", []))
        installed = self.window.document.get("creator", {}).get("last_install", {})
        current = _fingerprint or content_fingerprint(self.window.document)
        current_install = installed.get("fingerprint") == current
        self.pass_button.setEnabled(enabled and current_install)
        self.fail_button.setEnabled(enabled and current_install)
        tip = (
            "Record your in-game observation."
            if current_install
            else "Install the current version before recording a pass or fail result."
        )
        self.pass_button.setToolTip(tip)
        self.fail_button.setToolTip(tip)
        self.test_notes.setEnabled(enabled)
        self.fix_button.setEnabled(enabled)
        if enabled:
            case = self.cases[index]
            self.current_test = case["id"]
            self.test_title.setText(case["title"])
            state_label, _, tone = _case_presentation(case)
            if case.get("stale") and case.get("previous_status") in ("passed", "failed"):
                prev = "passed" if case["previous_status"] == "passed" else "needed a fix"
                state_label = f"{state_label} · previously {prev}"
            self.test_state_badge.setText(state_label)
            _set_tone(self.test_state_badge, tone)
            self.test_state_badge.show()
            instructions = case.get("instructions", "")
            self.test_instruction.setText("\n".join(instructions) if isinstance(instructions, list) else instructions)
            self.test_notes.setPlainText(case.get("notes", ""))
            if case["id"] == "load" and self._tools_need_setup(_fingerprint=current):
                self.fix_button.setText("Open game setup →")
                self.fix_button.setToolTip("Open game setup and required tools to connect Stardew Valley or install missing mods.")
            else:
                self.fix_button.setText("Open related editor →")
                self.fix_button.setToolTip("Open the editor for this check.")
        else:
            self.current_test = ""
            self.test_title.setText("Select a playtest check")
            self.test_instruction.setText("")
            self.test_state_badge.hide()
            self.test_notes.clear()
            self.fix_button.setText("Open related editor →")
            self.fix_button.setToolTip("")
        self.loading = False
        self._emit_context_if_changed()

    def save_test(self, status):
        if self.current_test:
            self.flush_notes()
            try:
                self.window.project_history.close_group()
                self.window.document = record_playtest(
                    self.window.document, self.current_test, status, self.test_notes.toPlainText()
                )
                self.window.project_history.record_current()
                self.window.project_history.close_group()
                self.refresh_testing()
            except ValueError as exc:
                self.window.show_error("Cannot record this playtest", str(exc))

    def save_test_notes(self):
        if not self.loading and self.current_test:
            self._pending_note = (self.window.document, self.current_test, self.test_notes.toPlainText())
            self._notes_timer.start()

    def flush_notes(self):
        self._notes_timer.stop()
        pending = self._pending_note
        self._pending_note = None
        if not pending:
            return
        document, test_id, notes = pending
        if document is not self.window.document or not test_id:
            return
        if not isinstance(notes, str) or len(notes) > 8000 or "\x00" in notes:
            self.window.statusBar().showMessage("Test notes must be text of at most 8000 characters.", 8000)
            return
        case = next((item for item in self.cases if item["id"] == test_id), None)
        if case is None:
            return
        tests = self.window.document.get("creator", {}).get("tests", {})
        existing = tests.get(test_id)
        if existing is not None and existing.get("notes", "") == notes:
            return
        if existing is None and notes == "":
            return
        if existing is not None:
            updated = {**existing, "notes": notes}
        else:
            updated = {
                "status": "untested",
                "notes": notes,
                "fingerprint": content_fingerprint(self.window.document),
                "recorded_at": datetime.now(timezone.utc).isoformat(),
            }
        self.window.document.setdefault("creator", {}).setdefault("tests", {})[test_id] = updated
        case["notes"] = notes
        self.window.project_history.record_current()

    def fix_test(self):
        self.flush_notes()
        case = next((case for case in self.cases if case["id"] == self.current_test), {})
        case_id = case.get("id", self.current_test)
        event_id = case.get("event_id", "")
        if not event_id:
            events = self.window.document.get("character", {}).get("events", [])
            event_id = next(
                (
                    event["id"]
                    for event in events
                    if isinstance(event, dict) and event.get("id") and event["id"] in self.current_test
                ),
                "",
            )
        if event_id:
            self.window.open_section("story")
            self.window.story.open_event(event_id)
        elif case.get("section") == "life":
            self.window.open_life_editor("spouse_dialogue")
        elif case_id == "companions":
            self.window.open_section("home")
            world = getattr(self.window, "world", None)
            if world is not None:
                if hasattr(world, "edit_legacy_characters"):
                    world.edit_legacy_characters(index=0)
                elif hasattr(world, "open_issue"):
                    world.open_issue("world.characters.0")
        elif case_id.startswith("location:"):
            self.window.open_section("home")
            location_id = case_id.removeprefix("location:")
            world = getattr(self.window, "world", None)
            if world is not None:
                locations = world.world.get("locations", []) if isinstance(getattr(world, "world", None), dict) else []
                loc_index = next(
                    (idx for idx, loc in enumerate(locations) if str(loc.get("id", "")) == location_id),
                    None,
                )
                if loc_index is not None:
                    record = locations[loc_index]
                    if hasattr(world, "open_issue"):
                        suffix = ".interior" if record.get("interior") else ""
                        world.open_issue(f"world.locations.{loc_index}{suffix}")
                    elif hasattr(world, "location_list"):
                        world.location_list.setCurrentRow(loc_index)
        elif case_id == "load" and self._tools_need_setup():
            self.window.open_section("export")
            export_page = getattr(self.window, "export_page", None)
            if export_page is not None and hasattr(export_page, "tabs"):
                export_page.tabs.setCurrentIndex(1)
            self.setup_toggle.setChecked(True)
            self._scroll_widget_into_view(self.setup_panel)
            self.find_game_button.setFocus()
        else:
            section = case.get("section", "export")
            self.window.open_section(section)
            if section == "export":
                self.window.export_page.tabs.setCurrentIndex(0)

    def export_and_install(self):
        self.flush_notes()
        if hasattr(self.window, "export_and_install_project"):
            fn = self.window.export_and_install_project
            ok = fn(stay_on_current_tab=True) if _supports_keyword(fn, "stay_on_current_tab") else fn()
            if ok:
                self.refresh()
            return bool(ok)
        if not self.export_mod():
            return False
        mods = default_mods_folder()
        if mods and Path(mods).is_dir():
            return self._install_into(mods)
        self.install_mod()
        return True

    def export_mod(self):
        self.flush_notes()
        fn = self.window.export_project
        exported = fn(stay_on_current_tab=True) if _supports_keyword(fn, "stay_on_current_tab") else fn()
        if exported:
            self.refresh()
        return bool(exported)

    def _install_into(self, directory) -> bool:
        from meetcute_core.world import install_archive
        from meetcute_core.installation import dependency_report
        self.flush_notes()
        self.window.collect()
        creator = self.window.document.get("creator", {})
        export = creator.get("last_export", {})
        path = Path(export.get("path", ""))
        if export.get("fingerprint", export.get("revision")) != content_fingerprint(self.window.document):
            self.window.show_error("Export this version first", "The saved ZIP is from an earlier version of this project.")
            return False
        try:
            payload = path.read_bytes()
            if not export_is_current(self.window.document, payload):
                raise ValueError("This ZIP no longer matches the recorded export. Export the project again before installing.")
            character = self.window.document["character"]
            mod_id = exported_mod_id(character)
            installed = install_archive(payload, directory, mod_id)
            self.window.document = record_install(self.window.document, str(installed["installed_path"]), payload)
            manifest = _read_archive_manifest(
                payload,
                character.get("internal_name", ""),
                installed["installed_path"].name,
            )
            self.window.document["creator"]["last_install"]["dependencies"] = dependency_report(directory, manifest)
            self.window.external_project_changed()
            self.refresh_testing()
            self.window.statusBar().showMessage(
                "Installed. Launch Stardew Valley through SMAPI, then follow the playtest steps here.",
                15000,
            )
            return True
        except (ValueError, OSError, KeyError, zipfile.BadZipFile) as exc:
            self.window.show_error("Could not install this version", str(exc))
            return False

    def install_mod(self):
        self.flush_notes()
        self.window.collect()
        creator = self.window.document.get("creator", {})
        export = creator.get("last_export", {})
        if export.get("fingerprint", export.get("revision")) != content_fingerprint(self.window.document):
            self.window.show_error("Export this version first", "The saved ZIP is from an earlier version of this project.")
            return
        directory = QFileDialog.getExistingDirectory(self, "Choose your Stardew Valley Mods folder", default_mods_folder())
        if not directory:
            return
        self._install_into(directory)

    def open_mods(self):
        creator = self.window.document.get("creator", {})
        installation = creator.get("last_install", {})
        path = installation.get("path", "")
        if path and Path(path).parent.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))
            return
        mods = default_mods_folder()
        if mods:
            mods_path = Path(mods)
            if mods_path.is_dir():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(mods_path)))
                return
            self.window.statusBar().showMessage(
                "Your game's Mods folder hasn't been created yet. Install SMAPI first, or install a pack to create it.",
                7000,
            )
            return
        self.window.statusBar().showMessage(
            "Connect Stardew Valley or install an exported version first to open your Mods folder.",
            7000,
        )

    def read_log(self):
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Read a local SMAPI log",
            default_smapi_log_dir(),
            "Log files (*.txt *.log);;All files (*)",
        )
        if not filename:
            return
        try:
            text = read_log_tail(filename)
            matches = filter_smapi_log(text, self.window.document["character"])
            self.log_summary.setPlainText(
                "\n".join(matches)
                or "No entries for this character or SMAPI errors were found in the last 2 MB of this log."
            )
            self.analyze_log_text(
                text,
                log_path=Path(filename),
                emit_context=True,
                update_raw_summary=False,
            )
        except OSError as exc:
            self.log_summary.setPlainText(str(exc))
            self.smapi_status_badge.setText("Could not read log")
            _set_tone(self.smapi_status_badge, "error")
            self.smapi_meta_label.setText(str(exc))
            self._sync_copy_log_button()
