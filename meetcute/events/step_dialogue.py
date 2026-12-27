"""Step 3 — Dialogue & Choices: calm, human-prose screenplay writer for Heart Events Studio.

Left column (36%):
- Nested branch breadcrumb bar when editing inside a Story Branch (up to depth 2).
- Clean Script Outline in reading order using ``clean_story_snippet`` (zero raw `@`/`$h`/`#$b#` leaks!),
  plus warm gold highlighting (`set_highlighted_beat`) for AI receipts.
- Subtle `Show silent action steps` toggle (OFF by default) + quiet `Draft dialogue with AI` action
  when the script has no dialogue lines yet.
- Reorder (Up/Down) + Delete on the selected item, plus a crisp 1-row bottom bar:
  `+ Line` | `+ Choice` | `+ Scene`.

Right column (64%):
- Shared ``_DialogueComposeWidget`` used by BOTH main Dialogue lines AND Quick Reply answers (H5!):
  - Real-Portraits-Only Expression Row (blank frames filtered out; extra custom frames clean icon tiles).
  - Bidirectional human prose via ``dialogue_codec.py`` (`{Farmer}`, `--- Next box ---`, `{Heart}`,
    zero raw `$h` dumped into prose!) with an optional `Show Stardew codes` toggle and automatic safe
    raw mode for imported `$q`/`$r`/`$p`/`$y` control lines!
  - Formatting strip (`Page break`, `Farmer's name`, `Gendered`, `Heart`) + clean fit readout + Auto-fix.
  - Live authentic wooden Stardew ``DialogueBoxPreview``!
- Choice Editor: Quick reply (2–8 inline answers preserving ALL multi-beat sub-steps, speakers,
  and non-friendship cues losslessly) vs Story branch (2–4 tabbed branch lanes with inline
  `Ending & rewards...`), plus Conditional branch and Split question under `More choice types`.
- Silent-step handoff with `Edit in Action & animation →`.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any
import uuid

from PySide6.QtCore import QPoint, QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QImage, QPainter, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.dialogue_pages import BOX_LINES, EMOTIONS, dialogue_pages, set_emotion
from meetcute_core.event_assets import EventAssetPack
from meetcute_core.locations import location_name
from meetcute_core.stage_sim import _clean_dialogue_display_text
from meetcute_core.story import (
    ActorFx,
    ActorMotion,
    Beat,
    BranchOption,
    CameraAction,
    ChoiceAnchor,
    ChoiceBranch,
    DialogueAnchor,
    FadeAnchor,
    MAX_BRANCH_NESTING_DEPTH,
    MAX_QUICK_REPLY_OPTIONS,
    MoodAudioAction,
    OutfitAction,
    PauseAnchor,
    PropAction,
    QuickReplyOption,
    RawCommand,
    SceneCut,
    SpriteAction,
    StoryEffect,
    StoryEvent,
    TileAction,
    WaitMotionAnchor,
    WalkAction,
)
from meetcute_core.story_compiler import validate_dialogue_text
from ..dialogue_tools import (
    DialogueBoxPreview,
    active_emotion_index,
    cursor_box_index,
    portrait_frames,
)
from ..schedule_time import install_wheel_guard
from ..skin import COLORS, ui_font
from ..widgets import button, label
from .dialogue_codec import (
    FARMER_TOKEN,
    HEART_TOKEN,
    PAGE_BREAK_MARKER,
    box_index_at_cursor,
    clean_story_snippet,
    decode_dialogue_for_editor,
    emotion_code_to_index,
    encode_dialogue_from_editor,
    has_raw_control_tags,
    normalize_emotion_code,
    split_human_boxes,
)
from .icons import event_icon, event_icon_pixmap


_EMOTION_LABELS_BY_CODE: dict[str, str] = {
    "": "Neutral",
    **{em.command: em.label for em in EMOTIONS},
}


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


class _WrapFlowLayout(QLayout):
    """Lightweight wrapping flow layout so expression thumbnails and chips never clip."""

    def __init__(self, parent=None, *, h_spacing: int = 5, v_spacing: int = 5):
        super().__init__(parent)
        self._items: list = []
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, max(1, width), 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = effective.x()
        y = effective.y()
        line_h = 0
        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_spacing
            if next_x - self._h_spacing > effective.right() + 1 and line_h > 0:
                x = effective.x()
                y += line_h + self._v_spacing
                next_x = x + hint.width() + self._h_spacing
                line_h = 0
            if not test_only:
                max_w = max(24, effective.right() - x + 1)
                item.setGeometry(QRect(QPoint(x, y), QSize(min(hint.width(), max_w), hint.height())))
            x = next_x
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y() + m.bottom()


def _compact_combo(combo: QComboBox, min_chars: int = 5) -> QComboBox:
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(min_chars)
    combo.setMinimumWidth(0)
    combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    return install_wheel_guard(combo)


def _pixmap_has_artwork(pixmap: QPixmap | None) -> bool:
    """Return True when ``pixmap`` has at least one visible (non-transparent) pixel."""
    if pixmap is None or pixmap.isNull():
        return False
    img = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    raw = bytes(img.constBits())
    if not raw:
        return False
    return any(alpha > 10 for alpha in raw[3::4])


def _frames_from_portrait_source(source: Any) -> list[QPixmap]:
    """Accept a QImage, QPixmap, file path, or pre-sliced list of QPixmaps and return frames."""
    if source is None:
        return []
    if isinstance(source, (list, tuple)):
        return [p if isinstance(p, QPixmap) else QPixmap.fromImage(p) for p in source if isinstance(p, (QPixmap, QImage))]
    if isinstance(source, (str, Path)):
        return portrait_frames(source)
    if isinstance(source, QImage):
        if source.isNull() or source.width() < 2:
            return []
        pix = QPixmap.fromImage(source)
    elif isinstance(source, QPixmap):
        if source.isNull() or source.width() < 2:
            return []
        pix = source
    else:
        return []
    size = pix.width() // 2
    if size <= 0:
        return []
    return [
        pix.copy(col * size, row * size, size, size)
        for row in range(pix.height() // size)
        for col in range(2)
    ]


def _bubble_cue(beat: Beat) -> ActorFx | None:
    if beat.anchor is not None:
        return None
    for cue in beat.cues:
        if isinstance(cue, ActorFx) and cue.effect == "text_above_head":
            return cue
    return None


def _is_dialogue_or_choice(beat: Beat) -> bool:
    return isinstance(beat.anchor, (DialogueAnchor, ChoiceAnchor)) or (_bubble_cue(beat) is not None)


def _pill_button_css(*, active_gold: bool = True) -> str:
    checked_bg = COLORS["gold_soft"] if active_gold else COLORS["selected"]
    return (
        f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
        f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
        f"padding: 3px 9px; min-height: 24px; min-width: 0px; "
        f"font-size: 12px; font-weight: 600; color: {COLORS['text']}; }}"
        f"QToolButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
        f"QToolButton:checked {{ border-image: none; background: {checked_bg}; "
        f"border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; }}"
        "QToolButton::menu-indicator { image: none; width: 0px; }"
    )


_HIGHLIGHT_BEAT_ROLE = Qt.ItemDataRole.UserRole + 7


class _OutlineHighlightDelegate(QStyledItemDelegate):
    """Keeps the Stardew gold AI highlight clearly visible even on the selected outline row."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        if not bool(index.data(_HIGHLIGHT_BEAT_ROLE)):
            super().paint(painter, option, index)
            return

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        is_selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        opt.state &= ~QStyle.StateFlag.State_Selected
        opt.backgroundBrush = QBrush(Qt.BrushStyle.NoBrush)

        rect = opt.rect.adjusted(1, 1, -1, -1)
        badge_w = 24
        badge_h = 15
        badge_rect = QRect(
            rect.right() - badge_w - 5,
            rect.center().y() - badge_h // 2,
            badge_w,
            badge_h,
        )

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillRect(rect, QColor(COLORS["gold_soft"]))
        painter.fillRect(rect.left(), rect.top(), 3, rect.height(), QColor(COLORS["gold"]))
        painter.setPen(QColor(COLORS["cedar_dark"] if is_selected else COLORS["gold_rule"]))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.restore()

        opt.rect = rect.adjusted(4, 0, -(badge_w + 8), 0)
        super().paint(painter, opt, index)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillRect(badge_rect, QColor(COLORS["gold"]))
        painter.setPen(QColor(COLORS["gold_ink"]))
        painter.setFont(ui_font(9, bold=True))
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, "AI")
        painter.restore()


class _RealPortraitExpressionRow(QWidget):
    """Real-portraits-only compact wrapping expression picker (2 crisp rows for 6-10 portraits).

    Blank or fully transparent frames (such as empty trailing sheet slots) are
    excluded automatically so writers never see empty frame buttons. Extra custom
    frames beyond the 6 core emotions render compact icon-only portrait tiles.
    """

    expressionChosen = Signal(str)

    def __init__(self, parent=None, *, compact: bool = False):
        super().__init__(parent)
        self._compact = bool(compact)
        self.setAccessibleName("Speaker portrait expressions")
        self._flow = _WrapFlowLayout(self, h_spacing=3, v_spacing=3)
        self._buttons: dict[int, QToolButton] = {}
        self._active_index: int = 0
        self.set_portraits([])

    def visible_frame_indices(self) -> list[int]:
        return sorted(self._buttons.keys())

    def set_portraits(self, frames: list[QPixmap]) -> None:
        _clear_layout(self._flow)
        self._buttons.clear()

        has_any_art = any(_pixmap_has_artwork(f) for f in frames)
        icon_px = 18 if self._compact else 20
        btn_h = 24 if self._compact else 26
        btn_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 4px; "
            f"padding: 1px 4px 1px 2px; min-height: {btn_h}px; max-height: {btn_h}px; min-width: 0px; "
            f"font-size: 10px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_button']}; }}"
            f"QToolButton:checked {{ background: {COLORS['gold_soft']}; "
            f"border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; font-weight: 700; }}"
        )
        tile_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 4px; "
            f"padding: 1px; min-height: {btn_h}px; max-height: {btn_h}px; min-width: {btn_h}px; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_button']}; }}"
            f"QToolButton:checked {{ background: {COLORS['gold_soft']}; "
            f"border: 1.5px solid {COLORS['cedar_dark']}; }}"
        )

        for emotion in EMOTIONS:
            frame = frames[emotion.index] if emotion.index < len(frames) else None
            if has_any_art and not _pixmap_has_artwork(frame):
                continue
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setText(emotion.label)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.setIconSize(QSize(icon_px, icon_px))
            if has_any_art and frame is not None:
                btn.setIcon(QIcon(frame))
            btn.setToolTip(f"{emotion.label} expression")
            btn.setAccessibleName(f"{emotion.label} expression")
            btn.setStyleSheet(btn_css)
            btn.clicked.connect(lambda _=False, cmd=emotion.command: self.expressionChosen.emit(cmd))
            self._buttons[emotion.index] = btn
            self._flow.addWidget(btn)

        if has_any_art:
            for offset, frame in enumerate(frames[len(EMOTIONS):]):
                if not _pixmap_has_artwork(frame):
                    continue
                idx = len(EMOTIONS) + offset
                cmd = f"${idx}"
                btn = QToolButton()
                btn.setCheckable(True)
                btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
                btn.setIconSize(QSize(icon_px, icon_px))
                btn.setIcon(QIcon(frame))
                btn.setToolTip(f"Custom portrait #{idx}")
                btn.setAccessibleName(f"Custom portrait {idx}")
                btn.setStyleSheet(tile_css)
                btn.clicked.connect(lambda _=False, c=cmd: self.expressionChosen.emit(c))
                self._buttons[idx] = btn
                self._flow.addWidget(btn)

        self.set_active_index(self._active_index)
        self.updateGeometry()

    def set_active_index(self, index: int) -> None:
        self._active_index = int(index)
        for idx, btn in self._buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(idx == self._active_index)


