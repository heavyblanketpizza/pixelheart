"""Unified human-first Stardew dialogue composer shared across MEETC#TE authoring studios.

Translates canonical Stardew Valley 1.6 syntax (``@``, ``$h``/``$s``/``$a``/``$u``/``$l``/``$0..$15``,
``#$b#``, ``#$e#``, ``${male^female}$``, ``<``) into clean human prose via
``meetcute_core.dialogue_codec``, pairs it with a real-portraits-only wrapping
expression picker and live wooden ``DialogueBoxPreview``, and automatically
switches to safe raw code view for branching control tags (``$q``/``$r``/``$p``/``$y``).
"""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Literal

from PySide6.QtCore import QPoint, QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPlainTextEdit,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.dialogue_codec import (
    FARMER_TOKEN,
    HEART_TOKEN,
    NEXT_TALK_MARKER,
    PAGE_BREAK_MARKER,
    box_index_at_cursor,
    decode_dialogue_for_editor,
    emotion_code_to_index,
    encode_dialogue_from_editor,
    has_raw_control_tags,
    normalize_emotion_code,
    split_human_boxes,
)
from meetcute_core.dialogue_pages import BOX_LINES, EMOTIONS, dialogue_pages, set_emotion
from meetcute_core.story_compiler import validate_dialogue_text
from .dialogue_tools import (
    DialogueBoxPreview,
    active_emotion_index,
    cursor_box_index,
    portrait_frames,
)
from .events.icons import event_icon_pixmap
from .skin import COLORS, ui_font
from .widgets import button, label

ComposerProfile = Literal["event", "standard", "gift", "quest_reaction"]
COMPOSER_PROFILES: tuple[ComposerProfile, ...] = ("event", "standard", "gift", "quest_reaction")

_EMOTION_LABELS_BY_CODE: dict[str, str] = {
    "": "Neutral",
    **{em.command: em.label for em in EMOTIONS},
}
_PORTRAIT_NUM_RE = re.compile(r"\$(\d+)(?!\d)")
_INLINE_GENDER_RE = re.compile(r"\$\{([^{}]+)\}\$")
_PREVIEW_Q_RE = re.compile(r"#?\$q\s+[^#]*#(.*)", re.DOTALL)
_PREVIEW_R_SPLIT_RE = re.compile(r"#?\$r\s+[^#]*#")
_PREVIEW_P_RE = re.compile(r"#?\$p\s+[^#]*#([^|]*)(?:\|(.*))?", re.DOTALL)
_PREVIEW_Y_RE = re.compile(r"#?\$y\s+'([^']*)'")
_PREVIEW_STRAY_CTRL_RE = re.compile(r"#?\$(?:[cd]\s+[^#]+#|k(?=\s|#|\Z))")


def _format_preview_dialogue(raw_text: str, *, farmer_name: str, farmer_gender: str) -> str:
    """Resolve inline gender switches, farmer tokens, and branching tags cleanly for wooden box preview."""
    text = raw_text or ""
    if not text:
        return ""

    # 1. Clean Stardew branching control prefixes ($q/$r/$p/$y) without eating standard breaks (#$b#/#$e#).
    y_match = _PREVIEW_Y_RE.search(text)
    if y_match is not None:
        parts = [p.strip() for p in y_match.group(1).split("_") if p.strip()]
        text = parts[0] if parts else text
    else:
        q_match = _PREVIEW_Q_RE.search(text)
        if q_match is not None:
            prefix = text[: q_match.start()].strip()
            segments = _PREVIEW_R_SPLIT_RE.split(q_match.group(1))
            prompt = segments[0].strip()
            options = [seg.strip() for seg in segments[1:] if seg.strip()]
            spoken = " ".join(part for part in (prefix, prompt) if part).strip()
            text = spoken if spoken else ("\n".join(options) if options else "")
        elif "$r" in text:
            segments = _PREVIEW_R_SPLIT_RE.split(text)
            prompt = segments[0].strip()
            options = [seg.strip() for seg in segments[1:] if seg.strip()]
            text = prompt if prompt else "\n".join(options)
        else:
            p_match = _PREVIEW_P_RE.search(text)
            if p_match is not None:
                chosen = (p_match.group(1) or "").strip() or (p_match.group(2) or "").strip()
                text = (text[: p_match.start()] + chosen).strip()

    text = _PREVIEW_STRAY_CTRL_RE.sub("", text).strip()

    # 2. Resolve inline ${male^female}$ switches cleanly per farmer_gender.
    want_male = str(farmer_gender).lower() == "male"

    def _pick_inline_gender(match: re.Match[str]) -> str:
        parts = [p.strip() for p in re.split(r"[\^\u00a6]", match.group(1))]
        if len(parts) < 2:
            return match.group(0)
        return parts[0] if want_male else parts[1]

    text = _INLINE_GENDER_RE.sub(_pick_inline_gender, text)

    # 3. Resolve full-line male^female only when an unbraced caret remains outside {...}.
    if "^" in text and "${" not in text:
        male_part, female_part = text.split("^", 1)
        text = male_part if want_male else female_part

    return text.replace("@", farmer_name)