class _DialogueComposeWidget(QWidget):
    """Shared clean-human dialogue composer used by BOTH main Dialogue lines and Quick Reply."""

    canonicalChanged = Signal(str)

    def __init__(self, parent=None, *, compact: bool = False, show_preview_heading: bool = True):
        super().__init__(parent)
        self._compact = bool(compact)
        self._show_preview_heading = bool(show_preview_heading)
        self._loading = False
        self._raw_mode = False
        self._force_raw = False
        self._split_mode = False
        self._is_narration = False
        self._show_portraits = True
        self._box_emotions: list[str] = [""]
        self._speaker_display: str = "Character"
        self._farmer_name: str = "Farmer"
        self._farmer_gender: str = "female"
        self._portrait_frames: list[QPixmap] = []
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4 if self._compact else 6)

        # Compact full-width 4-to-5 column expression grid (max 2 rows so previews stay above the fold!)
        self.expression_bar = _RealPortraitExpressionRow(compact=self._compact)
        self.expression_bar.expressionChosen.connect(self._on_expression_chosen)
        lay.addWidget(self.expression_bar)

        # Calm amber banner when an imported canonical line uses $q/$r/$p/$y control codes
        self.raw_control_banner = QFrame()
        self.raw_control_banner.setObjectName("rawControlBanner")
        self.raw_control_banner.setStyleSheet(
            f"QFrame#rawControlBanner {{ background: {COLORS['warning_soft']}; "
            f"border: 1px solid {COLORS['warning_rule']}; border-radius: 5px; }}"
        )
        rcb = QHBoxLayout(self.raw_control_banner)
        rcb.setContentsMargins(8, 3, 8, 3)
        rcb.setSpacing(6)
        rcb_icon = QLabel()
        rcb_icon.setFixedSize(13, 13)
        rcb_icon.setPixmap(event_icon_pixmap("code", 13, tone="warning"))
        rcb.addWidget(rcb_icon)
        rcb_lbl = label(
            "Imported Stardew dialogue code — editing in code view so nothing is lost.",
            "hint",
            True,
        )
        rcb_lbl.setStyleSheet(f"color: {COLORS['warning']}; font-size: 11px; font-weight: 600;")
        rcb.addWidget(rcb_lbl, 1)
        self.raw_control_banner.setVisible(False)
        lay.addWidget(self.raw_control_banner)

        # Clean plain-text writing box
        self.text_edit = QPlainTextEdit()
        if self._compact:
            self.text_edit.setFixedHeight(44)
        else:
            self.text_edit.setMinimumHeight(74)
            self.text_edit.setMaximumHeight(98)
        self.text_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.text_edit.setPlaceholderText(
            "Write how they answer this choice..." if self._compact else "Write what they say here..."
        )
        self.text_edit.setAccessibleName("Character reply text" if self._compact else "Dialogue line text")
        self.text_edit.textChanged.connect(self._on_editor_text_changed)
        self.text_edit.cursorPositionChanged.connect(self._on_cursor_moved)
        lay.addWidget(self.text_edit)

        # Multi-box expression readout (only visible when >1 box exists in human mode)
        self.box_mood_summary = label("", "hint", True)
        self.box_mood_summary.setVisible(False)
        lay.addWidget(self.box_mood_summary)

        # Single-line formatting strip + fit meter + auto-fix + Stardew codes toggle
        fmt_row = QHBoxLayout()
        fmt_row.setContentsMargins(0, 0, 0, 0)
        fmt_row.setSpacing(4)

        chips_host = QWidget()
        chips_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        chips_flow = _WrapFlowLayout(chips_host, h_spacing=2 if self._compact else 3, v_spacing=2 if self._compact else 3)
        chip_pad = "1px 4px" if self._compact else "1px 5px"
        chip_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['page']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 4px; "
            f"padding: {chip_pad}; min-height: 20px; min-width: 0px; "
            f"font-size: 10px; font-weight: 600; color: {COLORS['muted']}; }}"
            f"QToolButton:hover {{ background: {COLORS['highlight']}; border-color: {COLORS['cedar_button']}; color: {COLORS['text']}; }}"
        )
        chip_font = ui_font(10, semibold=True)
        for text, tip, kind in (
            ("Page break", "Continue in a new dialogue box", "page_break"),
            ("Farmer name" if self._compact else "Farmer's name", "Insert the farmer's name", "farmer"),
            ("Gendered", "Insert masculine / feminine words", "gendered"),
            ("Heart", "Insert a Stardew pixel heart", "heart"),
        ):
            btn = QToolButton()
            btn.setFont(chip_font)
            btn.setText(text)
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            btn.setStyleSheet(chip_css)
            btn.clicked.connect(lambda _=False, k=kind: self._insert_format_token(k))
            chips_flow.addWidget(btn)
        fmt_row.addWidget(chips_host, 1)

        self.fit_label = label("1 box · fits cleanly", "hint")
        fmt_row.addWidget(self.fit_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.autofix_btn = button("Auto-fix", self._autofix_text, "quiet")
        self.autofix_btn.setVisible(False)
        fmt_row.addWidget(self.autofix_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(fmt_row)

        self.preview_head_widget = QWidget()
        preview_head = QHBoxLayout(self.preview_head_widget)
        preview_head.setContentsMargins(0, 0, 0, 0)
        preview_head.setSpacing(6)
        if self._show_preview_heading:
            preview_head.addWidget(label("LIVE IN-GAME PREVIEW", "eyebrow"), 1)
        else:
            preview_head.addStretch(1)

        self.raw_code_toggle = QCheckBox("Show Stardew codes")
        self.raw_code_toggle.setStyleSheet(f"QCheckBox {{ font-size: 10px; color: {COLORS['muted']}; padding: 0px 2px; }}")
        self.raw_code_toggle.setToolTip("Show or edit exact Stardew Valley dialogue codes (@, $h, #$b#)")
        self.raw_code_toggle.setAccessibleName("Show Stardew dialogue codes")
        self.raw_code_toggle.toggled.connect(self._on_raw_toggle_changed)
        preview_head.addWidget(self.raw_code_toggle, 0, Qt.AlignmentFlag.AlignRight)
        lay.addWidget(self.preview_head_widget)

        self.preview = DialogueBoxPreview()
        if self._compact:
            self.preview.canvas.setMinimumHeight(104)
            self.preview.canvas.setFixedHeight(108)
            self.preview.note.setVisible(False)
        else:
            self.preview.canvas.setMinimumHeight(140)
            self.preview.canvas.setFixedHeight(148)
            self.preview.note.setVisible(False)
        lay.addWidget(self.preview)

    def set_enabled_editing(self, enabled: bool) -> None:
        self.text_edit.setEnabled(enabled)
        self.expression_bar.setEnabled(enabled)
        self.raw_code_toggle.setEnabled(enabled and not self._force_raw)

    def is_raw_mode(self) -> bool:
        return self._raw_mode

    def set_raw_mode(self, enabled: bool) -> None:
        self.raw_code_toggle.setChecked(bool(enabled))

    def load_canonical(
        self,
        canonical_text: str,
        *,
        speaker_display: str,
        portraits: list[QPixmap],
        farmer_name: str,
        farmer_gender: str,
        show_portraits: bool = True,
        is_narration: bool = False,
        split_mode: bool = False,
    ) -> None:
        self._loading = True
        try:
            self._speaker_display = speaker_display or "Character"
            self._portrait_frames = list(portraits or [])
            self._farmer_name = farmer_name or "Farmer"
            self._farmer_gender = "male" if farmer_gender == "male" else "female"
            self._show_portraits = bool(show_portraits)
            self._is_narration = bool(is_narration)
            self._split_mode = bool(split_mode)

            self.expression_bar.setVisible(self._show_portraits)
            if self._show_portraits:
                self.expression_bar.set_portraits(self._portrait_frames)

            raw = canonical_text or ""
            if split_mode:
                self._force_raw = False
                self._raw_mode = True
                self._box_emotions = [""]
                with QSignalBlocker(self.raw_code_toggle), QSignalBlocker(self.text_edit):
                    self.raw_code_toggle.setChecked(True)
                    self.raw_code_toggle.setEnabled(False)
                    self.text_edit.setPlainText(raw)
                self.raw_control_banner.setVisible(False)
            else:
                decoded = decode_dialogue_for_editor(raw)
                self._force_raw = decoded.is_raw_control_line
                if self._force_raw:
                    self._raw_mode = True
                    self._box_emotions = [""]
                    with QSignalBlocker(self.raw_code_toggle), QSignalBlocker(self.text_edit):
                        self.raw_code_toggle.setChecked(True)
                        self.raw_code_toggle.setEnabled(False)
                        self.text_edit.setPlainText(raw)
                    self.raw_control_banner.setVisible(True)
                else:
                    self._raw_mode = False
                    self._box_emotions = list(decoded.box_emotions) if decoded.box_emotions else [""]
                    with QSignalBlocker(self.raw_code_toggle), QSignalBlocker(self.text_edit):
                        self.raw_code_toggle.setChecked(False)
                        self.raw_code_toggle.setEnabled(True)
                        self.text_edit.setPlainText(decoded.human_text)
                    self.raw_control_banner.setVisible(False)

            self._sync_expression_selection()
            self._update_fit_and_preview()
        finally:
            self._loading = False

    def canonical_text(self) -> str:
        editor_txt = self.text_edit.toPlainText()
        if self._raw_mode or self._split_mode:
            return editor_txt
        boxes = split_human_boxes(editor_txt)
        self._align_box_emotions(len(boxes))
        primary = self._box_emotions[-1] if self._box_emotions else ""
        return encode_dialogue_from_editor(
            editor_txt,
            primary,
            raw_mode=False,
            box_emotions=self._box_emotions,
        )

    def _align_box_emotions(self, box_count: int) -> None:
        target = max(1, int(box_count))
        while len(self._box_emotions) < target:
            self._box_emotions.append("")
        if len(self._box_emotions) > target:
            self._box_emotions = self._box_emotions[:target]

    def _active_box_index(self) -> int:
        txt = self.text_edit.toPlainText()
        pos = self.text_edit.textCursor().position()
        if self._raw_mode:
            return cursor_box_index(txt, pos)
        return box_index_at_cursor(txt, pos)

    def _sync_expression_selection(self) -> None:
        if not self.expression_bar.isVisible():
            self.box_mood_summary.setVisible(False)
            return
        txt = self.text_edit.toPlainText()
        pos = self.text_edit.textCursor().position()
        if self._raw_mode:
            self.expression_bar.set_active_index(active_emotion_index(txt, pos))
            self.box_mood_summary.setVisible(False)
            return
        boxes = split_human_boxes(txt)
        self._align_box_emotions(len(boxes))
        b_idx = min(box_index_at_cursor(txt, pos), len(self._box_emotions) - 1)
        self.expression_bar.set_active_index(emotion_code_to_index(self._box_emotions[b_idx]))
        if len(boxes) > 1:
            parts = [
                f"Box {i + 1}: {_EMOTION_LABELS_BY_CODE.get(code, code or 'Neutral')}"
                for i, code in enumerate(self._box_emotions)
            ]
            self.box_mood_summary.setText(" · ".join(parts))
            self.box_mood_summary.setVisible(True)
        else:
            self.box_mood_summary.setVisible(False)

    def _on_raw_toggle_changed(self, checked: bool) -> None:
        if self._loading or self._split_mode:
            return
        if not checked and self._force_raw:
            with QSignalBlocker(self.raw_code_toggle):
                self.raw_code_toggle.setChecked(True)
            return
        canonical = self.canonical_text()
        self._loading = True
        try:
            if checked:
                self._raw_mode = True
                with QSignalBlocker(self.text_edit):
                    self.text_edit.setPlainText(canonical)
            else:
                decoded = decode_dialogue_for_editor(canonical)
                if decoded.is_raw_control_line:
                    self._force_raw = True
                    self._raw_mode = True
                    self.raw_control_banner.setVisible(True)
                    with QSignalBlocker(self.raw_code_toggle):
                        self.raw_code_toggle.setChecked(True)
                        self.raw_code_toggle.setEnabled(False)
                else:
                    self._force_raw = False
                    self._raw_mode = False
                    self._box_emotions = list(decoded.box_emotions) if decoded.box_emotions else [""]
                    self.raw_control_banner.setVisible(False)
                    with QSignalBlocker(self.text_edit):
                        self.text_edit.setPlainText(decoded.human_text)
            self._sync_expression_selection()
            self._update_fit_and_preview()
        finally:
            self._loading = False

    def _on_expression_chosen(self, command: str) -> None:
        if self._raw_mode:
            text = self.text_edit.toPlainText()
            pos = self.text_edit.textCursor().position()
            updated_text, new_pos = set_emotion(text, pos, command)
            if updated_text != text:
                cursor = self.text_edit.textCursor()
                cursor.beginEditBlock()
                cursor.select(QTextCursor.SelectionType.Document)
                cursor.insertText(updated_text)
                cursor.endEditBlock()
                cursor.setPosition(min(new_pos, len(updated_text)))
                self.text_edit.setTextCursor(cursor)
            self._sync_expression_selection()
            self.text_edit.setFocus()
            return

        txt = self.text_edit.toPlainText()
        boxes = split_human_boxes(txt)
        self._align_box_emotions(len(boxes))
        b_idx = min(self._active_box_index(), len(self._box_emotions) - 1)
        self._box_emotions[b_idx] = normalize_emotion_code(command)
        self._sync_expression_selection()
        self._update_fit_and_preview()
        if not self._loading:
            self.canonicalChanged.emit(self.canonical_text())
        self.text_edit.setFocus()

    def _insert_format_token(self, kind: str) -> None:
        if self._raw_mode:
            token_map = {
                "page_break": "#$b#",
                "farmer": "@",
                "gendered": "${handsome^beautiful}$",
                "heart": "<",
            }
        else:
            token_map = {
                "page_break": PAGE_BREAK_MARKER,
                "farmer": FARMER_TOKEN,
                "gendered": "{handsome / beautiful}",
                "heart": HEART_TOKEN,
            }
        self.text_edit.insertPlainText(token_map.get(kind, ""))
        self.text_edit.setFocus()

    def _autofix_text(self) -> None:
        raw = self.text_edit.toPlainText().replace("/", " ").replace("\\", "")
        out: list[str] = []
        opening = True
        for ch in raw:
            if ch == '"':
                out.append("“" if opening else "”")
                opening = not opening
            else:
                out.append(ch)
        self.text_edit.setPlainText("".join(out))

    def _on_cursor_moved(self) -> None:
        self._sync_expression_selection()
        if self.text_edit.toPlainText().strip():
            self.preview.show_page(self._active_box_index())

    def _on_editor_text_changed(self) -> None:
        txt = self.text_edit.toPlainText()
        # If user pastes raw Stardew control syntax ($q/$r/$p/$y) while in human mode, safely switch to raw code mode!
        if not self._raw_mode and not self._split_mode and has_raw_control_tags(txt):
            self._force_raw = True
            self._raw_mode = True
            self.raw_control_banner.setVisible(True)
            with QSignalBlocker(self.raw_code_toggle):
                self.raw_code_toggle.setChecked(True)
                self.raw_code_toggle.setEnabled(False)
        elif self._force_raw and not has_raw_control_tags(txt):
            self._force_raw = False
            self.raw_control_banner.setVisible(False)
            self.raw_code_toggle.setEnabled(True)

        self._sync_expression_selection()
        self._update_fit_and_preview()
        if not self._loading:
            self.canonicalChanged.emit(self.canonical_text())

    def _update_fit_and_preview(self) -> None:
        canonical = self.canonical_text()
        preview_src = canonical.replace("\n", "#$b#") if self._split_mode else canonical
        cleaned = _clean_dialogue_display_text(preview_src, farmer_gender=self._farmer_gender)
        display_text = cleaned.replace("@", self._farmer_name)

        pages = dialogue_pages(display_text, farmer=self._farmer_name) if display_text.strip() else []
        page_count = max(1, len(pages))
        max_lines = max((len(p.lines) for p in pages), default=1)
        allow_vanilla = self._force_raw or has_raw_control_tags(preview_src)
        err = validate_dialogue_text(
            preview_src,
            is_farmer_narration=self._is_narration,
            allow_vanilla_commands=allow_vanilla,
            allow_empty=True,
        )
        if err:
            self.fit_label.setText(err)
            self.fit_label.setStyleSheet(f"color: {COLORS['warning']}; font-weight: 600; font-size: 11px;")
            editor_txt = self.text_edit.toPlainText()
            self.autofix_btn.setVisible("/" in editor_txt or '"' in editor_txt or "\\" in editor_txt)
        else:
            box_word = "box" if page_count == 1 else "boxes"
            if self._compact:
                fit_note = "ok" if max_lines <= BOX_LINES else f"{max_lines}L"
                self.fit_label.setText(f"{page_count} {box_word} · {fit_note}")
            else:
                fit_note = "fits cleanly" if max_lines <= BOX_LINES else f"wraps ({max_lines} lines)"
                self.fit_label.setText(f"{page_count} {box_word} · {fit_note}")
            self.fit_label.setStyleSheet(f"color: {COLORS['muted']}; font-size: 11px;")
            self.autofix_btn.setVisible(False)

        self.preview.set_portraits(self._portrait_frames if self._show_portraits else [])
        self.preview.set_dialogue(display_text, name=self._speaker_display)
        if display_text.strip():
            self.preview.show_page(self._active_box_index())
        if self._compact:
            show_nav = self.preview.page_count() > 1
            self.preview.previous.setVisible(show_nav)
            self.preview.next.setVisible(show_nav)
            self.preview.position.setVisible(show_nav)


class DialogueStep(QWidget):
    """Step 3 of Heart Events Studio: screenplay outline + clean human writing desk + live wooden preview."""

    selectionChanged = Signal(int, int, tuple)
    eventMutated = Signal(object, str)
    addSceneRequested = Signal()
    splitSceneAfterRequested = Signal(int, int)
    editSceneRequested = Signal(int)
    openBranchAftermathRequested = Signal(str, str)
    askAiDialogueRequested = Signal()
    editSilentStepRequested = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("dialogueStep")
        self.setAccessibleName("Step 3: Dialogue and choices")

        self._loading = False
        self._event: StoryEvent | None = None
        self._assets: EventAssetPack = EventAssetPack()
        self._character: dict[str, Any] = {}
        self._world: dict[str, Any] = {}
        self._portraits: dict[str, list[QPixmap]] = {}
        self._npc_name: str = "Character"
        self._farmer_name: str = "Farmer"
        self._farmer_gender: str = "female"

        self._cut_index: int = 0
        self._beat_index: int = 0  # -1 means a scene header is selected
        self._branch_path: tuple[tuple[str, str], ...] = ()
        self._active_quick_opt_idx: int = 0
        self._active_quick_sub_idx: int = 0
        self._highlighted_beat_id: str | None = None
        self._outline_rows: list[tuple[str, int, int, str]] = []  # ("scene"|"beat", cut_idx, beat_idx, beat_id)

        self._build_ui()

    def _build_ui(self) -> None:
        self.setStyleSheet(f"QWidget#dialogueStep {{ background: {COLORS['page']}; }}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(10)

        self.left_panel = self._build_outline_column()
        self.right_panel = self._build_writing_desk()

        self.splitter.addWidget(self.left_panel)
        self.splitter.addWidget(self.right_panel)
        self.splitter.setStretchFactor(0, 36)
        self.splitter.setStretchFactor(1, 64)
        outer.addWidget(self.splitter, 1)

    def _build_outline_column(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("dialogueOutlinePanel")
        panel.setMinimumWidth(198)
        panel.setStyleSheet(
            f"QFrame#dialogueOutlinePanel {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 7px; }}"
        )
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # Branch breadcrumb bar (hidden at main script level)
        self.branch_bar = QFrame()
        self.branch_bar.setObjectName("dialogueBranchBar")
        self.branch_bar.setVisible(False)
        self.branch_bar.setStyleSheet(
            f"QFrame#dialogueBranchBar {{ border-image: none; background: {COLORS['gold_soft']}; "
            f"border-bottom: 1px solid {COLORS['gold_rule']}; border-top-left-radius: 6px; border-top-right-radius: 6px; }}"
        )
        self.branch_bar_layout = QHBoxLayout(self.branch_bar)
        self.branch_bar_layout.setContentsMargins(8, 5, 8, 5)
        self.branch_bar_layout.setSpacing(4)
        lay.addWidget(self.branch_bar)

        # Header + quiet Show silent action steps toggle + quiet Draft dialogue with AI trigger
        hdr = QFrame()
        hdr.setObjectName("dialogueOutlineHeader")
        hdr.setStyleSheet(
            f"QFrame#dialogueOutlineHeader {{ border-image: none; background: {COLORS['highlight']}; "
            f"border-bottom: 1px solid {COLORS['rule']}; }}"
        )
        hl = QVBoxLayout(hdr)
        hl.setContentsMargins(8, 7, 8, 7)
        hl.setSpacing(5)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(4)
        icon_lbl = QLabel()
        icon_lbl.setFixedSize(15, 15)
        icon_lbl.setPixmap(event_icon_pixmap("dialogue", 15))
        title_row.addWidget(icon_lbl)
        outline_heading = label("Outline", "fieldLabel")
        outline_heading.setMinimumWidth(0)
        title_row.addWidget(outline_heading, 1)

        small_btn_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule_strong']}; border-radius: 4px; "
            f"padding: 0px; min-height: 0px; min-width: 0px; font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            f"QToolButton:disabled {{ background: {COLORS['page']}; border-color: {COLORS['rule']}; color: {COLORS['disabled']}; }}"
        )
        self.move_up_btn = QToolButton()
        self.move_up_btn.setText("↑")
        self.move_up_btn.setFixedSize(24, 22)
        self.move_up_btn.setToolTip("Move selected item up")
        self.move_up_btn.setAccessibleName("Move selected script line up")
        self.move_up_btn.setStyleSheet(small_btn_css)
        self.move_up_btn.clicked.connect(lambda: self._move_selected_beat(-1))
        title_row.addWidget(self.move_up_btn)

        self.move_down_btn = QToolButton()
        self.move_down_btn.setText("↓")
        self.move_down_btn.setFixedSize(24, 22)
        self.move_down_btn.setToolTip("Move selected item down")
        self.move_down_btn.setAccessibleName("Move selected script line down")
        self.move_down_btn.setStyleSheet(small_btn_css)
        self.move_down_btn.clicked.connect(lambda: self._move_selected_beat(1))
        title_row.addWidget(self.move_down_btn)

        self.delete_btn = QToolButton()
        self.delete_btn.setIcon(event_icon("trash", 12))
        self.delete_btn.setFixedSize(24, 22)
        self.delete_btn.setToolTip("Delete selected item")
        self.delete_btn.setAccessibleName("Delete selected script line")
        self.delete_btn.setStyleSheet(small_btn_css)
        self.delete_btn.clicked.connect(self._delete_selected_beat)
        title_row.addWidget(self.delete_btn)
        hl.addLayout(title_row)

        self.show_silent_check = QCheckBox("Show silent action steps")
        self.show_silent_check.setChecked(False)
        self.show_silent_check.setStyleSheet(f"QCheckBox {{ font-size: 11px; color: {COLORS['muted']}; }}")
        self.show_silent_check.setAccessibleName("Show silent action steps in the script outline")
        self.show_silent_check.toggled.connect(self._on_show_silent_toggled)
        hl.addWidget(self.show_silent_check)

        self.ask_ai_dialogue_btn = button("Draft dialogue with AI", self.askAiDialogueRequested.emit, "quiet")
        self.ask_ai_dialogue_btn.setIcon(event_icon("sparkle", 12))
        self.ask_ai_dialogue_btn.setIconSize(QSize(12, 12))
        self.ask_ai_dialogue_btn.setAccessibleName("Ask AI Designer to draft dialogue for this scene")
        self.ask_ai_dialogue_btn.setStyleSheet(
            f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule_strong']}; border-radius: 5px; "
            f"padding: 3px 8px; min-height: 22px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QPushButton:hover {{ background: {COLORS['gold_soft']}; border-color: {COLORS['cedar_dark']}; }}"
        )
        hl.addWidget(self.ask_ai_dialogue_btn)
        lay.addWidget(hdr)

        # Reading-order outline list
        self.outline_list = QListWidget()
        self.outline_list.setObjectName("scriptOutlineList")
        self.outline_list.setFrameShape(QFrame.Shape.NoFrame)
        self.outline_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.outline_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.outline_list.setAccessibleName("Event script outline")
        self.outline_list.setItemDelegate(_OutlineHighlightDelegate(self.outline_list))
        self.outline_list.setStyleSheet(
            f"QListWidget#scriptOutlineList {{ background: {COLORS['paper']}; border: none; padding: 4px; }}"
            f"QListWidget#scriptOutlineList::item {{ padding: 6px 8px; border-radius: 4px; }}"
            f"QListWidget#scriptOutlineList::item:selected {{ background: {COLORS['selected']}; "
            f"border: 1px solid {COLORS['cedar_button']}; color: {COLORS['text']}; }}"
        )
        self.outline_list.currentRowChanged.connect(self._on_outline_row_changed)
        lay.addWidget(self.outline_list, 1)

        self.hidden_silent_note = label("", "hint", True)
        self.hidden_silent_note.setContentsMargins(10, 3, 10, 4)
        self.hidden_silent_note.setVisible(False)
        lay.addWidget(self.hidden_silent_note)

        # Clean 1-row bottom bar: + Line | + Choice | + Scene
        footer = QFrame()
        footer.setObjectName("dialogueOutlineFooter")
        footer.setStyleSheet(
            f"QFrame#dialogueOutlineFooter {{ border-image: none; background: {COLORS['highlight']}; "
            f"border-top: 1px solid {COLORS['rule']}; border-bottom-left-radius: 6px; border-bottom-right-radius: 6px; }}"
        )
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(4, 5, 4, 5)
        fl.setSpacing(3)

        add_font = ui_font(10, semibold=True)
        add_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
            f"padding: 2px 3px; min-height: 24px; min-width: 0px; "
            f"font-size: 10px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ background: {COLORS['gold_soft']}; border-color: {COLORS['cedar_dark']}; }}"
        )

        self.add_line_btn = QToolButton()
        self.add_line_btn.setFont(add_font)
        self.add_line_btn.setText("+ Line")
        self.add_line_btn.setStyleSheet(add_css)
        self.add_line_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.add_line_btn.setAccessibleName("Add a dialogue line")
        self.add_line_btn.clicked.connect(self._add_dialogue_line)
        fl.addWidget(self.add_line_btn, 5)

        self.add_choice_btn = QToolButton()
        self.add_choice_btn.setFont(add_font)
        self.add_choice_btn.setText("+ Choice")
        self.add_choice_btn.setStyleSheet(add_css)
        self.add_choice_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.add_choice_btn.setAccessibleName("Add a player choice")
        self.add_choice_btn.clicked.connect(self._add_choice_step)
        fl.addWidget(self.add_choice_btn, 7)

        self.add_scene_btn = QToolButton()
        self.add_scene_btn.setFont(add_font)
        self.add_scene_btn.setText("+ Scene")
        self.add_scene_btn.setStyleSheet(add_css)
        self.add_scene_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.add_scene_btn.setAccessibleName("Add another scene")
        self.add_scene_btn.clicked.connect(self.addSceneRequested.emit)
        fl.addWidget(self.add_scene_btn, 6)

        lay.addWidget(footer)
        return panel

    def _build_writing_desk(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("dialogueDeskPanel")
        frame.setMinimumWidth(0)
        frame.setStyleSheet(
            f"QFrame#dialogueDeskPanel {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 7px; }}"
        )
        outer = QVBoxLayout(frame)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.desk_stack = QStackedWidget()
        self._desk_pages: dict[str, int] = {}
        self._desk_pages["dialogue"] = self.desk_stack.addWidget(self._build_dialogue_editor_page())
        self._desk_pages["choice"] = self.desk_stack.addWidget(self._build_choice_editor_page())
        self._desk_pages["scene"] = self.desk_stack.addWidget(self._build_scene_summary_page())
        self._desk_pages["empty"] = self.desk_stack.addWidget(self._build_empty_or_silent_page())
        outer.addWidget(self.desk_stack, 1)
        return frame

    def _make_desk_scroll(self) -> tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet(f"QScrollArea {{ background: {COLORS['paper']}; border: none; }}")
        body = QWidget()
        body.setObjectName("dialogueDeskBody")
        body.setStyleSheet(f"QWidget#dialogueDeskBody {{ background: {COLORS['paper']}; }}")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(10, 6, 10, 8)
        lay.setSpacing(5)
        scroll.setWidget(body)
        return scroll, lay

    def _build_dialogue_editor_page(self) -> QWidget:
        scroll, lay = self._make_desk_scroll()

        # Top row: Speaker (characters only) + Style (Speech / Narration / Bubble / Banner / Split)
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        sp_col = QHBoxLayout()
        sp_col.setSpacing(5)
        sp_col.addWidget(label("Speaker", "fieldLabel"))
        self.speaker_combo = _compact_combo(QComboBox(), 6)
        self.speaker_combo.setMinimumWidth(104)
        self.speaker_combo.setAccessibleName("Dialogue line speaker")
        self.speaker_combo.currentIndexChanged.connect(self._on_speaker_changed)
        sp_col.addWidget(self.speaker_combo, 1)
        top_row.addLayout(sp_col, 3)

        st_col = QHBoxLayout()
        st_col.setSpacing(5)
        st_col.addWidget(label("Style", "fieldLabel"))
        self.style_combo = _compact_combo(QComboBox(), 6)
        self.style_combo.setMinimumWidth(98)
        self.style_combo.setAccessibleName("Dialogue line style")
        for key, caption in (
            ("speak", "Speech"),
            ("message", "Narration"),
            ("bubble", "Bubble"),
            ("banner", "Banner"),
            ("split_speak", "Split"),
        ):
            self.style_combo.addItem(caption, key)
        self.style_combo.currentIndexChanged.connect(self._on_style_changed)
        st_col.addWidget(self.style_combo, 1)
        top_row.addLayout(st_col, 2)
        lay.addLayout(top_row)

        self.main_composer = _DialogueComposeWidget(compact=False, show_preview_heading=True)
        self.main_composer.canonicalChanged.connect(self._on_dialogue_canonical_changed)
        lay.addWidget(self.main_composer)

        # Direct attribute aliases for clean caller & test ergonomics
        self.expression_bar = self.main_composer.expression_bar
        self.dialogue_edit = self.main_composer.text_edit
        self.raw_code_toggle = self.main_composer.raw_code_toggle
        self.fit_label = self.main_composer.fit_label
        self.autofix_btn = self.main_composer.autofix_btn
        self.preview = self.main_composer.preview

        self.split_hint_label = label(
            "Write one response per line matching each option from the previous split question.",
            "hint",
            True,
        )
        self.split_hint_label.setVisible(False)
        lay.addWidget(self.split_hint_label)

        lay.addStretch()
        return scroll

    def _build_choice_editor_page(self) -> QWidget:
        scroll, lay = self._make_desk_scroll()

        # Mode switcher: Quick reply | Story branch | More choice types
        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(6)

        pill_css = _pill_button_css()
        self.choice_mode_group = QButtonGroup(self)
        self.quick_reply_btn = QToolButton()
        self.quick_reply_btn.setText("Quick reply")
        self.quick_reply_btn.setCheckable(True)
        self.quick_reply_btn.setStyleSheet(pill_css)
        self.quick_reply_btn.setAccessibleName("Quick reply choice (inline answers that rejoin)")
        self.quick_reply_btn.clicked.connect(lambda: self._switch_choice_mode("quick_reply"))

        self.story_branch_btn = QToolButton()
        self.story_branch_btn.setText("Story branch")
        self.story_branch_btn.setCheckable(True)
        self.story_branch_btn.setStyleSheet(pill_css)
        self.story_branch_btn.setAccessibleName("Story branch choice (separate story paths)")
        self.story_branch_btn.clicked.connect(lambda: self._switch_choice_mode("branch"))

        self.choice_mode_group.addButton(self.quick_reply_btn)
        self.choice_mode_group.addButton(self.story_branch_btn)
        mode_row.addWidget(self.quick_reply_btn)
        mode_row.addWidget(self.story_branch_btn)

        self.more_choice_btn = QToolButton()
        self.more_choice_btn.setText("More choice types ▾")
        self.more_choice_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_choice_btn.setStyleSheet(pill_css)
        self.more_choice_btn.setAccessibleName("More choice types: conditional branch and split question")
        more_menu = QMenu(self.more_choice_btn)
        more_menu.addAction("Conditional branch (if story flag)", lambda: self._switch_choice_mode("conditional_branch"))
        more_menu.addAction("Split question (answers next line)", lambda: self._switch_choice_mode("set_split"))
        self.more_choice_btn.setMenu(more_menu)
        mode_row.addWidget(self.more_choice_btn)
        mode_row.addStretch()
        lay.addLayout(mode_row)

        # Question prompt (inline so Quick Reply box & wooden preview stay 100% above the fold!)
        self.prompt_host = QWidget()
        pl = QHBoxLayout(self.prompt_host)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)
        pl.addWidget(label("Question", "fieldLabel"))
        self.choice_prompt_edit = QLineEdit()
        self.choice_prompt_edit.setPlaceholderText("What question appears above the choices?")
        self.choice_prompt_edit.setAccessibleName("Choice question prompt")
        self.choice_prompt_edit.textEdited.connect(self._on_choice_prompt_edited)
        pl.addWidget(self.choice_prompt_edit, 1)
        lay.addWidget(self.prompt_host)

        # Conditional flag input
        self.cond_flag_host = QWidget()
        self.cond_flag_host.setVisible(False)
        cfl = QVBoxLayout(self.cond_flag_host)
        cfl.setContentsMargins(0, 0, 0, 0)
        cfl.setSpacing(4)
        cfl.addWidget(label("If story flag or past answer is set", "fieldLabel"))
        self.cond_flag_edit = QLineEdit()
        self.cond_flag_edit.setPlaceholderText("e.g. saw_pier_duet")
        self.cond_flag_edit.setAccessibleName("Condition flag or past choice ID")
        self.cond_flag_edit.textEdited.connect(self._on_cond_flag_edited)
        cfl.addWidget(self.cond_flag_edit)
        lay.addWidget(self.cond_flag_host)

        # Quick Reply pane (shares the EXACT same Expression Bar + formatting strip + live DialogueBoxPreview!)
        self.quick_pane = QFrame()
        self.quick_pane.setObjectName("quickReplyPane")
        self.quick_pane.setStyleSheet(
            f"QFrame#quickReplyPane {{ border-image: none; background: {COLORS['highlight']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 6px; }}"
            "QFrame#quickReplyPane QLabel { background: transparent; }"
        )
        ql = QVBoxLayout(self.quick_pane)
        ql.setContentsMargins(8, 5, 8, 6)
        ql.setSpacing(4)

        qh = QHBoxLayout()
        qh.addWidget(label("Player answers (2–8)", "fieldLabel"), 1)
        self.add_quick_opt_btn = button("+ Add answer", self._add_quick_option, "quiet")
        qh.addWidget(self.add_quick_opt_btn)
        self.remove_quick_opt_btn = button("Remove", self._remove_quick_option, "quiet")
        qh.addWidget(self.remove_quick_opt_btn)
        ql.addLayout(qh)

        self.quick_opt_list = QListWidget()
        self.quick_opt_list.setFixedHeight(46)
        self.quick_opt_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.quick_opt_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.quick_opt_list.setAccessibleName("Quick reply answer options")
        self.quick_opt_list.currentRowChanged.connect(self._on_quick_opt_selected)
        ql.addWidget(self.quick_opt_list)

        ans_row = QHBoxLayout()
        ans_row.setContentsMargins(0, 0, 0, 0)
        ans_row.setSpacing(6)
        ans_row.addWidget(label("Answer", "fieldLabel"))
        self.quick_label_edit = QLineEdit()
        self.quick_label_edit.setPlaceholderText("What the farmer says...")
        self.quick_label_edit.setAccessibleName("Selected answer wording")
        self.quick_label_edit.textEdited.connect(self._on_quick_opt_edited)
        ans_row.addWidget(self.quick_label_edit, 1)
        ql.addLayout(ans_row)

        # Multi-step preservation strip (visible when an answer has >1 sub-step or extra actions)
        self.quick_sub_host = QWidget()
        self.quick_sub_host.setVisible(False)
        qsl = QVBoxLayout(self.quick_sub_host)
        qsl.setContentsMargins(0, 0, 0, 0)
        qsl.setSpacing(4)
        qsh = QHBoxLayout()
        self.quick_sub_label = label("Reply steps (1)", "muted")
        qsh.addWidget(self.quick_sub_label, 1)
        qsh.addWidget(button("+ Step", self._add_quick_sub_step, "quiet"))
        qsh.addWidget(button("Remove step", self._remove_quick_sub_step, "quiet"))
        qsl.addLayout(qsh)
        self.quick_sub_list = QListWidget()
        self.quick_sub_list.setMaximumHeight(56)
        self.quick_sub_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.quick_sub_list.setAccessibleName("Reply sub-steps")
        self.quick_sub_list.currentRowChanged.connect(self._on_quick_sub_selected)
        qsl.addWidget(self.quick_sub_list)
        ql.addWidget(self.quick_sub_host)

        reply_meta = QHBoxLayout()
        reply_meta.setSpacing(6)
        reply_meta.addWidget(label("Speaker", "muted"))
        self.quick_speaker_combo = _compact_combo(QComboBox(), 8)
        self.quick_speaker_combo.setMinimumWidth(120)
        self.quick_speaker_combo.setAccessibleName("Quick reply speaker")
        self.quick_speaker_combo.currentIndexChanged.connect(self._on_quick_speaker_changed)
        reply_meta.addWidget(self.quick_speaker_combo, 1)

        reply_meta.addWidget(label("Friendship", "muted"))
        self.quick_pts_spin = QSpinBox()
        self.quick_pts_spin.setRange(-500, 500)
        self.quick_pts_spin.setSingleStep(25)
        self.quick_pts_spin.setSuffix(" pts")
        self.quick_pts_spin.setMinimumWidth(78)
        self.quick_pts_spin.setAccessibleName("Friendship points for this answer")
        install_wheel_guard(self.quick_pts_spin)
        self.quick_pts_spin.valueChanged.connect(self._on_quick_opt_edited)
        reply_meta.addWidget(self.quick_pts_spin)
        ql.addLayout(reply_meta)

        self.quick_composer = _DialogueComposeWidget(compact=True, show_preview_heading=False)
        self.quick_composer.canonicalChanged.connect(self._on_quick_reply_canonical_changed)
        # Share the "Character's reply" label row with "Show Stardew codes" so wooden preview fits above the fold!
        reply_hdr = QHBoxLayout()
        reply_hdr.setContentsMargins(0, 0, 0, 0)
        reply_hdr.setSpacing(6)
        reply_hdr.addWidget(label("Character's reply", "fieldLabel"), 1)
        self.quick_composer.raw_code_toggle.setParent(self.quick_pane)
        reply_hdr.addWidget(self.quick_composer.raw_code_toggle, 0, Qt.AlignmentFlag.AlignRight)
        self.quick_composer.preview_head_widget.setVisible(False)
        ql.addLayout(reply_hdr)
        ql.addWidget(self.quick_composer)

        # Direct attribute aliases for Quick Reply composer parity
        self.quick_expression_bar = self.quick_composer.expression_bar
        self.quick_reply_edit = self.quick_composer.text_edit
        self.quick_raw_code_toggle = self.quick_composer.raw_code_toggle
        self.quick_preview = self.quick_composer.preview
        lay.addWidget(self.quick_pane)

        # Story Branch pane (2-4 tabbed branch lanes)
        self.branch_pane = QFrame()
        self.branch_pane.setObjectName("storyBranchPane")
        self.branch_pane.setVisible(False)
        self.branch_pane.setStyleSheet(
            f"QFrame#storyBranchPane {{ border-image: none; background: {COLORS['highlight']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 6px; }}"
            "QFrame#storyBranchPane QLabel { background: transparent; }"
        )
        bl = QVBoxLayout(self.branch_pane)
        bl.setContentsMargins(12, 10, 12, 12)
        bl.setSpacing(8)

        bh = QHBoxLayout()
        self.branch_pane_heading = label("Story branch lanes (2–4)", "fieldLabel")
        bh.addWidget(self.branch_pane_heading, 1)
        self.add_branch_lane_btn = button("+ Add branch", self._add_branch_lane, "quiet")
        bh.addWidget(self.add_branch_lane_btn)
        bl.addLayout(bh)

        self.branch_tabs = QTabWidget()
        self.branch_tabs.setAccessibleName("Story branch lanes")
        bl.addWidget(self.branch_tabs)
        lay.addWidget(self.branch_pane)

        # Split Question pane
        self.split_pane = QFrame()
        self.split_pane.setObjectName("splitQuestionPane")
        self.split_pane.setVisible(False)
        self.split_pane.setStyleSheet(
            f"QFrame#splitQuestionPane {{ border-image: none; background: {COLORS['highlight']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 6px; }}"
            "QFrame#splitQuestionPane QLabel { background: transparent; }"
        )
        spl = QVBoxLayout(self.split_pane)
        spl.setContentsMargins(12, 10, 12, 12)
        spl.setSpacing(6)
        spl.addWidget(label("Split question answers (one per line)", "fieldLabel"))
        spl.addWidget(
            label(
                "Add a Split dialogue line right after this question with matching replies in the same order.",
                "hint",
                True,
            )
        )
        self.split_options_edit = QPlainTextEdit()
        self.split_options_edit.setMinimumHeight(96)
        self.split_options_edit.setPlaceholderText("Option 1\nOption 2")
        self.split_options_edit.setAccessibleName("Split question answer options")
        self.split_options_edit.textChanged.connect(self._on_split_options_edited)
        spl.addWidget(self.split_options_edit)
        lay.addWidget(self.split_pane)

        lay.addStretch()
        return scroll

    def _build_scene_summary_page(self) -> QWidget:
        scroll, lay = self._make_desk_scroll()

        card_frame = QFrame()
        card_frame.setObjectName("sceneHeaderSummaryCard")
        card_frame.setStyleSheet(
            f"QFrame#sceneHeaderSummaryCard {{ border-image: none; background: {COLORS['highlight']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 6px; }}"
            "QFrame#sceneHeaderSummaryCard QLabel { background: transparent; }"
        )
        cl = QVBoxLayout(card_frame)
        cl.setContentsMargins(16, 14, 16, 16)
        cl.setSpacing(8)

        head = QHBoxLayout()
        icon_lbl = QLabel()
        icon_lbl.setFixedSize(18, 18)
        icon_lbl.setPixmap(event_icon_pixmap("scene", 18))
        head.addWidget(icon_lbl)
        self.scene_card_title = label("Scene 1", "sectionTitle")
        head.addWidget(self.scene_card_title, 1)
        cl.addLayout(head)

        self.scene_card_details = label("", "muted", True)
        cl.addWidget(self.scene_card_details)

        btn_row = QHBoxLayout()
        self.edit_scene_mood_btn = button("Edit place or mood...", self._on_edit_scene_clicked, "primary")
        self.edit_scene_mood_btn.setIcon(event_icon("scene", 14, tone="light"))
        self.edit_scene_mood_btn.setIconSize(QSize(14, 14))
        btn_row.addWidget(self.edit_scene_mood_btn)
        btn_row.addStretch()
        cl.addLayout(btn_row)

        lay.addWidget(card_frame)
        lay.addStretch()
        return scroll

    def _build_empty_or_silent_page(self) -> QWidget:
        scroll, lay = self._make_desk_scroll()
        self.empty_title_lbl = label("Ready to write", "sectionTitle")
        self.empty_desc_lbl = label(
            "Select a line on the left, click + Line, or ask the AI Designer to draft dialogue.",
            "muted",
            True,
        )
        lay.addWidget(self.empty_title_lbl)
        lay.addWidget(self.empty_desc_lbl)

        btn_row = QHBoxLayout()
        self.edit_silent_step_btn = button(
            "Edit in Action && animation →",
            lambda: self.editSilentStepRequested.emit(self._cut_index, self._beat_index),
        )
        self.edit_silent_step_btn.setVisible(False)
        btn_row.addWidget(self.edit_silent_step_btn)

        self.empty_ai_btn = button("Draft dialogue with AI", self.askAiDialogueRequested.emit, "quiet")
        self.empty_ai_btn.setIcon(event_icon("sparkle", 13))
        self.empty_ai_btn.setIconSize(QSize(13, 13))
        btn_row.addWidget(self.empty_ai_btn)
        btn_row.addStretch()
        lay.addLayout(btn_row)

        lay.addStretch()
        return scroll

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        w = max(1, self.width())
        avail = max(400, w - 34)
        ratio = 0.33 if w < 720 else 0.35
        left_w = max(202, min(320, int(avail * ratio)))
        right_w = max(320, avail - left_w)
        self.splitter.setSizes([left_w, right_w])

    def highlighted_beat_id(self) -> str | None:
        return self._highlighted_beat_id

    def set_highlighted_beat(self, beat_id: str | None) -> None:
        """Apply a warm Stardew gold highlight to ``beat_id`` in the Script Outline for AI receipts."""
        self._highlighted_beat_id = (beat_id or "").strip() or None
        self._apply_outline_highlights()

    def _apply_outline_highlights(self) -> None:
        gold_bg = QBrush(QColor(COLORS["gold_soft"]))
        gold_fg = QBrush(QColor(COLORS["gold_ink"]))
        clear_brush = QBrush()
        for row, (kind, _g_idx, _b_idx, bid) in enumerate(self._outline_rows):
            item = self.outline_list.item(row)
            if item is None:
                continue
            if kind == "beat" and self._highlighted_beat_id and bid == self._highlighted_beat_id:
                item.setData(_HIGHLIGHT_BEAT_ROLE, True)
                item.setBackground(gold_bg)
                item.setForeground(gold_fg)
                self.outline_list.scrollToItem(item)
            else:
                item.setData(_HIGHLIGHT_BEAT_ROLE, False)
                item.setBackground(clear_brush)
                item.setForeground(clear_brush)
        self.outline_list.viewport().update()

    def load_event(
        self,
        event: StoryEvent,
        assets: EventAssetPack,
        *,
        character: dict[str, Any] | None = None,
        world: dict[str, Any] | None = None,
        portraits: Any = None,
        npc_name: str = "Character",
        farmer_name: str = "Farmer",
        farmer_gender: str = "female",
        cut_index: int = 0,
        beat_index: int = 0,
        branch_path: tuple = (),
    ) -> None:
        """Load ``event`` into Step 3 and select ``(cut_index, beat_index, branch_path)``."""
        self._loading = True
        try:
            self._event = event
            self._assets = assets or EventAssetPack()
            self._character = character if isinstance(character, dict) else {}
            self._world = world if isinstance(world, dict) else {}
            resolved_npc = str(self._character.get("name") or npc_name or "Character")
            self._npc_name = resolved_npc
            self._farmer_name = farmer_name or "Farmer"
            self._farmer_gender = "male" if farmer_gender == "male" else "female"
            self._portraits = self._normalize_portraits(portraits)
            self._branch_path = self._normalize_branch_path(event, branch_path)
            self._cut_index = max(0, int(cut_index))
            self._beat_index = int(beat_index)

            self._rebuild_branch_bar()
            self._rebuild_outline()
            self._sync_outline_selection_and_desk()
        finally:
            self._loading = False

    def select_item(self, cut_index: int, beat_index: int, branch_path: tuple = ()) -> None:
        """Select a specific scene header (``beat_index=-1``) or step cleanly."""
        if self._event is None:
            return
        self._loading = True
        try:
            new_bp = self._normalize_branch_path(self._event, branch_path)
            path_changed = new_bp != self._branch_path
            self._branch_path = new_bp
            self._cut_index = max(0, int(cut_index))
            self._beat_index = int(beat_index)
            if path_changed:
                self._rebuild_branch_bar()
                self._rebuild_outline()
            self._sync_outline_selection_and_desk()
        finally:
            self._loading = False

    def _normalize_portraits(self, portraits: Any) -> dict[str, list[QPixmap]]:
        out: dict[str, list[QPixmap]] = {}
        if portraits is None:
            return out
        if isinstance(portraits, dict):
            for key, src in portraits.items():
                out[str(key)] = _frames_from_portrait_source(src)
            return out
        out["$npc"] = _frames_from_portrait_source(portraits)
        return out

    def _normalize_branch_path(self, event: StoryEvent, raw_path: tuple) -> tuple[tuple[str, str], ...]:
        result: list[tuple[str, str]] = []
        for entry in (raw_path or ()):
            if isinstance(entry, tuple) and len(entry) >= 2:
                bid, lbl = str(entry[0]), str(entry[1])
            else:
                bid = str(entry)
                br = event.branches.get(bid)
                lbl = (br.name if br is not None and br.name else bid)
            if bid in event.branches:
                result.append((bid, lbl or bid))
        return tuple(result[:MAX_BRANCH_NESTING_DEPTH])

    def _actor_name(self, actor_id: str) -> str:
        if actor_id == "$npc":
            return self._npc_name
        if actor_id == "farmer":
            return self._farmer_name
        if actor_id.startswith("temp:"):
            ta = self._assets.get_temp_actor(actor_id)
            if ta is not None:
                return ta.display_name or ta.name or ta.slug
            return actor_id.removeprefix("temp:")
        return actor_id or self._npc_name

    def _active_branch(self) -> ChoiceBranch | None:
        if self._event is None or not self._branch_path:
            return None
        return self._event.branches.get(self._branch_path[-1][0])

    def _active_groups(self) -> list[tuple[str, SceneCut | None, list[Beat]]]:
        """Return ordered display groups ``(header_title, scene_or_None, beats)``."""
        if self._event is None:
            return []
        br = self._active_branch()
        if br is None:
            groups: list[tuple[str, SceneCut | None, list[Beat]]] = []
            for idx, sc in enumerate(self._event.scenes):
                place = self._scene_place_name(sc)
                groups.append((f"Scene {idx + 1} · {place}", sc, list(sc.beats)))
            return groups

        groups = []
        pending_beats: list[Beat] = []
        branch_title = self._branch_path[-1][1] if self._branch_path else (br.name or br.id)
        for seg in br.segments:
            if isinstance(seg, SceneCut):
                if pending_beats:
                    groups.append((f"Branch · {branch_title}", None, pending_beats))
                    pending_beats = []
                groups.append((f"Branch scene · {self._scene_place_name(seg)}", seg, list(seg.beats)))
            else:
                pending_beats.append(seg)
        if pending_beats or not groups:
            groups.append((f"Branch · {branch_title}", None, pending_beats))
        return groups

    def _scene_place_name(self, sc: SceneCut) -> str:
        if sc.name and sc.name.strip().lower() not in ("", "opening scene"):
            return sc.name.strip()
        if sc.map_ref.kind == "cutscene_map":
            cm = self._assets.get_cutscene_map(sc.map_ref.target_id)
            if cm is not None and (cm.name or cm.slug):
                return cm.name or cm.slug
        if sc.map_ref.kind == "world_location":
            for loc in getattr(self, "_world", {}).get("locations", []):
                if isinstance(loc, dict) and str(loc.get("internal_name") or "") == sc.map_ref.target_id:
                    return str(loc.get("name") or sc.map_ref.target_id)
        return location_name(sc.map_ref.target_id) or sc.map_ref.target_id or "Place"

    def _get_beat(self, cut_index: int, beat_index: int) -> Beat | None:
        groups = self._active_groups()
        if 0 <= cut_index < len(groups):
            beats = groups[cut_index][2]
            if 0 <= beat_index < len(beats):
                return beats[beat_index]
        return None

    def _replace_beats_in_group(self, cut_index: int, new_beats: list[Beat], description: str) -> StoryEvent | None:
        if self._event is None:
            return None
        br = self._active_branch()
        if br is None:
            scenes = list(self._event.scenes)
            if not (0 <= cut_index < len(scenes)):
                return None
            scenes[cut_index] = replace(scenes[cut_index], beats=tuple(new_beats))
            updated = replace(self._event, scenes=tuple(scenes))
        else:
            groups = self._active_groups()
            if not (0 <= cut_index < len(groups)):
                return None
            rebuilt_segments: list[Beat | SceneCut] = []
            for g_idx, (_title, sc_obj, g_beats) in enumerate(groups):
                target_beats = new_beats if g_idx == cut_index else g_beats
                if sc_obj is not None:
                    rebuilt_segments.append(replace(sc_obj, beats=tuple(target_beats)))
                else:
                    rebuilt_segments.extend(target_beats)
            new_br = replace(br, segments=tuple(rebuilt_segments))
            branches = dict(self._event.branches)
            branches[br.id] = new_br
            updated = replace(self._event, branches=branches)

        self._event = updated
        self.eventMutated.emit(updated, description)
        return updated

    def _available_speakers(self, current_actor: str = "$npc") -> list[tuple[str, str]]:
        """Characters ONLY — Narration/Banner/Bubble belong strictly in the Style dropdown."""
        opts: list[tuple[str, str]] = []
        seen: set[str] = set()

        def add(caption: str, aid: str) -> None:
            if aid not in seen:
                opts.append((caption, aid))
                seen.add(aid)

        add(self._npc_name, "$npc")
        if self._event is not None:
            for sc in self._event.scenes:
                for act in sc.actors:
                    if act.actor_id != "farmer":
                        add(self._actor_name(act.actor_id), act.actor_id)
        for ta in self._assets.temp_actors:
            tid = f"temp:{ta.id}"
            add(f"{ta.display_name or ta.name or ta.slug} (Cameo)", tid)
        if current_actor and current_actor not in seen and current_actor != "farmer" and not current_actor.startswith("__"):
            add(self._actor_name(current_actor), current_actor)
        return opts

    def _rebuild_branch_bar(self) -> None:
        _clear_layout(self.branch_bar_layout)
        has_branch = bool(self._branch_path)
        self.branch_bar.setVisible(has_branch)
        if not has_branch:
            return

        crumb_css = (
            f"QToolButton {{ border-image: none; background: transparent; border: none; "
            f"padding: 2px 4px; min-height: 18px; min-width: 0px; font-size: 11px; font-weight: 600; color: {COLORS['gold_ink']}; }}"
            f"QToolButton:hover {{ color: {COLORS['text']}; text-decoration: underline; }}"
        )
        root_btn = QToolButton()
        root_btn.setText("Main script")
        root_btn.setStyleSheet(crumb_css)
        root_btn.setAccessibleName("Return to main script")
        root_btn.clicked.connect(lambda: self._pop_branch_to(0))
        self.branch_bar_layout.addWidget(root_btn)

        for depth, (_bid, lbl) in enumerate(self._branch_path, 1):
            sep = label("›", "muted")
            self.branch_bar_layout.addWidget(sep)
            is_last = depth == len(self._branch_path)
            if is_last:
                cur_lbl = label(lbl, "fieldLabel")
                cur_lbl.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {COLORS['text']};")
                self.branch_bar_layout.addWidget(cur_lbl)
            else:
                b = QToolButton()
                b.setText(lbl)
                b.setStyleSheet(crumb_css)
                b.clicked.connect(lambda _=False, d=depth: self._pop_branch_to(d))
                self.branch_bar_layout.addWidget(b)
        self.branch_bar_layout.addStretch()

    def _pop_branch_to(self, keep_depth: int) -> None:
        if self._event is None:
            return
        self._branch_path = self._branch_path[: max(0, keep_depth)]
        self._cut_index = 0
        self._beat_index = 0
        self._rebuild_branch_bar()
        self._rebuild_outline()
        self._sync_outline_selection_and_desk()
        self.selectionChanged.emit(self._cut_index, self._beat_index, self._branch_path)

    def _summarize_outline_beat(self, number: int, beat: Beat) -> tuple[str, str]:
        anc = beat.anchor
        if isinstance(anc, DialogueAnchor):
            if anc.style == "message":
                snippet = clean_story_snippet(anc.text, farmer_name=self._farmer_name, max_len=36) or "…"
                return ("dialogue", f'{number}. Narrator — "{snippet}"')
            if anc.style == "banner":
                snippet = clean_story_snippet(anc.text, farmer_name=self._farmer_name, max_len=36) or "…"
                return ("dialogue", f'{number}. Banner — "{snippet}"')
            if anc.style == "split_speak":
                first = anc.split_texts[0] if anc.split_texts else ""
                snippet = clean_story_snippet(first, farmer_name=self._farmer_name, max_len=32) or "…"
                return ("dialogue", f'{number}. {self._actor_name(anc.actor)} (split) — "{snippet}"')
            snippet = clean_story_snippet(anc.text, farmer_name=self._farmer_name, max_len=36) or "…"
            return ("dialogue", f'{number}. {self._actor_name(anc.actor)} — "{snippet}"')

        bubble = _bubble_cue(beat)
        if bubble is not None:
            snippet = clean_story_snippet(bubble.text, farmer_name=self._farmer_name, max_len=32) or "…"
            return ("dialogue", f'{number}. {self._actor_name(bubble.actor)} (bubble) — "{snippet}"')

        if isinstance(anc, ChoiceAnchor):
            if anc.mode == "quick_reply":
                n = len(anc.quick_options)
                unit = "option" if n == 1 else "options"
                return ("choice", f"{number}. Choice ({n} {unit})")
            if anc.mode == "branch":
                n = len(anc.branch_options)
                unit = "path" if n == 1 else "paths"
                return ("choice", f"{number}. Story branch ({n} {unit})")
            if anc.mode == "conditional_branch":
                return ("choice", f"{number}. Conditional branch ({anc.condition_flag_or_answer or 'flag'})")
            return ("choice", f"{number}. Split question ({len(anc.split_options)} options)")

        if isinstance(anc, WalkAction):
            return ("walk", f"{number}. Walk — {self._actor_name(anc.actor)}")
        if isinstance(anc, PauseAnchor):
            return ("clock", f"{number}. Pause — {anc.duration_ms / 1000.0:.1f}s")
        if isinstance(anc, WaitMotionAnchor):
            return ("clock", f"{number}. Wait for movement")
        if isinstance(anc, FadeAnchor):
            direction = "to black" if anc.direction == "to_black" else "to clear"
            return ("lighting", f"{number}. Fade {direction}")
        if isinstance(anc, RawCommand):
            return ("code", f"{number}. Custom action")
        if beat.cues:
            first_cue = beat.cues[0]
            if isinstance(first_cue, SpriteAction):
                return ("pose", f"{number}. Pose — {self._actor_name(first_cue.actor)}")
            if isinstance(first_cue, PropAction):
                return ("prop", f"{number}. Prop or effect")
            if isinstance(first_cue, CameraAction):
                return ("camera", f"{number}. Camera move")
            if isinstance(first_cue, MoodAudioAction):
                return ("music", f"{number}. Sound or mood")
            if isinstance(first_cue, OutfitAction):
                return ("palette", f"{number}. Outfit change — {self._actor_name(first_cue.actor)}")
            if isinstance(first_cue, StoryEffect):
                return ("gift", f"{number}. Story reward or flag")
            if isinstance(first_cue, ActorMotion):
                return ("walk", f"{number}. Move — {self._actor_name(first_cue.actor)}")
            if isinstance(first_cue, TileAction):
                return ("scene", f"{number}. Map action")
            return ("sparkle", f"{number}. Stage action")
        return ("sparkle", f"{number}. Empty step")

    def _rebuild_outline(self) -> None:
        self._outline_rows.clear()
        show_silent = self.show_silent_check.isChecked()
        hidden_count = 0
        spoken_total = 0
        line_num = 0

        with QSignalBlocker(self.outline_list):
            self.outline_list.clear()
            for g_idx, (title, _sc_obj, beats) in enumerate(self._active_groups()):
                hdr_item = QListWidgetItem(event_icon("scene", 14), title)
                hdr_item.setFont(ui_font(12, bold=True))
                self.outline_list.addItem(hdr_item)
                self._outline_rows.append(("scene", g_idx, -1, ""))

                for b_idx, beat in enumerate(beats):
                    if _is_dialogue_or_choice(beat):
                        spoken_total += 1
                    elif not show_silent:
                        hidden_count += 1
                        continue
                    line_num += 1
                    icon_name, caption = self._summarize_outline_beat(line_num, beat)
                    item = QListWidgetItem(event_icon(icon_name, 14), caption)
                    item.setToolTip(caption)
                    self.outline_list.addItem(item)
                    self._outline_rows.append(("beat", g_idx, b_idx, beat.id))

        self.ask_ai_dialogue_btn.setVisible(spoken_total == 0)

        if hidden_count > 0 and not show_silent:
            unit = "step" if hidden_count == 1 else "steps"
            self.hidden_silent_note.setText(f"{hidden_count} silent action {unit} hidden")
            self.hidden_silent_note.setVisible(True)
        else:
            self.hidden_silent_note.setVisible(False)
        self._apply_outline_highlights()

    def _sync_outline_selection_and_desk(self) -> None:
        target_row = -1
        for idx, (_kind, g_idx, b_idx, _bid) in enumerate(self._outline_rows):
            if g_idx == self._cut_index and b_idx == self._beat_index:
                target_row = idx
                break

        if target_row < 0 and self._outline_rows:
            for idx, (kind, g_idx, b_idx, _bid) in enumerate(self._outline_rows):
                if kind == "beat" and g_idx == self._cut_index:
                    target_row = idx
                    self._beat_index = b_idx
                    break
        if target_row < 0 and self._outline_rows:
            for idx, (kind, g_idx, b_idx, _bid) in enumerate(self._outline_rows):
                if kind == "beat":
                    target_row = idx
                    self._cut_index = g_idx
                    self._beat_index = b_idx
                    break
        if target_row < 0 and self._outline_rows:
            target_row = 0
            _, self._cut_index, self._beat_index, _ = self._outline_rows[0]

        with QSignalBlocker(self.outline_list):
            if target_row >= 0:
                self.outline_list.setCurrentRow(target_row)

        self._sync_outline_action_buttons()
        self._load_active_desk()

    def _sync_outline_action_buttons(self) -> None:
        groups = self._active_groups()
        is_beat = (
            0 <= self._cut_index < len(groups)
            and 0 <= self._beat_index < len(groups[self._cut_index][2])
        )
        if not is_beat:
            self.move_up_btn.setEnabled(False)
            self.move_down_btn.setEnabled(False)
            self.delete_btn.setEnabled(False)
            return
        total = len(groups[self._cut_index][2])
        self.move_up_btn.setEnabled(self._beat_index > 0)
        self.move_down_btn.setEnabled(self._beat_index + 1 < total)
        self.delete_btn.setEnabled(True)

    def _on_show_silent_toggled(self, _checked: bool) -> None:
        self._rebuild_outline()
        self._sync_outline_selection_and_desk()

    def _on_outline_row_changed(self, row: int) -> None:
        if self._loading or not (0 <= row < len(self._outline_rows)):
            return
        _, g_idx, b_idx, _ = self._outline_rows[row]
        self._cut_index = g_idx
        self._beat_index = b_idx
        self._active_quick_opt_idx = 0
        self._active_quick_sub_idx = 0
        self._sync_outline_action_buttons()
        self._loading = True
        try:
            self._load_active_desk()
        finally:
            self._loading = False
        self.selectionChanged.emit(self._cut_index, self._beat_index, self._branch_path)

    def _insertion_target(self) -> tuple[int, int]:
        groups = self._active_groups()
        if not groups:
            return 0, 0
        g_idx = max(0, min(self._cut_index, len(groups) - 1))
        beats = groups[g_idx][2]
        if 0 <= self._beat_index < len(beats):
            return g_idx, self._beat_index + 1
        return g_idx, len(beats)

    def _add_dialogue_line(self) -> None:
        if self._event is None:
            return
        g_idx, insert_at = self._insertion_target()
        groups = self._active_groups()
        if not (0 <= g_idx < len(groups)):
            return
        beats = list(groups[g_idx][2])
        new_beat = Beat(
            id=str(uuid.uuid4()),
            anchor=DialogueAnchor(style="speak", actor="$npc", text=""),
        )
        beats.insert(insert_at, new_beat)
        self._cut_index = g_idx
        self._beat_index = insert_at
        self._replace_beats_in_group(g_idx, beats, "Add dialogue line")
        self._loading = True
        try:
            self._rebuild_outline()
            self._sync_outline_selection_and_desk()
        finally:
            self._loading = False
        self.selectionChanged.emit(self._cut_index, self._beat_index, self._branch_path)
        self.dialogue_edit.setFocus()

    def _add_choice_step(self) -> None:
        if self._event is None:
            return
        g_idx, insert_at = self._insertion_target()
        groups = self._active_groups()
        if not (0 <= g_idx < len(groups)):
            return
        beats = list(groups[g_idx][2])
        choice = ChoiceAnchor(
            mode="quick_reply",
            prompt="What do you say?",
            quick_options=(
                QuickReplyOption(
                    id=str(uuid.uuid4()),
                    label="I'd love that!",
                    beats=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text="Really? That makes me so happy!$h")),),
                ),
                QuickReplyOption(
                    id=str(uuid.uuid4()),
                    label="Maybe another time.",
                    beats=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text="Of course, no rush.")),),
                ),
            ),
        )
        beats.insert(insert_at, Beat(id=str(uuid.uuid4()), anchor=choice))
        self._cut_index = g_idx
        self._beat_index = insert_at
        self._active_quick_opt_idx = 0
        self._active_quick_sub_idx = 0
        self._replace_beats_in_group(g_idx, beats, "Add player choice")
        self._loading = True
        try:
            self._rebuild_outline()
            self._sync_outline_selection_and_desk()
        finally:
            self._loading = False
        self.selectionChanged.emit(self._cut_index, self._beat_index, self._branch_path)

    def _move_selected_beat(self, delta: int) -> None:
        groups = self._active_groups()
        if not (0 <= self._cut_index < len(groups)):
            return
        beats = list(groups[self._cut_index][2])
        if not (0 <= self._beat_index < len(beats)):
            return
        target = self._beat_index + delta
        if not (0 <= target < len(beats)):
            return
        beats[self._beat_index], beats[target] = beats[target], beats[self._beat_index]
        self._beat_index = target
        self._replace_beats_in_group(self._cut_index, beats, "Reorder script line")
        self._loading = True
        try:
            self._rebuild_outline()
            self._sync_outline_selection_and_desk()
        finally:
            self._loading = False
        self.selectionChanged.emit(self._cut_index, self._beat_index, self._branch_path)

    def _delete_selected_beat(self) -> None:
        groups = self._active_groups()
        if not (0 <= self._cut_index < len(groups)):
            return
        beats = list(groups[self._cut_index][2])
        if not (0 <= self._beat_index < len(beats)):
            return
        beats.pop(self._beat_index)
        self._beat_index = min(self._beat_index, len(beats) - 1) if beats else -1
        self._replace_beats_in_group(self._cut_index, beats, "Delete script line")
        self._loading = True
        try:
            self._rebuild_outline()
            self._sync_outline_selection_and_desk()
        finally:
            self._loading = False
        self.selectionChanged.emit(self._cut_index, self._beat_index, self._branch_path)

    def _load_active_desk(self) -> None:
        groups = self._active_groups()
        if not (0 <= self._cut_index < len(groups)):
            self.empty_title_lbl.setText("Ready to write")
            self.empty_desc_lbl.setText("Click + Line below to write the first line, or draft dialogue with AI.")
            self.edit_silent_step_btn.setVisible(False)
            self.empty_ai_btn.setVisible(True)
            self.desk_stack.setCurrentIndex(self._desk_pages["empty"])
            return

        if self._beat_index < 0:
            title, sc_obj, beats = groups[self._cut_index]
            self._load_scene_card(title, sc_obj, beats)
            return

        beat = self._get_beat(self._cut_index, self._beat_index)
        if beat is None:
            self.edit_silent_step_btn.setVisible(False)
            self.empty_ai_btn.setVisible(True)
            self.desk_stack.setCurrentIndex(self._desk_pages["empty"])
            return

        if isinstance(beat.anchor, DialogueAnchor):
            self._load_dialogue_desk(beat, beat.anchor)
        elif _bubble_cue(beat) is not None:
            self._load_bubble_desk(beat, _bubble_cue(beat))
        elif isinstance(beat.anchor, ChoiceAnchor):
            self._load_choice_desk(beat, beat.anchor)
        else:
            _, caption = self._summarize_outline_beat(self._beat_index + 1, beat)
            self.empty_title_lbl.setText(caption)
            self.empty_desc_lbl.setText(
                "This is a silent action moment. Direct walks, animations, outfits, props, and camera on Step 4."
            )
            self.edit_silent_step_btn.setVisible(True)
            self.empty_ai_btn.setVisible(False)
            self.desk_stack.setCurrentIndex(self._desk_pages["empty"])

    def _load_scene_card(self, title: str, sc_obj: SceneCut | None, beats: list[Beat]) -> None:
        self.scene_card_title.setText(title)
        spoken = sum(1 for b in beats if _is_dialogue_or_choice(b))
        if sc_obj is not None:
            place = self._scene_place_name(sc_obj)
            cast_n = len(sc_obj.actors)
            music = "Keep current music" if sc_obj.music == "continue" else ("Silence" if sc_obj.music == "none" else sc_obj.music)
            self.scene_card_details.setText(
                f"Place: {place} · {cast_n} in cast · {spoken} spoken/choice lines · Music: {music}"
            )
            self.edit_scene_mood_btn.setVisible(self._active_branch() is None)
        else:
            self.scene_card_details.setText(f"{spoken} spoken/choice lines in this branch.")
            self.edit_scene_mood_btn.setVisible(False)
        self.desk_stack.setCurrentIndex(self._desk_pages["scene"])

    def _on_edit_scene_clicked(self) -> None:
        if self._active_branch() is None:
            self.editSceneRequested.emit(self._cut_index)

    def _populate_speaker_combo(self, combo: QComboBox, selected_data: str) -> None:
        with QSignalBlocker(combo):
            combo.clear()
            for caption, aid in self._available_speakers(selected_data):
                combo.addItem(caption, aid)
            idx = combo.findData(selected_data)
            combo.setCurrentIndex(idx if idx >= 0 else 0)

    def _portraits_for_actor(self, actor_id: str) -> list[QPixmap]:
        if actor_id in self._portraits:
            return self._portraits[actor_id]
        if actor_id == "$npc":
            return self._portraits.get(self._npc_name, [])
        return []

    def _load_dialogue_desk(self, beat: Beat, anc: DialogueAnchor) -> None:
        is_narr = anc.style in ("message", "banner")
        self._populate_speaker_combo(self.speaker_combo, "$npc" if is_narr else (anc.actor or "$npc"))
        self.speaker_combo.setEnabled(not is_narr)
        with QSignalBlocker(self.style_combo):
            s_idx = self.style_combo.findData(anc.style)
            self.style_combo.setCurrentIndex(s_idx if s_idx >= 0 else 0)

        raw = "\n".join(anc.split_texts) if anc.style == "split_speak" else anc.text
        self.split_hint_label.setVisible(anc.style == "split_speak")

        show_portraits = (not is_narr) and anc.actor != "farmer"
        if anc.style == "message":
            speaker_display = "Narrator"
            frames: list[QPixmap] = []
        elif anc.style == "banner":
            speaker_display = "Banner"
            frames = []
        else:
            speaker_display = self._actor_name(anc.actor or "$npc")
            frames = self._portraits_for_actor(anc.actor or "$npc")

        self.main_composer.load_canonical(
            raw,
            speaker_display=speaker_display,
            portraits=frames,
            farmer_name=self._farmer_name,
            farmer_gender=self._farmer_gender,
            show_portraits=show_portraits,
            is_narration=is_narr or anc.actor == "farmer",
            split_mode=(anc.style == "split_speak"),
        )
        self.desk_stack.setCurrentIndex(self._desk_pages["dialogue"])

    def _load_bubble_desk(self, beat: Beat, bubble: ActorFx | None) -> None:
        if bubble is None:
            return
        self._populate_speaker_combo(self.speaker_combo, bubble.actor or "$npc")
        self.speaker_combo.setEnabled(True)
        with QSignalBlocker(self.style_combo):
            self.style_combo.setCurrentIndex(max(0, self.style_combo.findData("bubble")))
        self.split_hint_label.setVisible(False)
        self.main_composer.load_canonical(
            bubble.text,
            speaker_display=self._actor_name(bubble.actor or "$npc"),
            portraits=[],
            farmer_name=self._farmer_name,
            farmer_gender=self._farmer_gender,
            show_portraits=False,
            is_narration=False,
            split_mode=False,
        )
        self.desk_stack.setCurrentIndex(self._desk_pages["dialogue"])

    def _on_speaker_changed(self) -> None:
        if self._loading:
            return
        self._commit_dialogue_change()

    def _on_style_changed(self) -> None:
        if self._loading:
            return
        style = str(self.style_combo.currentData() or "speak")
        self.speaker_combo.setEnabled(style not in ("message", "banner"))
        self._commit_dialogue_change()

    def _on_dialogue_canonical_changed(self, _canonical: str) -> None:
        if not self._loading:
            self._commit_dialogue_change()

    def _commit_dialogue_change(self) -> None:
        beat = self._get_beat(self._cut_index, self._beat_index)
        if beat is None:
            return
        groups = self._active_groups()
        beats = list(groups[self._cut_index][2])

        style = str(self.style_combo.currentData() or "speak")
        actor = str(self.speaker_combo.currentData() or "$npc")
        raw = self.main_composer.canonical_text()

        if style == "bubble":
            existing_bubble = _bubble_cue(beat)
            other_cues = [c for c in beat.cues if existing_bubble is None or c.id != existing_bubble.id]
            bid = existing_bubble.id if existing_bubble is not None else str(uuid.uuid4())
            bubble = ActorFx(id=bid, effect="text_above_head", actor=actor, text=raw)
            updated_beat = replace(beat, cues=(*other_cues, bubble), anchor=None)
        else:
            old_anc = beat.anchor if isinstance(beat.anchor, DialogueAnchor) else None
            keep_expr = old_anc.expression if old_anc is not None else None
            keep_banner = old_anc.banner_color if old_anc is not None else 4
            # Only strip a standalone shout-bubble cue (beat.anchor is None); NEVER delete parallel shout-bubbles!
            existing_bubble = _bubble_cue(beat)
            if existing_bubble is not None:
                other_cues = [c for c in beat.cues if c.id != existing_bubble.id]
            else:
                other_cues = list(beat.cues)
            if style == "message":
                anc = DialogueAnchor(style="message", actor="farmer", text=raw, expression=keep_expr, banner_color=keep_banner)
            elif style == "banner":
                anc = DialogueAnchor(style="banner", actor="farmer", text=raw, expression=keep_expr, banner_color=keep_banner)
            elif style == "split_speak":
                lines = tuple(raw.splitlines()) or ("",)
                anc = DialogueAnchor(style="split_speak", actor=actor, split_texts=lines, expression=keep_expr, banner_color=keep_banner)
            else:
                anc = DialogueAnchor(style="speak", actor=actor, text=raw, expression=keep_expr, banner_color=keep_banner)
            updated_beat = replace(beat, cues=tuple(other_cues), anchor=anc)

        beats[self._beat_index] = updated_beat
        self._replace_beats_in_group(self._cut_index, beats, "Edit dialogue line")

        is_narr = style in ("message", "banner")
        self.speaker_combo.setEnabled(not is_narr)
        self.split_hint_label.setVisible(style == "split_speak")

        # Keep composer speaker & portrait strip synced live without resetting cursor
        show_portraits = style not in ("message", "banner", "bubble") and actor != "farmer"
        self.main_composer._show_portraits = show_portraits
        self.main_composer._is_narration = is_narr or actor == "farmer"
        self.main_composer._split_mode = style == "split_speak"
        self.main_composer._speaker_display = (
            "Narrator" if style == "message" else ("Banner" if style == "banner" else self._actor_name(actor))
        )
        self.main_composer._portrait_frames = self._portraits_for_actor(actor) if show_portraits else []
        self.main_composer.expression_bar.setVisible(show_portraits)
        if show_portraits:
            self.main_composer.expression_bar.set_portraits(self.main_composer._portrait_frames)
            self.main_composer._sync_expression_selection()
        self.main_composer._update_fit_and_preview()
        self._refresh_current_outline_item_text(updated_beat)

    def _refresh_current_outline_item_text(self, beat: Beat) -> None:
        row = self.outline_list.currentRow()
        if not (0 <= row < len(self._outline_rows)):
            return
        item = self.outline_list.item(row)
        if item is None:
            return
        line_num = sum(1 for k, _, _, _ in self._outline_rows[: row + 1] if k == "beat")
        icon_name, caption = self._summarize_outline_beat(line_num, beat)
        item.setIcon(event_icon(icon_name, 14))
        item.setText(caption)
        item.setToolTip(caption)

    def _load_choice_desk(self, beat: Beat, choice: ChoiceAnchor) -> None:
        with QSignalBlocker(self.quick_reply_btn), QSignalBlocker(self.story_branch_btn):
            self.quick_reply_btn.setChecked(choice.mode == "quick_reply")
            self.story_branch_btn.setChecked(choice.mode == "branch")

        if choice.mode == "conditional_branch":
            self.more_choice_btn.setText("Conditional branch ▾")
        elif choice.mode == "set_split":
            self.more_choice_btn.setText("Split question ▾")
        else:
            self.more_choice_btn.setText("More choice types ▾")

        self.prompt_host.setVisible(choice.mode != "conditional_branch")
        self.cond_flag_host.setVisible(choice.mode == "conditional_branch")
        with QSignalBlocker(self.choice_prompt_edit):
            self.choice_prompt_edit.setText(choice.prompt)
        with QSignalBlocker(self.cond_flag_edit):
            self.cond_flag_edit.setText(choice.condition_flag_or_answer)

        self.quick_pane.setVisible(choice.mode == "quick_reply")
        self.branch_pane.setVisible(choice.mode in ("branch", "conditional_branch"))
        self.split_pane.setVisible(choice.mode == "set_split")

        if choice.mode == "quick_reply":
            self._populate_quick_reply_pane(choice)
        elif choice.mode in ("branch", "conditional_branch"):
            self._populate_branch_tabs(choice)
        elif choice.mode == "set_split":
            with QSignalBlocker(self.split_options_edit):
                self.split_options_edit.setPlainText("\n".join(choice.split_options))

        self.desk_stack.setCurrentIndex(self._desk_pages["choice"])

    def _current_choice_beat(self) -> tuple[Beat, ChoiceAnchor] | None:
        beat = self._get_beat(self._cut_index, self._beat_index)
        if beat is None or not isinstance(beat.anchor, ChoiceAnchor):
            return None
        return beat, beat.anchor

    def _commit_choice_anchor(
        self,
        new_choice: ChoiceAnchor,
        description: str,
        *,
        new_branches: dict[str, ChoiceBranch] | None = None,
    ) -> None:
        pair = self._current_choice_beat()
        if pair is None or self._event is None:
            return
        beat, _ = pair
        if new_branches:
            branches = dict(self._event.branches)
            branches.update(new_branches)
            self._event = replace(self._event, branches=branches)
        groups = self._active_groups()
        beats = list(groups[self._cut_index][2])
        updated_beat = replace(beat, anchor=new_choice)
        beats[self._beat_index] = updated_beat
        self._replace_beats_in_group(self._cut_index, beats, description)
        self._refresh_current_outline_item_text(updated_beat)

    def _switch_choice_mode(self, mode: str) -> None:
        if self._loading:
            return
        pair = self._current_choice_beat()
        if pair is None or self._event is None:
            return
        beat, old = pair
        created: dict[str, ChoiceBranch] = {}
        if mode == "quick_reply":
            opts = old.quick_options or (
                QuickReplyOption(
                    id=str(uuid.uuid4()),
                    label="I'd love that!",
                    beats=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text="Really? That makes me so happy!$h")),),
                ),
                QuickReplyOption(
                    id=str(uuid.uuid4()),
                    label="Maybe another time.",
                    beats=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text="Of course, no rush.")),),
                ),
            )
            new_choice = ChoiceAnchor(mode="quick_reply", prompt=old.prompt or "What do you say?", quick_options=opts)
        elif mode == "branch":
            b_opts = old.branch_options
            if len(b_opts) < 2:
                b1, b2 = f"branch_{uuid.uuid4().hex[:8]}", f"branch_{uuid.uuid4().hex[:8]}"
                created[b1] = ChoiceBranch(
                    id=b1,
                    name="Stay a little longer",
                    segments=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text="I'm glad you stayed.$l")),),
                    rejoin=True,
                )
                created[b2] = ChoiceBranch(
                    id=b2,
                    name="Head back now",
                    segments=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text="Let's walk back together.")),),
                    rejoin=False,
                )
                b_opts = (
                    BranchOption(id=str(uuid.uuid4()), label="Stay a little longer", branch_id=b1),
                    BranchOption(id=str(uuid.uuid4()), label="Head back now", branch_id=b2),
                )
            new_choice = ChoiceAnchor(mode="branch", prompt=old.prompt or "What do you choose?", branch_options=b_opts)
        elif mode == "conditional_branch":
            t_id = old.if_true_branch_id
            if not t_id or t_id not in self._event.branches:
                t_id = f"cond_{uuid.uuid4().hex[:8]}"
                created[t_id] = ChoiceBranch(
                    id=t_id,
                    name="If condition is met",
                    segments=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text="I remembered what you told me!$h")),),
                    rejoin=True,
                )
            new_choice = ChoiceAnchor(
                mode="conditional_branch",
                condition_flag_or_answer=old.condition_flag_or_answer or "special_flag",
                if_true_branch_id=t_id,
                if_false_branch_id=old.if_false_branch_id,
            )
        else:
            splits = old.split_options if len(old.split_options) >= 2 else ("Option A", "Option B")
            new_choice = ChoiceAnchor(mode="set_split", prompt=old.prompt or "Pick one:", question_key="null", split_options=splits)

        self._commit_choice_anchor(new_choice, "Change choice type", new_branches=created or None)
        self._loading = True
        try:
            self._load_choice_desk(replace(beat, anchor=new_choice), new_choice)
        finally:
            self._loading = False

    def _on_choice_prompt_edited(self, text: str) -> None:
        if self._loading:
            return
        pair = self._current_choice_beat()
        if pair is None:
            return
        self._commit_choice_anchor(replace(pair[1], prompt=text), "Edit choice prompt")

    def _on_cond_flag_edited(self, text: str) -> None:
        if self._loading:
            return
        pair = self._current_choice_beat()
        if pair is None:
            return
        self._commit_choice_anchor(replace(pair[1], condition_flag_or_answer=text.strip()), "Edit condition flag")

    def _on_split_options_edited(self) -> None:
        if self._loading:
            return
        pair = self._current_choice_beat()
        if pair is None:
            return
        lines = tuple(ln.strip() for ln in self.split_options_edit.toPlainText().splitlines() if ln.strip())
        self._commit_choice_anchor(replace(pair[1], split_options=lines), "Edit split options")

    # Quick Reply lossless sub-beat editing with shared _DialogueComposeWidget
    def _populate_quick_reply_pane(self, choice: ChoiceAnchor) -> None:
        with QSignalBlocker(self.quick_opt_list):
            self.quick_opt_list.clear()
            for idx, opt in enumerate(choice.quick_options):
                self.quick_opt_list.addItem(f"{chr(65 + idx)}. {opt.label or '(Option)'}")
        if choice.quick_options:
            self._active_quick_opt_idx = max(0, min(self._active_quick_opt_idx, len(choice.quick_options) - 1))
            with QSignalBlocker(self.quick_opt_list):
                self.quick_opt_list.setCurrentRow(self._active_quick_opt_idx)
            self._load_quick_option_fields(choice.quick_options[self._active_quick_opt_idx])
        self.add_quick_opt_btn.setEnabled(len(choice.quick_options) < MAX_QUICK_REPLY_OPTIONS)
        self.remove_quick_opt_btn.setEnabled(len(choice.quick_options) > 2)

    def _describe_quick_sub_beat(self, idx: int, beat: Beat) -> str:
        anc = beat.anchor
        extra = f" (+{len(beat.cues)} action)" if beat.cues else ""
        if isinstance(anc, DialogueAnchor):
            snippet = clean_story_snippet(anc.text, farmer_name=self._farmer_name, max_len=28) or "(empty)"
            return f"{idx + 1}. {self._actor_name(anc.actor)}: {snippet}{extra}"
        if isinstance(anc, PauseAnchor):
            return f"{idx + 1}. Pause {anc.duration_ms / 1000.0:.1f}s{extra}"
        if anc is not None:
            return f"{idx + 1}. {anc.kind.replace('_', ' ').title()}{extra}"
        return f"{idx + 1}. Stage action{extra}"

    def _load_quick_option_fields(self, opt: QuickReplyOption) -> None:
        first_dlg = next((i for i, b in enumerate(opt.beats) if isinstance(b.anchor, DialogueAnchor)), 0)
        if not (0 <= self._active_quick_sub_idx < len(opt.beats)):
            self._active_quick_sub_idx = first_dlg

        has_complex = len(opt.beats) > 1 or any(
            not isinstance(c, StoryEffect) or c.mode != "friendship"
            for b in opt.beats for c in b.cues
        )
        self.quick_sub_host.setVisible(has_complex)
        self.quick_sub_label.setText(f"Reply steps ({len(opt.beats)})")
        with QSignalBlocker(self.quick_sub_list):
            self.quick_sub_list.clear()
            for idx, b in enumerate(opt.beats):
                self.quick_sub_list.addItem(self._describe_quick_sub_beat(idx, b))
            if opt.beats:
                self.quick_sub_list.setCurrentRow(self._active_quick_sub_idx)

        active_beat = opt.beats[self._active_quick_sub_idx] if opt.beats else None
        active_dlg = active_beat.anchor if (active_beat is not None and isinstance(active_beat.anchor, DialogueAnchor)) else None
        speaker = active_dlg.actor if active_dlg is not None else "$npc"
        reply_text = active_dlg.text if active_dlg is not None else ""
        pts = sum(
            c.amount
            for b in opt.beats
            for c in b.cues
            if isinstance(c, StoryEffect) and c.mode == "friendship"
        )

        with (
            QSignalBlocker(self.quick_label_edit),
            QSignalBlocker(self.quick_speaker_combo),
            QSignalBlocker(self.quick_pts_spin),
        ):
            self.quick_label_edit.setText(opt.label)
            self._populate_speaker_combo(self.quick_speaker_combo, speaker)
            self.quick_pts_spin.setValue(pts)
            can_edit = active_beat is None or isinstance(active_beat.anchor, (DialogueAnchor, type(None)))
            self.quick_speaker_combo.setEnabled(can_edit)

        self.quick_composer.set_enabled_editing(can_edit)
        self.quick_composer.load_canonical(
            reply_text,
            speaker_display=self._actor_name(speaker),
            portraits=self._portraits_for_actor(speaker),
            farmer_name=self._farmer_name,
            farmer_gender=self._farmer_gender,
            show_portraits=(speaker != "farmer"),
            is_narration=(speaker == "farmer"),
            split_mode=False,
        )

    def _on_quick_opt_selected(self, row: int) -> None:
        if self._loading:
            return
        pair = self._current_choice_beat()
        if pair is None:
            return
        opts = pair[1].quick_options
        if 0 <= row < len(opts):
            self._active_quick_opt_idx = row
            self._active_quick_sub_idx = next(
                (i for i, b in enumerate(opts[row].beats) if isinstance(b.anchor, DialogueAnchor)),
                0,
            )
            self._load_quick_option_fields(opts[row])

    def _on_quick_sub_selected(self, row: int) -> None:
        if self._loading:
            return
        pair = self._current_choice_beat()
        if pair is None:
            return
        opts = pair[1].quick_options
        if 0 <= self._active_quick_opt_idx < len(opts):
            opt = opts[self._active_quick_opt_idx]
            if 0 <= row < len(opt.beats):
                self._active_quick_sub_idx = row
                self._load_quick_option_fields(opt)

    def _add_quick_sub_step(self) -> None:
        pair = self._current_choice_beat()
        if pair is None:
            return
        choice = pair[1]
        opts = list(choice.quick_options)
        if not (0 <= self._active_quick_opt_idx < len(opts)):
            return
        old = opts[self._active_quick_opt_idx]
        new_sub = Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text=""))
        opts[self._active_quick_opt_idx] = replace(old, beats=(*old.beats, new_sub))
        self._active_quick_sub_idx = len(old.beats)
        new_choice = replace(choice, quick_options=tuple(opts))
        self._commit_choice_anchor(new_choice, "Add reply step")
        self._load_quick_option_fields(opts[self._active_quick_opt_idx])

    def _remove_quick_sub_step(self) -> None:
        pair = self._current_choice_beat()
        if pair is None:
            return
        choice = pair[1]
        opts = list(choice.quick_options)
        if not (0 <= self._active_quick_opt_idx < len(opts)):
            return
        old = opts[self._active_quick_opt_idx]
        if len(old.beats) <= 1 or not (0 <= self._active_quick_sub_idx < len(old.beats)):
            return
        beats = tuple(b for i, b in enumerate(old.beats) if i != self._active_quick_sub_idx)
        opts[self._active_quick_opt_idx] = replace(old, beats=beats)
        self._active_quick_sub_idx = max(0, self._active_quick_sub_idx - 1)
        new_choice = replace(choice, quick_options=tuple(opts))
        self._commit_choice_anchor(new_choice, "Remove reply step")
        self._load_quick_option_fields(opts[self._active_quick_opt_idx])

    def _on_quick_speaker_changed(self) -> None:
        if self._loading:
            return
        speaker = str(self.quick_speaker_combo.currentData() or "$npc")
        self.quick_composer._speaker_display = self._actor_name(speaker)
        self.quick_composer._portrait_frames = self._portraits_for_actor(speaker)
        self.quick_composer._show_portraits = speaker != "farmer"
        self.quick_composer.expression_bar.setVisible(speaker != "farmer")
        if speaker != "farmer":
            self.quick_composer.expression_bar.set_portraits(self.quick_composer._portrait_frames)
            self.quick_composer._sync_expression_selection()
        self.quick_composer._update_fit_and_preview()
        self._on_quick_opt_edited()

    def _on_quick_reply_canonical_changed(self, _canonical: str) -> None:
        if not self._loading:
            self._on_quick_opt_edited()

    def _on_quick_opt_edited(self, *_args) -> None:
        if self._loading:
            return
        pair = self._current_choice_beat()
        if pair is None:
            return
        choice = pair[1]
        opts = list(choice.quick_options)
        if not (0 <= self._active_quick_opt_idx < len(opts)):
            return
        old = opts[self._active_quick_opt_idx]
        lbl = self.quick_label_edit.text()
        speaker = str(self.quick_speaker_combo.currentData() or "$npc")
        reply = self.quick_composer.canonical_text()
        pts = self.quick_pts_spin.value()

        sub_beats = list(old.beats)
        if not sub_beats:
            cues = (StoryEffect(id=str(uuid.uuid4()), mode="friendship", actor="$npc", amount=pts),) if pts != 0 else ()
            if reply.strip() or cues:
                sub_beats.append(
                    Beat(
                        id=str(uuid.uuid4()),
                        cues=cues,
                        anchor=DialogueAnchor(style="speak", actor=speaker, text=reply) if reply.strip() else None,
                    )
                )
        else:
            target_idx = max(0, min(self._active_quick_sub_idx, len(sub_beats) - 1))
            tb = sub_beats[target_idx]
            if isinstance(tb.anchor, DialogueAnchor):
                sub_beats[target_idx] = replace(tb, anchor=replace(tb.anchor, actor=speaker, text=reply))
            elif tb.anchor is None and reply.strip():
                sub_beats[target_idx] = replace(
                    tb,
                    anchor=DialogueAnchor(style="speak", actor=speaker, text=reply),
                )

            existing_pts = sum(
                c.amount
                for b in sub_beats
                for c in b.cues
                if isinstance(c, StoryEffect) and c.mode == "friendship"
            )
            if pts != existing_pts:
                fr_loc: tuple[int, int] | None = None
                for bi, b in enumerate(sub_beats):
                    for ci, c in enumerate(b.cues):
                        if isinstance(c, StoryEffect) and c.mode == "friendship":
                            fr_loc = (bi, ci)
                            break
                    if fr_loc is not None:
                        break
                if fr_loc is not None:
                    bi, ci = fr_loc
                    other_pts = sum(
                        c.amount
                        for bi2, b in enumerate(sub_beats)
                        for ci2, c in enumerate(b.cues)
                        if isinstance(c, StoryEffect) and c.mode == "friendship" and (bi2, ci2) != fr_loc
                    )
                    delta_target = pts - other_pts
                    cues_list = list(sub_beats[bi].cues)
                    if delta_target == 0:
                        cues_list.pop(ci)
                    else:
                        fr_cue = cues_list[ci]
                        assert isinstance(fr_cue, StoryEffect)
                        cues_list[ci] = replace(fr_cue, amount=delta_target)
                    sub_beats[bi] = replace(sub_beats[bi], cues=tuple(cues_list))
                elif pts != 0:
                    b0 = sub_beats[target_idx]
                    sub_beats[target_idx] = replace(
                        b0,
                        cues=(*b0.cues, StoryEffect(id=str(uuid.uuid4()), mode="friendship", actor="$npc", amount=pts)),
                    )

        opts[self._active_quick_opt_idx] = QuickReplyOption(id=old.id, label=lbl, beats=tuple(sub_beats))
        with QSignalBlocker(self.quick_opt_list):
            item = self.quick_opt_list.item(self._active_quick_opt_idx)
            if item is not None:
                item.setText(f"{chr(65 + self._active_quick_opt_idx)}. {lbl or '(Option)'}")
        with QSignalBlocker(self.quick_sub_list):
            if 0 <= self._active_quick_sub_idx < len(sub_beats):
                s_item = self.quick_sub_list.item(self._active_quick_sub_idx)
                if s_item is not None:
                    s_item.setText(self._describe_quick_sub_beat(self._active_quick_sub_idx, sub_beats[self._active_quick_sub_idx]))

        self._commit_choice_anchor(replace(choice, quick_options=tuple(opts)), "Edit quick reply")

    def _add_quick_option(self) -> None:
        pair = self._current_choice_beat()
        if pair is None:
            return
        choice = pair[1]
        if len(choice.quick_options) >= MAX_QUICK_REPLY_OPTIONS:
            return
        idx = len(choice.quick_options) + 1
        new_opt = QuickReplyOption(
            id=str(uuid.uuid4()),
            label=f"Option {idx}",
            beats=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text="Thank you!$h")),),
        )
        new_choice = replace(choice, quick_options=(*choice.quick_options, new_opt))
        self._active_quick_opt_idx = len(new_choice.quick_options) - 1
        self._active_quick_sub_idx = 0
        self._commit_choice_anchor(new_choice, "Add quick reply option")
        self._populate_quick_reply_pane(new_choice)

    def _remove_quick_option(self) -> None:
        pair = self._current_choice_beat()
        if pair is None:
            return
        choice = pair[1]
        if len(choice.quick_options) <= 2:
            return
        opts = tuple(o for i, o in enumerate(choice.quick_options) if i != self._active_quick_opt_idx)
        self._active_quick_opt_idx = max(0, self._active_quick_opt_idx - 1)
        self._active_quick_sub_idx = 0
        new_choice = replace(choice, quick_options=opts)
        self._commit_choice_anchor(new_choice, "Remove quick reply option")
        self._populate_quick_reply_pane(new_choice)

    # Story Branch & Conditional Branch tabbed lanes
    def _populate_branch_tabs(self, choice: ChoiceAnchor) -> None:
        prev_tab = self.branch_tabs.currentIndex()
        self.branch_tabs.clear()
        if self._event is None:
            return

        if choice.mode == "conditional_branch":
            self.branch_pane_heading.setText("Conditional paths")
            self.add_branch_lane_btn.setVisible(False)
            pairs = [("If condition is met", choice.if_true_branch_id)]
            if choice.if_false_branch_id:
                pairs.append(("Otherwise", choice.if_false_branch_id))
            for caption, bid in pairs:
                tab_w = self._build_branch_tab_widget(caption, bid, editable_label=False, opt_idx=-1)
                self.branch_tabs.addTab(tab_w, caption)
        else:
            self.branch_pane_heading.setText("Story branch lanes (2–4)")
            self.add_branch_lane_btn.setVisible(True)
            self.add_branch_lane_btn.setEnabled(len(choice.branch_options) < 4)
            for idx, opt in enumerate(choice.branch_options):
                tab_title = (opt.label or f"Branch {idx + 1}")[:22]
                tab_w = self._build_branch_tab_widget(opt.label, opt.branch_id, editable_label=True, opt_idx=idx)
                self.branch_tabs.addTab(tab_w, tab_title)

        if 0 <= prev_tab < self.branch_tabs.count():
            self.branch_tabs.setCurrentIndex(prev_tab)

    def _build_branch_tab_widget(
        self,
        label_text: str,
        branch_id: str,
        *,
        editable_label: bool,
        opt_idx: int,
    ) -> QWidget:
        tab = QWidget()
        tl = QVBoxLayout(tab)
        tl.setContentsMargins(10, 10, 10, 10)
        tl.setSpacing(10)

        br = self._event.branches.get(branch_id) if self._event is not None else None
        branch_name = (br.name if br is not None and br.name else label_text) or branch_id

        if editable_label:
            tl.addWidget(label("Choice button wording", "fieldLabel"))
            ed = QLineEdit(label_text)
            ed.setAccessibleName(f"Branch {opt_idx + 1} wording")
            ed.textEdited.connect(lambda txt, i=opt_idx: self._rename_branch_option(i, txt))
            tl.addWidget(ed)

        seg_count = len(br.segments) if br is not None else 0
        unit = "step" if seg_count == 1 else "steps"
        tl.addWidget(label(f"Contains {seg_count} {unit} in this story path.", "muted"))

        open_row = QHBoxLayout()
        open_btn = button(
            "Open branch lines →",
            lambda _=False, b=branch_id, l=label_text: self._enter_branch(b, l or branch_name),
            "primary",
        )
        open_btn.setAccessibleName(f"Open lines inside {branch_name}")
        open_btn.setEnabled(len(self._branch_path) < MAX_BRANCH_NESTING_DEPTH and br is not None)
        open_row.addWidget(open_btn)
        open_row.addStretch()
        tl.addLayout(open_row)

        if br is not None:
            tl.addWidget(label("After this branch finishes", "fieldLabel"))
            rejoin_radio = QRadioButton("Rejoin main story")
            end_radio = QRadioButton("End event here")
            rejoin_radio.setChecked(bool(br.rejoin))
            end_radio.setChecked(not br.rejoin)

            aftermath_row = QWidget()
            al = QHBoxLayout(aftermath_row)
            al.setContentsMargins(16, 2, 0, 2)
            al.setSpacing(8)
            end_summary = f"Ending: {br.end_behavior.kind.replace('_', ' ')}"
            if br.end_behavior.return_location:
                end_summary += f" · Return to {location_name(br.end_behavior.return_location)}"
            al.addWidget(label(end_summary, "muted", True), 1)
            rew_btn = button(
                "Ending && rewards...",
                lambda _=False, b=branch_id, n=branch_name: self.openBranchAftermathRequested.emit(b, n),
            )
            rew_btn.setIcon(event_icon("gift", 13))
            rew_btn.setAccessibleName(f"Edit ending and rewards for {branch_name}")
            al.addWidget(rew_btn)
            aftermath_row.setVisible(not br.rejoin)

            def _on_rejoin_toggled(checked: bool, bid: str = branch_id, box: QWidget = aftermath_row) -> None:
                box.setVisible(not checked)
                self._set_branch_rejoin(bid, checked)

            rejoin_radio.toggled.connect(_on_rejoin_toggled)
            tl.addWidget(rejoin_radio)
            tl.addWidget(end_radio)
            tl.addWidget(aftermath_row)

        tl.addStretch()
        return tab

    def _enter_branch(self, branch_id: str, label_text: str) -> None:
        if self._event is None or branch_id not in self._event.branches:
            return
        if len(self._branch_path) >= MAX_BRANCH_NESTING_DEPTH:
            return
        self._branch_path = (*self._branch_path, (branch_id, label_text or branch_id))
        self._cut_index = 0
        self._beat_index = 0
        self._loading = True
        try:
            self._rebuild_branch_bar()
            self._rebuild_outline()
            self._sync_outline_selection_and_desk()
        finally:
            self._loading = False
        self.selectionChanged.emit(self._cut_index, self._beat_index, self._branch_path)

    def _rename_branch_option(self, opt_idx: int, new_label: str) -> None:
        pair = self._current_choice_beat()
        if pair is None:
            return
        choice = pair[1]
        opts = list(choice.branch_options)
        if 0 <= opt_idx < len(opts):
            opts[opt_idx] = replace(opts[opt_idx], label=new_label)
            if opt_idx < self.branch_tabs.count():
                self.branch_tabs.setTabText(opt_idx, (new_label or f"Branch {opt_idx + 1}")[:22])
            self._commit_choice_anchor(replace(choice, branch_options=tuple(opts)), "Rename branch option")

    def _set_branch_rejoin(self, branch_id: str, rejoin: bool) -> None:
        if self._loading or self._event is None or branch_id not in self._event.branches:
            return
        branches = dict(self._event.branches)
        branches[branch_id] = replace(branches[branch_id], rejoin=bool(rejoin))
        self._event = replace(self._event, branches=branches)
        self.eventMutated.emit(self._event, "Update branch ending mode")

    def _add_branch_lane(self) -> None:
        pair = self._current_choice_beat()
        if pair is None or self._event is None:
            return
        choice = pair[1]
        if len(choice.branch_options) >= 4:
            return
        idx = len(choice.branch_options) + 1
        bid = f"branch_{uuid.uuid4().hex[:8]}"
        new_br = ChoiceBranch(
            id=bid,
            name=f"Option {idx}",
            segments=(Beat(id=str(uuid.uuid4()), anchor=DialogueAnchor(style="speak", actor="$npc", text="I understand.")),),
            rejoin=True,
        )
        new_opt = BranchOption(id=str(uuid.uuid4()), label=f"Option {idx}", branch_id=bid)
        new_choice = replace(choice, branch_options=(*choice.branch_options, new_opt))
        self._commit_choice_anchor(new_choice, "Add story branch lane", new_branches={bid: new_br})
        self._populate_branch_tabs(new_choice)
        self.branch_tabs.setCurrentIndex(self.branch_tabs.count() - 1)