def _clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


def _pixmap_has_artwork(pixmap: QPixmap | None) -> bool:
    """Return True when ``pixmap`` contains at least one visible non-transparent pixel."""
    if pixmap is None or pixmap.isNull():
        return False
    img = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    raw = bytes(img.constBits())
    if not raw:
        return False
    return any(alpha > 10 for alpha in raw[3::4])


def frames_from_portrait_source(source: Any) -> list[QPixmap]:
    """Normalize a path, QImage, QPixmap, or frame sequence into sliced portrait QPixmaps."""
    if source is None:
        return []
    if isinstance(source, (list, tuple)):
        out: list[QPixmap] = []
        for item in source:
            if isinstance(item, QPixmap):
                out.append(item)
            elif isinstance(item, QImage) and not item.isNull():
                out.append(QPixmap.fromImage(item))
        return out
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


class WrapFlowLayout(QLayout):
    """Lightweight wrapping flow layout so chips, tags, and portrait buttons never clip."""

    def __init__(self, parent: QWidget | None = None, *, h_spacing: int = 5, v_spacing: int = 5):
        super().__init__(parent)
        self._items: list = []
        self._h_spacing = int(h_spacing)
        self._v_spacing = int(v_spacing)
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
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x = effective.x()
        y = effective.y()
        line_h = 0
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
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
        return y + line_h - rect.y() + margins.bottom()


_WrapFlowLayout = WrapFlowLayout


class PortraitExpressionBar(QWidget):
    """Compact wrapping expression picker showing core emotions and non-blank extra portraits.

    Blank or fully transparent frames (such as empty trailing cells in a portrait
    sheet) are hidden automatically so writers never see broken empty buttons.
    """

    expressionChosen = Signal(str)

    def __init__(self, parent: QWidget | None = None, *, compact: bool = False):
        super().__init__(parent)
        self._compact = bool(compact)
        self.setAccessibleName("Speaker portrait expressions")
        self.setMinimumWidth(0)
        self._flow = WrapFlowLayout(self, h_spacing=3, v_spacing=3)
        self._buttons: dict[int, QToolButton] = {}
        self._active_index: int = 0
        self.set_portraits([])

    def visible_frame_indices(self) -> list[int]:
        return sorted(self._buttons.keys())

    def set_portraits(self, frames: list[QPixmap]) -> None:
        _clear_layout(self._flow)
        self._buttons.clear()

        has_any_art = any(_pixmap_has_artwork(frame) for frame in frames)
        icon_px = 18 if self._compact else 20
        btn_h = 24 if self._compact else 26
        btn_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 4px; "
            f"padding: 1px 6px 1px 4px; min-height: {btn_h}px; max-height: {btn_h}px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_button']}; }}"
            f"QToolButton:checked {{ background: {COLORS['gold_soft']}; "
            f"border: 1.5px solid {COLORS['cedar_dark']}; color: {COLORS['text']}; font-weight: 700; }}"
            f"QToolButton:disabled {{ background: {COLORS['page']}; border-color: {COLORS['rule']}; color: {COLORS['disabled']}; }}"
        )
        tile_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 4px; "
            f"padding: 1px; min-height: {btn_h}px; max-height: {btn_h}px; min-width: {btn_h}px; }}"
            f"QToolButton:hover {{ background: {COLORS['hover']}; border-color: {COLORS['cedar_button']}; }}"
            f"QToolButton:checked {{ background: {COLORS['gold_soft']}; "
            f"border: 1.5px solid {COLORS['cedar_dark']}; }}"
        )
        btn_font = ui_font(11, semibold=True)

        for emotion in EMOTIONS:
            frame = frames[emotion.index] if emotion.index < len(frames) else None
            if has_any_art and not _pixmap_has_artwork(frame):
                continue
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setFont(btn_font)
            btn.setText(emotion.label)
            btn.setToolButtonStyle(
                Qt.ToolButtonStyle.ToolButtonTextBesideIcon
                if (has_any_art and frame is not None)
                else Qt.ToolButtonStyle.ToolButtonTextOnly
            )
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


class DialogueComposer(QWidget):
    """Reusable human-first Stardew dialogue editor with live wooden box preview.

    Parameters
    ----------
    profile:
        Validation & helper profile: ``"event"``, ``"standard"``, ``"gift"``,
        or ``"quest_reaction"``.
    compact:
        Uses tighter editor and preview heights for embedded cards and splitters.
    allow_next_talk:
        When True, shows the ``Next talk`` chip and translates ``#$e#`` cleanly
        to ``--- Next talk ---`` in human mode.
    show_preview:
        Whether the live wooden ``DialogueBoxPreview`` is visible.
    show_preview_heading:
        Whether the ``LIVE IN-GAME PREVIEW`` eyebrow is shown above the preview.
    """

    textEdited = Signal(str)
    canonicalChanged = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        profile: ComposerProfile = "standard",
        compact: bool = False,
        allow_next_talk: bool = False,
        show_preview: bool = True,
        show_preview_heading: bool = True,
    ) -> None:
        super().__init__(parent)
        if profile not in COMPOSER_PROFILES:
            raise ValueError(f"Unsupported DialogueComposer profile: {profile!r}")
        self._profile: ComposerProfile = profile
        self._compact = bool(compact)
        self._allow_next_talk = bool(allow_next_talk)
        self._show_preview = bool(show_preview)
        self._show_preview_heading = bool(show_preview_heading)

        self._loading = False
        self._raw_mode = False
        self._force_raw = False
        self._is_narration = False
        self._show_portraits = True
        self._box_emotions: list[str] = [""]
        self._speaker_display: str = "Character"
        self._farmer_name: str = "Farmer"
        self._farmer_gender: str = "female"
        self._portrait_frames: list[QPixmap] = []
        self._last_validation_error: str | None = None
        self._last_box_count: int = 1

        self.setMinimumWidth(0)
        self.setAccessibleName("Dialogue composer")
        self._build_ui()
        self._update_fit_and_preview()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4 if self._compact else 6)

        self.expression_bar = PortraitExpressionBar(compact=self._compact)
        self.expression_bar.expressionChosen.connect(self._on_expression_chosen)
        lay.addWidget(self.expression_bar)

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
            "Stardew branching code detected — editing in code view so nothing is lost.",
            "hint",
            True,
        )
        rcb_lbl.setStyleSheet(f"color: {COLORS['warning']}; font-size: 11px; font-weight: 600;")
        rcb.addWidget(rcb_lbl, 1)
        self.raw_control_banner.setVisible(False)
        lay.addWidget(self.raw_control_banner)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setMinimumWidth(0)
        if self._compact:
            self.text_edit.setMinimumHeight(54)
            self.text_edit.setMaximumHeight(82)
        else:
            self.text_edit.setMinimumHeight(76)
            self.text_edit.setMaximumHeight(106)
        self.text_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.text_edit.setPlaceholderText(self._default_placeholder())
        self.text_edit.setAccessibleName("Dialogue text")
        self.text_edit.textChanged.connect(self._on_editor_text_changed)
        self.text_edit.cursorPositionChanged.connect(self._on_cursor_moved)
        lay.addWidget(self.text_edit)

        self.box_mood_summary = label("", "hint", True)
        self.box_mood_summary.setVisible(False)
        lay.addWidget(self.box_mood_summary)

        # Insert chips wrap cleanly so zero controls clip even at 636px
        self._chips_host = QWidget()
        self._chips_host.setMinimumWidth(0)
        self._chips_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._chips_flow = WrapFlowLayout(self._chips_host, h_spacing=4, v_spacing=3)
        chip_css = (
            f"QToolButton {{ border-image: none; background: {COLORS['page']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 4px; "
            f"padding: 2px 7px; min-height: 22px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['muted']}; }}"
            f"QToolButton:hover {{ background: {COLORS['highlight']}; border-color: {COLORS['cedar_button']}; color: {COLORS['text']}; }}"
            f"QToolButton:disabled {{ background: {COLORS['page']}; border-color: {COLORS['rule']}; color: {COLORS['disabled']}; }}"
        )
        chip_font = ui_font(11, semibold=True)
        self._chip_buttons: dict[str, QToolButton] = {}
        chips: list[tuple[str, str, str]] = [
            ("Page break", "Continue in a new dialogue box", "page_break"),
        ]
        if self._allow_next_talk:
            chips.append(("Next talk", "Continue the next time you talk to them", "next_talk"))
        chips.extend([
            ("Farmer's name", "Insert the farmer's name", "farmer"),
            ("Gendered", "Insert masculine / feminine phrasing", "gendered"),
            ("Heart", "Insert a Stardew pixel heart", "heart"),
        ])
        for text, tip, kind in chips:
            btn = QToolButton()
            btn.setFont(chip_font)
            btn.setText(text)
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            btn.setStyleSheet(chip_css)
            btn.clicked.connect(lambda _=False, k=kind: self._insert_format_token(k))
            self._chip_buttons[kind] = btn
            self._chips_flow.addWidget(btn)
        lay.addWidget(self._chips_host)

        # Status & raw-code toggle strip (separate row so long errors & chips never collide at 636px)
        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(6)

        self.fit_label = label("1 box · fits cleanly", "hint", True)
        self.fit_label.setMinimumWidth(0)
        meta_row.addWidget(self.fit_label, 1)

        self.autofix_btn = button("Auto-fix", self._autofix_text, "quiet")
        self.autofix_btn.setVisible(False)
        meta_row.addWidget(self.autofix_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.raw_code_toggle = QCheckBox("Show Stardew codes")
        self.raw_code_toggle.setStyleSheet(
            f"QCheckBox {{ font-size: 11px; color: {COLORS['muted']}; padding: 0px 2px; }}"
        )
        self.raw_code_toggle.setToolTip("Show or edit exact Stardew Valley dialogue codes")
        self.raw_code_toggle.setAccessibleName("Show Stardew dialogue codes")
        self.raw_code_toggle.toggled.connect(self._on_raw_toggle_changed)
        meta_row.addWidget(self.raw_code_toggle, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(meta_row)

        self.preview_heading = label("LIVE IN-GAME PREVIEW", "eyebrow")
        self.preview_heading.setVisible(self._show_preview and self._show_preview_heading)
        lay.addWidget(self.preview_heading)

        self.preview = DialogueBoxPreview()
        self.preview.setMinimumWidth(0)
        if self._compact:
            self.preview.canvas.setMinimumHeight(104)
            self.preview.canvas.setFixedHeight(112)
            self.preview.note.setVisible(False)
        else:
            self.preview.canvas.setMinimumHeight(140)
            self.preview.canvas.setFixedHeight(148)
            self.preview.note.setVisible(False)
        self.preview.setVisible(self._show_preview)
        lay.addWidget(self.preview)

    def _default_placeholder(self) -> str:
        if self._profile == "gift":
            return "Write how they react when given this gift..."
        if self._profile == "quest_reaction":
            return "Write what they say when the farmer completes this quest..."
        if self._profile == "event":
            return "Write what they say in this scene..."
        return "Write what they say here..."

    # === Public API ===

    def profile(self) -> ComposerProfile:
        return self._profile

    def allow_next_talk(self) -> bool:
        return self._allow_next_talk

    def box_count(self) -> int:
        return self._last_box_count

    def validation_error(self) -> str | None:
        return self._last_validation_error

    def is_raw_mode(self) -> bool:
        return self._raw_mode

    def set_raw_mode(self, enabled: bool) -> None:
        self.raw_code_toggle.setChecked(bool(enabled))

    def set_placeholder_text(self, text: str) -> None:
        self.text_edit.setPlaceholderText(text)

    def set_preview_visible(self, visible: bool) -> None:
        self._show_preview = bool(visible)
        self.preview.setVisible(self._show_preview)
        self.preview_heading.setVisible(self._show_preview and self._show_preview_heading)

    def set_speaker_name(self, name: str) -> None:
        self._speaker_display = (name or "").strip() or "Character"
        self._update_fit_and_preview()

    def set_portraits(self, portraits: Any) -> None:
        self._portrait_frames = frames_from_portrait_source(portraits)
        if self._show_portraits:
            self.expression_bar.set_portraits(self._portrait_frames)
        self._sync_expression_selection()
        self._update_fit_and_preview()

    def set_farmer(self, name: str = "Farmer", gender: str = "female") -> None:
        self._farmer_name = (name or "").strip() or "Farmer"
        self._farmer_gender = "male" if str(gender).lower() == "male" else "female"
        self._update_fit_and_preview()

    def set_context(
        self,
        *,
        speaker_name: str | None = None,
        portraits: Any = None,
        farmer_name: str | None = None,
        farmer_gender: str | None = None,
        show_portraits: bool | None = None,
        is_narration: bool | None = None,
    ) -> None:
        if speaker_name is not None:
            self._speaker_display = (speaker_name or "").strip() or "Character"
        if portraits is not None:
            self._portrait_frames = frames_from_portrait_source(portraits)
        if farmer_name is not None:
            self._farmer_name = (farmer_name or "").strip() or "Farmer"
        if farmer_gender is not None:
            self._farmer_gender = "male" if str(farmer_gender).lower() == "male" else "female"
        if show_portraits is not None:
            self._show_portraits = bool(show_portraits)
            self.expression_bar.setVisible(self._show_portraits)
        if is_narration is not None:
            self._is_narration = bool(is_narration)
        if self._show_portraits:
            self.expression_bar.set_portraits(self._portrait_frames)
        self._sync_expression_selection()
        self._update_fit_and_preview()

    def set_enabled_editing(self, enabled: bool) -> None:
        flag = bool(enabled)
        self.text_edit.setEnabled(flag)
        self.expression_bar.setEnabled(flag)
        for btn in self._chip_buttons.values():
            btn.setEnabled(flag)
        self.raw_code_toggle.setEnabled(flag and not self._force_raw)

    def set_canonical_text(self, raw: str) -> None:
        """Load canonical Stardew dialogue text without emitting change signals."""
        self._loading = True
        try:
            canonical = raw if isinstance(raw, str) else ""
            decoded = decode_dialogue_for_editor(canonical, allow_next_talk=self._allow_next_talk)
            self._force_raw = decoded.is_raw_control_line
            if self._force_raw:
                self._raw_mode = True
                self._box_emotions = [""]
                with QSignalBlocker(self.raw_code_toggle), QSignalBlocker(self.text_edit):
                    self.raw_code_toggle.setChecked(True)
                    self.raw_code_toggle.setEnabled(False)
                    self.text_edit.setPlainText(canonical)
                self.raw_control_banner.setVisible(True)
            else:
                self._raw_mode = False
                self._box_emotions = list(decoded.box_emotions) if decoded.box_emotions else [""]
                with QSignalBlocker(self.raw_code_toggle), QSignalBlocker(self.text_edit):
                    self.raw_code_toggle.setChecked(False)
                    self.raw_code_toggle.setEnabled(self.text_edit.isEnabled())
                    self.text_edit.setPlainText(decoded.human_text)
                self.raw_control_banner.setVisible(False)
            self._sync_expression_selection()
            self._update_fit_and_preview()
        finally:
            self._loading = False

    def load_canonical(
        self,
        canonical_text: str,
        *,
        speaker_display: str | None = None,
        portraits: Any = None,
        farmer_name: str | None = None,
        farmer_gender: str | None = None,
        show_portraits: bool = True,
        is_narration: bool = False,
    ) -> None:
        """Convenience combined context + text loader matching Step 3 composer ergonomics."""
        self._loading = True
        try:
            self.set_context(
                speaker_name=speaker_display,
                portraits=portraits if portraits is not None else self._portrait_frames,
                farmer_name=farmer_name,
                farmer_gender=farmer_gender,
                show_portraits=show_portraits,
                is_narration=is_narration,
            )
            self.set_canonical_text(canonical_text)
        finally:
            self._loading = False

    def canonical_text(self) -> str:
        """Return canonical Stardew 1.6 dialogue text for the current editor contents."""
        editor_txt = self.text_edit.toPlainText()
        if self._raw_mode:
            return editor_txt
        boxes = split_human_boxes(editor_txt, allow_next_talk=self._allow_next_talk)
        self._align_box_emotions(len(boxes))
        primary = self._box_emotions[-1] if self._box_emotions else ""
        return encode_dialogue_from_editor(
            editor_txt,
            primary,
            raw_mode=False,
            box_emotions=self._box_emotions,
            allow_next_talk=self._allow_next_talk,
        )

    # === Internal Synchronization ===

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
        return box_index_at_cursor(txt, pos, allow_next_talk=self._allow_next_talk)

    def _sync_expression_selection(self) -> None:
        if not self._show_portraits or not self.expression_bar.isVisible():
            self.box_mood_summary.setVisible(False)
            return
        txt = self.text_edit.toPlainText()
        pos = self.text_edit.textCursor().position()
        if self._raw_mode:
            self.expression_bar.set_active_index(active_emotion_index(txt, pos))
            self.box_mood_summary.setVisible(False)
            return
        boxes = split_human_boxes(txt, allow_next_talk=self._allow_next_talk)
        self._align_box_emotions(len(boxes))
        b_idx = min(
            box_index_at_cursor(txt, pos, allow_next_talk=self._allow_next_talk),
            len(self._box_emotions) - 1,
        )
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
        if self._loading:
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
                decoded = decode_dialogue_for_editor(canonical, allow_next_talk=self._allow_next_talk)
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
        boxes = split_human_boxes(txt, allow_next_talk=self._allow_next_talk)
        self._align_box_emotions(len(boxes))
        b_idx = min(self._active_box_index(), len(self._box_emotions) - 1)
        self._box_emotions[b_idx] = normalize_emotion_code(command)
        self._sync_expression_selection()
        self._update_fit_and_preview()
        self._emit_edited()
        self.text_edit.setFocus()

    def _insert_format_token(self, kind: str) -> None:
        if self._raw_mode:
            token_map = {
                "page_break": "#$b#",
                "next_talk": "#$e#",
                "farmer": "@",
                "gendered": "${handsome^beautiful}$",
                "heart": "<",
            }
        else:
            token_map = {
                "page_break": PAGE_BREAK_MARKER,
                "next_talk": NEXT_TALK_MARKER,
                "farmer": FARMER_TOKEN,
                "gendered": "{handsome / beautiful}",
                "heart": HEART_TOKEN,
            }
        self.text_edit.insertPlainText(token_map.get(kind, ""))
        self.text_edit.setFocus()

    def _autofix_text(self) -> None:
        raw = self.text_edit.toPlainText()
        if self._raw_mode:
            fixed = raw.replace("/", " ")
        else:
            # Preserve {male / female} gendered phrases while replacing stray '/'.
            protected: list[str] = []

            def _hold(match: re.Match[str]) -> str:
                protected.append(match.group(0))
                return f"\x01GENDER{len(protected) - 1}\x02"

            fixed = re.sub(r"\{[^{}/$\n]+?\s*/\s*[^{}/$\n]+?(?:\s*/\s*[^{}/$\n]+?)?\}", _hold, raw)
            fixed = fixed.replace("/", " ")
            for idx, token in enumerate(protected):
                fixed = fixed.replace(f"\x01GENDER{idx}\x02", token)
        if self._profile == "event":
            fixed = fixed.replace("\\", "")
            out: list[str] = []
            opening = True
            for ch in fixed:
                if ch == '"':
                    out.append("\u201c" if opening else "\u201d")
                    opening = not opening
                else:
                    out.append(ch)
            fixed = "".join(out)
        fixed = fixed.replace("{{", "").replace("}}", "")
        self.text_edit.setPlainText(fixed)

    def _on_cursor_moved(self) -> None:
        self._sync_expression_selection()
        if self.text_edit.toPlainText().strip():
            self.preview.show_page(self._active_box_index())

    def _on_editor_text_changed(self) -> None:
        txt = self.text_edit.toPlainText()
        raw_ctrl = has_raw_control_tags(txt, allow_next_talk=self._allow_next_talk)
        if not self._raw_mode and raw_ctrl:
            self._force_raw = True
            self._raw_mode = True
            self.raw_control_banner.setVisible(True)
            with QSignalBlocker(self.raw_code_toggle):
                self.raw_code_toggle.setChecked(True)
                self.raw_code_toggle.setEnabled(False)
        elif self._force_raw and not raw_ctrl:
            self._force_raw = False
            self.raw_control_banner.setVisible(False)
            self.raw_code_toggle.setEnabled(self.text_edit.isEnabled())

        self._sync_expression_selection()
        self._update_fit_and_preview()
        self._emit_edited()

    def _emit_edited(self) -> None:
        if self._loading:
            return
        canonical = self.canonical_text()
        self.textEdited.emit(canonical)
        self.canonicalChanged.emit(canonical)

    def _validate_profile(self, canonical: str) -> tuple[str | None, bool]:
        """Return ``(error_message_or_none, can_autofix)`` for the active profile."""
        if self._profile == "event":
            allow_vanilla = self._force_raw or has_raw_control_tags(
                canonical, allow_next_talk=self._allow_next_talk
            )
            err = validate_dialogue_text(
                canonical,
                is_farmer_narration=self._is_narration,
                allow_vanilla_commands=allow_vanilla,
                allow_empty=True,
            )
            editor_txt = self.text_edit.toPlainText()
            can_fix = bool(err) and any(tok in editor_txt for tok in ("/", '"', "\\", "{{", "}}"))
            return err, can_fix

        if self._profile == "quest_reaction":
            if not canonical.strip():
                return "Required: write what they say when this quest is completed.", False
            if "/" in canonical:
                return "Remove '/' from this line (Stardew uses '/' to separate quest fields).", True
            if "{{" in canonical or "}}" in canonical:
                return "Remove raw Content Patcher tokens from quest dialogue.", True

        elif self._profile == "gift":
            if "/" in canonical:
                return "Remove '/' from this line (Stardew uses '/' to separate gift reaction entries).", True
            if "{{" in canonical or "}}" in canonical:
                return "Remove raw Content Patcher tokens from gift dialogue.", True

        else:
            if "{{" in canonical or "}}" in canonical:
                return "Remove raw Content Patcher tokens from dialogue.", True

        if self._portrait_frames and canonical:
            frame_count = len(self._portrait_frames)
            for match in _PORTRAIT_NUM_RE.finditer(canonical):
                idx = int(match.group(1))
                if idx >= frame_count:
                    return (
                        f"Portrait frame ${idx} is outside this character's {frame_count}-frame sheet.",
                        False,
                    )
        return None, False

    def _update_fit_and_preview(self) -> None:
        canonical = self.canonical_text()
        display_text = _format_preview_dialogue(
            canonical,
            farmer_name=self._farmer_name,
            farmer_gender=self._farmer_gender,
        )

        pages = dialogue_pages(display_text, farmer=self._farmer_name) if display_text.strip() else []
        page_count = max(1, len(pages))
        self._last_box_count = page_count
        max_lines = max((len(p.lines) for p in pages), default=1)

        err, can_fix = self._validate_profile(canonical)
        self._last_validation_error = err
        if err:
            self.fit_label.setText(err)
            self.fit_label.setStyleSheet(
                f"color: {COLORS['warning']}; font-weight: 600; font-size: 11px;"
            )
            self.autofix_btn.setVisible(can_fix)
        else:
            box_word = "box" if page_count == 1 else "boxes"
            if not canonical.strip():
                self.fit_label.setText("Empty · optional")
            elif self._compact:
                fit_note = "fits cleanly" if max_lines <= BOX_LINES else f"wraps ({max_lines} lines)"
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


__all__ = [
    "COMPOSER_PROFILES",
    "ComposerProfile",
    "DialogueComposer",
    "PortraitExpressionBar",
    "WrapFlowLayout",
    "frames_from_portrait_source",
]
