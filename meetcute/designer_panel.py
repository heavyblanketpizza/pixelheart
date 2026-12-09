"""A dock beside the workspace where the AI designer talks, and every change shows as a receipt."""
from __future__ import annotations

import html
import re
import time

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, QSize, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDockWidget, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QSizePolicy, QStackedWidget, QTextBrowser, QVBoxLayout, QWidget,
)

from meetcute_designer.config import DEFAULTS, make_provider
from meetcute_designer.google_provider import (
    DEFAULT_MODEL as GOOGLE_DEFAULT_MODEL,
    DEFAULT_THINKING_LEVEL as GOOGLE_DEFAULT_THINKING_LEVEL,
    MISSING_KEY_MESSAGE as MISSING_GOOGLE_KEY,
    THINKING_LABELS,
    THINKING_LEVELS,
    THINKING_SHORT_LABELS,
    GoogleProvider,
    detected_google_env_var,
    normalize_thinking_level,
)
from meetcute_designer.providers import ProviderError, strip_think_tags
from meetcute_designer.session import DesignerSession, PortClosed

from . import craft_icons
from . import game_import
from .designer_config import PANEL_VISIBLE_KEY, load_designer_config, save_designer_config
from .designer_setup import DesignerSetupDialog
from .skin import COLORS
from .widgets import button, label


PORT_CLOSED_MESSAGE = "The project changed while I was working, so this change wasn't applied."

TOOL_ACTIVITY = {
    "read_character": "Reading character…",
    "check_character": "Checking character…",
    "set_identity": "Updating About them…",
    "set_storyline_brief": "Updating Storyline brief…",
    "write_dialogue": "Updating Conversations…",
    "search_items": "Searching Stardew items…",
    "set_gifts": "Updating Gifts…",
    "list_places": "Checking Stardew places…",
    "plan_routine": "Planning Daily routine…",
    "write_heart_event": "Writing Heart event…",
    "write_married_life": "Updating Marriage dialogue…",
    "write_conditional_lines": "Updating Story reactions…",
    "plan_conditional_routine": "Planning Conditional routine…",
}

_LIFE_TITLES = {
    "Updated Marriage dialogue": "spouse_dialogue",
    "Updated Story reactions": "dialogues",
    "Updated Conditional routines": "routines",
}

STARTER_PROMPTS = (
    ("Build my dream NPC from scratch",
     "Help me build my dream Stardew Valley NPC from scratch. Ask me one or two quick questions about who they are, then let's bring them to life!"),
    ("Write a week of everyday lines",
     "Write an introduction and a full week of everyday dialogue lines (Monday through Sunday) that fit this character's voice."),
    ("Plan their daily and rainy routines",
     "Plan a rich everyday routine and a cozy rainy-day routine for this character using Stardew Valley locations."),
    ("Check what my NPC still needs",
     "Check my character's progress, export blockers, and what we should polish next to make them feel complete."),
)

_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_ITALIC_RE = re.compile(r"\*\*\*(?!\s)(.+?)(?<!\s)\*\*\*")
_BOLD_RE = re.compile(r"\*\*(?!\s)(.+?)(?<!\s)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)")
_HR_RE = re.compile(r"^\s*(?:-\s*){3,}$|^\s*(?:\*\s*){3,}$|^\s*(?:_\s*){3,}$")
_QUOTE_RE = re.compile(r"^\s*&gt;\s?(.*)$")
_BULLET_RE = re.compile(r"^\s*[-*]\s+(.*)$")
_ORDERED_RE = re.compile(r"^\s*(\d+)\.\s+(.*)$")
_HEADING_RE = re.compile(r"^\s*(#{1,4})\s+(.*)$")
_HEADING_SIZES = {1: 16, 2: 15, 3: 14, 4: 13}


def _inline_markdown(escaped_line: str) -> str:
    code_spans: list[str] = []

    def _stash_code(match):
        idx = len(code_spans)
        code_spans.append(
            f'<span style="font-family:Menlo,Consolas,\'Courier New\'; '
            f'background-color:{COLORS["highlight"]}; color:{COLORS["text"]};">'
            f'&nbsp;{match.group(1)}&nbsp;</span>'
        )
        return f"\x00CODE{idx}\x00"

    line = _CODE_RE.sub(_stash_code, escaped_line)
    line = _BOLD_ITALIC_RE.sub(r"<b><i>\1</i></b>", line)
    line = _BOLD_RE.sub(r"<b>\1</b>", line)
    line = _ITALIC_RE.sub(r"<i>\1</i>", line)
    for idx, snippet in enumerate(code_spans):
        line = line.replace(f"\x00CODE{idx}\x00", snippet)
    return line


def render_markdown(text: str) -> str:
    """Safe, lightweight Markdown -> HTML for assistant replies inside QTextBrowser."""
    escaped = html.escape(text)
    raw_lines = escaped.split("\n")
    rendered: list[str] = []
    in_code = False
    code_buf: list[str] = []
    quote_buf: list[str] = []

    def _flush_code():
        if not code_buf:
            return
        body = "<br>".join(code_buf)
        rendered.append(
            f'<table width="100%" cellspacing="0" cellpadding="6" '
            f'style="margin-top:4px; margin-bottom:4px; background-color:{COLORS["highlight"]}; '
            f'border:1px solid {COLORS["rule"]};">'
            f'<tr><td style="font-family:Menlo,Consolas,\'Courier New\'; font-size:12px; color:{COLORS["text"]};">'
            f'{body}</td></tr></table>'
        )
        code_buf.clear()

    def _flush_quote():
        if not quote_buf:
            return
        body = "<br>".join(_inline_markdown(q) for q in quote_buf)
        rendered.append(
            f'<table width="100%" cellspacing="0" cellpadding="6" '
            f'style="margin-top:4px; margin-bottom:4px; background-color:{COLORS["dialogue_paper"]}; '
            f'border-left:3px solid {COLORS["gold"]}; border-top:1px solid {COLORS["rule"]}; '
            f'border-right:1px solid {COLORS["rule"]}; border-bottom:1px solid {COLORS["rule"]};">'
            f'<tr><td style="color:{COLORS["muted"]}; line-height:140%;">{body}</td></tr></table>'
        )
        quote_buf.clear()

    for raw_line in raw_lines:
        if raw_line.strip().startswith("```"):
            _flush_quote()
            if in_code:
                _flush_code()
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            code_buf.append(raw_line.replace(" ", "&nbsp;"))
            continue
        quote = _QUOTE_RE.match(raw_line)
        if quote:
            quote_buf.append(quote.group(1))
            continue
        _flush_quote()
        heading = _HEADING_RE.match(raw_line)
        if heading:
            level = len(heading.group(1))
            px = _HEADING_SIZES.get(level, 13)
            color = COLORS["gold_ink"] if level == 4 else COLORS["text"]
            rendered.append(f'<b style="font-size:{px}px; color:{color};">{_inline_markdown(heading.group(2))}</b>')
            continue
        if _HR_RE.match(raw_line):
            rendered.append(f'<hr style="border:none; height:1px; background-color:{COLORS["rule"]};">')
            continue
        bullet = _BULLET_RE.match(raw_line)
        if bullet:
            rendered.append(f'&bull;&nbsp;{_inline_markdown(bullet.group(1))}')
            continue
        ordered = _ORDERED_RE.match(raw_line)
        if ordered:
            rendered.append(f'<b>{ordered.group(1)}.</b>&nbsp;{_inline_markdown(ordered.group(2))}')
            continue
        rendered.append(_inline_markdown(raw_line))
    _flush_quote()
    if in_code:
        _flush_code()
    return "<br>".join(rendered)


def _message_html(kind: str, text: str) -> str:
    if kind == "user":
        body = html.escape(text).replace("\n", "<br>")
        return (
            f'<table width="100%" cellspacing="0" cellpadding="8" '
            f'style="margin-top:6px; margin-bottom:4px; background-color:{COLORS["highlight"]}; '
            f'border:1px solid {COLORS["rule"]};">'
            f'<tr><td style="border:none; color:{COLORS["text"]}; line-height:140%;">'
            f'<span style="color:{COLORS["muted"]}; font-size:11px; font-weight:600;">You</span><br>{body}'
            f'</td></tr></table>'
        )
    if kind == "assistant":
        return (
            f'<p style="color:{COLORS["text"]}; line-height:142%; margin-top:6px; margin-bottom:8px;">'
            f'<span style="color:{COLORS["gold_ink"]}; font-size:11px; font-weight:600;">AI designer</span><br>'
            f'{render_markdown(text)}</p>'
        )
    if kind == "notice":
        body = html.escape(text).replace("\n", "<br>")
        return (
            f'<p style="color:{COLORS["muted"]}; font-size:12px; line-height:135%; '
            f'margin-top:4px; margin-bottom:6px;"><i>{body}</i></p>'
        )
    if kind == "error":
        body = html.escape(text).replace("\n", "<br>")
        actions = (
            f'<div style="margin-top:6px;">'
            f'<a href="action:retry" style="color:{COLORS["link"]}; font-weight:600; text-decoration:none;">Retry</a>'
            f'&nbsp;&nbsp;&middot;&nbsp;&nbsp;'
            f'<a href="action:settings" style="color:{COLORS["link"]}; font-weight:600; text-decoration:none;">Settings</a>'
            f'</div>'
        )
        return (
            f'<table width="100%" cellspacing="0" cellpadding="8" '
            f'style="margin-top:6px; margin-bottom:6px; background-color:{COLORS["danger_soft"]}; '
            f'border:1px solid {COLORS["danger_rule"]};">'
            f'<tr><td style="color:{COLORS["danger"]}; line-height:140%;">{body}{actions}</td></tr></table>'
        )
    return f'<p style="line-height:140%;">{html.escape(text).replace(chr(10), "<br>")}</p>'


def _receipt_href(receipt: dict) -> str:
    life_kind = receipt.get("life_kind") or _LIFE_TITLES.get(receipt.get("title", ""))
    if life_kind:
        return f"life:{life_kind}"
    if receipt.get("section") == "story" and receipt.get("hearts") is not None:
        event_id = receipt.get("event_id") or ""
        return f"story:{receipt['hearts']}:{event_id}" if event_id else f"story:{receipt['hearts']}"
    return f"section:{receipt['section']}"


def _receipt_html(receipt: dict) -> str:
    href = html.escape(_receipt_href(receipt), quote=True)
    title = html.escape(str(receipt["title"]))
    detail = html.escape(str(receipt["detail"]))
    return (
        f'<table width="100%" cellspacing="0" cellpadding="8" '
        f'style="margin-top:5px; margin-bottom:7px; background-color:{COLORS["gold_soft"]}; '
        f'border:1px solid {COLORS["gold_rule"]}; line-height:140%;">'
        f'<tr><td style="border:none;">'
        f'<span style="color:{COLORS["accent"]};">&#9670;</span> '
        f'<a href="{href}" style="color:{COLORS["link"]}; font-weight:600; text-decoration:none;">{title}</a> '
        f'<span style="color:{COLORS["muted"]};">&middot; {detail}</span> '
        f'<a href="{href}" style="color:{COLORS["gold_ink"]}; font-size:11px; font-weight:600; text-decoration:none;">&nbsp;View&nbsp;&rarr;</a>'
        f'</td></tr></table>'
    )


class _DesignerTitleBar(QFrame):

    def __init__(self, dock: QDockWidget):
        super().__init__(dock)
        self.setObjectName("designerTitleBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 7, 8, 7)
        layout.setSpacing(7)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(craft_icons.sparkle_icon(15).pixmap(15, 15))
        icon_lbl.setFixedSize(16, 16)
        layout.addWidget(icon_lbl)
        layout.addWidget(label("AI designer", "sidebarName"))
        layout.addStretch(1)
        self.close_button = button("×", dock.close, "quiet")
        self.close_button.setFixedSize(26, 26)
        self.close_button.setToolTip("Close AI designer")
        self.close_button.setAccessibleName("Close AI designer")
        layout.addWidget(self.close_button)


class WindowDocumentPort(QObject):
    """Snapshot and apply on the GUI thread, whichever thread the session runs on."""

    _snapshot_requested = Signal(object)
    _apply_requested = Signal(object, object, object)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.retired = False
        self._snapshot_requested.connect(self._do_snapshot, Qt.ConnectionType.BlockingQueuedConnection)
        self._apply_requested.connect(self._do_apply, Qt.ConnectionType.BlockingQueuedConnection)

    def _on_gui_thread(self):
        return QThread.currentThread() == self.thread()

    def retire(self):
        """Another project is open now; whatever the running turn still wants to do must not land."""
        self.retired = True

    def _check_open(self):
        if self.retired:
            raise PortClosed(PORT_CLOSED_MESSAGE)

    def snapshot(self):
        self._check_open()
        if self._on_gui_thread():
            return self.window.project_snapshot()
        holder: dict = {}
        self._snapshot_requested.emit(holder)
        if holder.get("closed"):
            raise PortClosed(PORT_CLOSED_MESSAGE)
        if "error" in holder:
            raise holder["error"]
        return holder["document"]

    def apply(self, document, receipt):
        self._check_open()
        if self._on_gui_thread():
            self.window.apply_designer_change(document, receipt)
            return
        holder: dict = {}
        self._apply_requested.emit(document, receipt, holder)
        if holder.get("closed"):
            raise PortClosed(PORT_CLOSED_MESSAGE)
        if "error" in holder:
            raise holder["error"]

    @Slot(object)
    def _do_snapshot(self, holder):
        if self.retired:
            holder["closed"] = True
            return
        try:
            holder["document"] = self.window.project_snapshot()
        except Exception as exc:
            holder["error"] = exc

    @Slot(object, object, object)
    def _do_apply(self, document, receipt, holder=None):
        if self.retired:
            if holder is not None:
                holder["closed"] = True
                return
            raise PortClosed(PORT_CLOSED_MESSAGE)
        try:
            self.window.apply_designer_change(document, receipt)
        except Exception as exc:
            if holder is not None:
                holder["error"] = exc
                return
            raise


class DesignerTurn(QThread):
    """One conversation turn off the GUI thread; events come back as signals."""

    thinking = Signal(str)
    assistant_delta = Signal(str)
    assistant_reset = Signal()
    assistant_text = Signal(str)
    tool_start = Signal(str)
    receipt = Signal(object)
    notice = Signal(str)
    failed = Signal(str)

    def __init__(self, session, text, parent=None, *, cancel_token=None):
        super().__init__(parent)
        self.session = session
        self.text = text
        self.cancel_token = cancel_token

    def run(self):
        self.session.run_turn(self.text, self._relay, cancel_token=self.cancel_token)

    def _relay(self, kind, payload):
        if kind == "thinking":
            self.thinking.emit(str(payload or ""))
        elif kind == "assistant_delta":
            self.assistant_delta.emit(payload)
        elif kind == "assistant_reset":
            self.assistant_reset.emit()
        elif kind == "assistant":
            self.assistant_text.emit(payload)
        elif kind == "tool_start":
            self.tool_start.emit(payload)
        elif kind == "receipt":
            self.receipt.emit(payload)
        elif kind == "notice":
            self.notice.emit(payload)
        elif kind == "error":
            self.failed.emit(payload)


_STYLES = ("user", "assistant", "notice", "error")


class _ElidingBadgeLabel(QLabel):
    """Single-line provider badge that elides long model names cleanly while keeping full text accessible."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full_text = text
        self.setObjectName("badge")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(False)
        self.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        super().setText(text)

    def text(self) -> str:
        return self._full_text

    def displayed_text(self) -> str:
        return super().text()

    def setText(self, text: str) -> None:
        self._full_text = str(text or "")
        self._apply_elided()
        self.updateGeometry()

    def _apply_elided(self) -> None:
        avail = self.width()
        text_width = max(16, avail - 18) if avail > 0 else 0
        if text_width > 0:
            elided = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, text_width)
        else:
            elided = self._full_text
        super().setText(elided)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elided()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_elided()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.Polish):
            self._apply_elided()
            self.updateGeometry()

    def minimumSizeHint(self) -> QSize:
        fm = self.fontMetrics()
        min_w = min(fm.horizontalAdvance(self._full_text) + 24, 88)
        return QSize(max(44, min_w), max(22, fm.height() + 6))

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        return QSize(fm.horizontalAdvance(self._full_text) + 24, max(22, fm.height() + 6))


class _DesignerBody(QWidget):
    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(max(344, self.minimumSizeHint().width()), hint.height())


class DesignerPanel(QDockWidget):
    def __init__(self, window, *, inline: bool = False):
        super().__init__("AI designer", window)
        self.window = window
        self.inline = inline
        self.session = None
        self.turn = None
        self.entries = []
        self._preview = None
        self._was_visible = False
        self._welcome_hidden = False
        self._closing = False
        self._stopping = False
        self._last_prompt = ""
        self._turn_had_progress = False
        self._thinking_started_at = 0.0
        self._thinking_seconds = 0
        self._thinking_timer = QTimer(self)
        self._thinking_timer.setInterval(1000)
        self._thinking_timer.timeout.connect(self._on_thinking_tick)
        self.setObjectName("designerPanel")
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable | QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.setMinimumWidth(304)
        self.setTitleBarWidget(_DesignerTitleBar(self))

        body = _DesignerBody()
        body.setProperty("projectHistoryTransient", True)
        root = QVBoxLayout(body)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(0)

        self.pages = QStackedWidget()
        root.addWidget(self.pages, 1)

        self.onboarding_page = QWidget()
        onboarding = QVBoxLayout(self.onboarding_page)
        onboarding.setContentsMargins(0, 2, 0, 0)
        onboarding.setSpacing(12)

        self.setup_card = QFrame()
        self.setup_card.setObjectName("spotlightCard")
        card = QVBoxLayout(self.setup_card)
        card.setContentsMargins(14, 14, 14, 16)
        card.setSpacing(10)
        card.addWidget(label("Design with Gemini 4 Neon", "sectionTitle", True))
        self.default_model_badge = label("Google API · Highest thinking (XHigh)", "badge")
        self.default_model_badge.setProperty("tone", "info")
        card.addWidget(self.default_model_badge, 0, Qt.AlignmentFlag.AlignLeft)
        card.addWidget(label(
            "Talk through who your character is, and the designer fills in their words, routine, gifts and "
            "heart events as ordinary edits you can undo. Defaults to Google Gemini 4 Neon (XHigh), or switch "
            "to Anthropic or a local server (llama.cpp / MLX).",
            "muted", True,
        ))

        ideas_frame = QFrame()
        ideas_frame.setObjectName("panel")
        ideas_frame.setProperty("tone", "info")
        ideas = QVBoxLayout(ideas_frame)
        ideas.setContentsMargins(12, 10, 12, 10)
        ideas.setSpacing(4)
        ideas.addWidget(label("WHAT WE CAN CRAFT TOGETHER", "eyebrow", True))
        ideas.addWidget(label("• Shape their voice, bio, birthday & storyline brief", "muted", True))
        ideas.addWidget(label("• Write everyday lines, story reactions & marriage dialogue", "muted", True))
        ideas.addWidget(label("• Plan daily & rainy routines, gift tastes & heart events", "muted", True))
        card.addWidget(ideas_frame)

        key_section = QVBoxLayout()
        key_section.setContentsMargins(0, 2, 0, 0)
        key_section.setSpacing(6)
        key_section.addWidget(label("Google Gemini API key", "fieldLabel"))
        quick_row = QHBoxLayout()
        quick_row.setContentsMargins(0, 0, 0, 0)
        quick_row.setSpacing(6)
        self.quick_google_key = QLineEdit()
        self.quick_google_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.quick_google_key.setPlaceholderText("AIza… or GEMINI_API_KEY")
        self.quick_google_key.setAccessibleName("Google Gemini API key")
        self.quick_google_key.setProperty("projectHistoryTransient", True)
        self.quick_google_key.returnPressed.connect(self._quick_connect_google)
        self.quick_google_key_toggle = button("Show", lambda: None, "quiet")
        self.quick_google_key_toggle.setCheckable(True)
        self.quick_google_key_toggle.setAccessibleName("Show or hide Google Gemini API key")
        self.quick_google_key_toggle.toggled.connect(self._toggle_quick_key)
        quick_row.addWidget(self.quick_google_key, 1)
        quick_row.addWidget(self.quick_google_key_toggle)
        key_section.addLayout(quick_row)
        card.addLayout(key_section)

        self.setup_error = label("", "notice", True)
        self.setup_error.setProperty("tone", "error")
        self.setup_error.hide()
        card.addWidget(self.setup_error)

        self.quick_connect_button = button("Connect Gemini 4 Neon", self._quick_connect_google, "primary")
        card.addWidget(self.quick_connect_button)
        self.setup_button = button("Set up AI designer…", self.open_setup)
        card.addWidget(self.setup_button)
        onboarding.addWidget(self.setup_card)
        onboarding.addStretch(1)
        self.pages.addWidget(self.onboarding_page)

        self.chat_page = QWidget()
        chat = QVBoxLayout(self.chat_page)
        chat.setContentsMargins(0, 0, 0, 0)
        chat.setSpacing(8)

        header_box = QVBoxLayout()
        header_box.setContentsMargins(0, 0, 0, 0)
        header_box.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        self.provider_badge = _ElidingBadgeLabel("")
        self.provider_badge.setProperty("tone", "info")
        header.addWidget(self.provider_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addStretch(1)
        self.settings_button = button("Settings", self.open_setup, "quiet")
        self.settings_button.setAccessibleName("AI designer settings")
        header.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.new_button = button("New chat", self.new_conversation, "quiet")
        self.new_button.setAccessibleName("New conversation")
        header.addWidget(self.new_button, 0, Qt.AlignmentFlag.AlignVCenter)
        header_box.addLayout(header)

        self.thinking_bar = QWidget()
        thinking_row = QHBoxLayout(self.thinking_bar)
        thinking_row.setContentsMargins(0, 0, 0, 0)
        thinking_row.setSpacing(6)
        thinking_row.addWidget(label("Thinking", "muted"), 0, Qt.AlignmentFlag.AlignVCenter)
        self.thinking_combo = QComboBox()
        self.thinking_combo.setAccessibleName("Gemini thinking level")
        self.thinking_combo.setToolTip("Switch Gemini thinking depth without losing chat history")
        self.thinking_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.thinking_combo.setProperty("projectHistoryTransient", True)
        for level in THINKING_LEVELS:
            self.thinking_combo.addItem(THINKING_SHORT_LABELS[level], level)
        self._sync_thinking_combo_width()
        self.thinking_combo.currentIndexChanged.connect(self._thinking_level_changed)
        thinking_row.addWidget(self.thinking_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        thinking_row.addStretch(1)
        self.thinking_bar.hide()
        header_box.addWidget(self.thinking_bar)
        chat.addLayout(header_box)

        self.transcript = QTextBrowser()
        self.transcript.setOpenLinks(False)
        self.transcript.setOpenExternalLinks(False)
        self.transcript.setAccessibleName("AI designer conversation")
        self.transcript.document().setDocumentMargin(10)
        self.transcript.document().setDefaultStyleSheet(
            f"body {{ color: {COLORS['text']}; line-height: 140%; }}"
            f"p {{ line-height: 140%; }}"
            f"a {{ color: {COLORS['link']}; font-weight: 600; text-decoration: none; }}"
        )
        self.transcript.anchorClicked.connect(self._anchor_clicked)
        chat.addWidget(self.transcript, 1)

        self.starter_bar = QFrame()
        self.starter_bar.setObjectName("panel")
        starter_layout = QVBoxLayout(self.starter_bar)
        starter_layout.setContentsMargins(8, 8, 8, 10)
        starter_layout.setSpacing(6)
        starter_layout.addWidget(label("STARTER IDEAS", "eyebrow"))
        self.starter_buttons = []
        for caption, prompt in STARTER_PROMPTS:
            chip = button(caption, lambda _=False, text=prompt: self.send(text))
            chip.setProperty("projectHistoryTransient", True)
            starter_layout.addWidget(chip)
            self.starter_buttons.append(chip)
        chat.addWidget(self.starter_bar)

        self.status = label("", "muted")
        chat.addWidget(self.status)

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Describe the character you dream of… (Enter sends, Shift+Enter for a new line)")
        self.input.setAccessibleName("Message to the AI designer")
        self.input.setFixedHeight(84)
        self.input.setProperty("projectHistoryTransient", True)
        self.input.installEventFilter(self)
        chat.addWidget(self.input)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.addStretch(1)
        self.stop_button = button("Stop", self.stop, "danger")
        self.stop_button.setEnabled(False)
        self.stop_button.hide()
        actions.addWidget(self.stop_button)
        self.send_button = button("Send", self.send, "primary")
        actions.addWidget(self.send_button)
        chat.addLayout(actions)
        self.pages.addWidget(self.chat_page)

        self.setWidget(body)
        self.refresh_from_settings()

    def _toggle_quick_key(self, checked: bool):
        self.quick_google_key.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )
        self.quick_google_key_toggle.setText("Hide" if checked else "Show")

    def _quick_connect_google(self):
        entered = self.quick_google_key.text().strip()
        if not entered and not detected_google_env_var():
            self.setup_error.setText(MISSING_GOOGLE_KEY)
            self.setup_error.show()
            self.quick_google_key.setFocus()
            return
        values = load_designer_config().as_mapping()
        values.update({
            "designer/provider": "google",
            "designer/google_model": values.get("designer/google_model") or GOOGLE_DEFAULT_MODEL,
            "designer/google_thinking_level": values.get("designer/google_thinking_level") or GOOGLE_DEFAULT_THINKING_LEVEL,
            "designer/google_api_key": entered,
        })
        save_designer_config(values)
        self.quick_google_key.clear()
        self.refresh_from_settings()

    def _sync_thinking_combo_width(self):
        fm = self.thinking_combo.fontMetrics()
        widest = max(fm.horizontalAdvance(THINKING_SHORT_LABELS[lvl]) for lvl in THINKING_LEVELS)
        self.thinking_combo.setMinimumWidth(max(102, widest + 48))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.ApplicationFontChange):
            if hasattr(self, "thinking_combo"):
                self._sync_thinking_combo_width()

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(max(self.minimumWidth(), min(360, max(344, hint.width()))), hint.height())

    def _start_thinking_timer(self):
        if not self._thinking_timer.isActive():
            self._thinking_started_at = time.monotonic()
            self._thinking_seconds = 0
            self._thinking_timer.start()

    def _stop_thinking_timer(self):
        if self._thinking_timer.isActive():
            self._thinking_timer.stop()
        self._thinking_seconds = 0

    def _on_thinking_tick(self):
        if self._stopping or self.session is None:
            self._stop_thinking_timer()
            return
        elapsed = max(self._thinking_seconds + 1, int(time.monotonic() - self._thinking_started_at))
        self._thinking_seconds = elapsed
        self.status.setText(self._thinking_status_text(elapsed))

    def _retire_active_turn(self):
        self._stop_thinking_timer()
        if self._preview is not None:
            self._preview_settle(keep=False)
        if self.turn is not None:
            self.turn.retired = True
        if self.session is not None:
            self.session.cancel()
            self.session.port.retire()
        self._stopping = False
        self.stop_button.setEnabled(False)

    def _sync_starters(self):
        has_messages = any(kind != "notice" for kind, _ in self.entries)
        can_show = self.session is not None and not has_messages
        self.starter_bar.setVisible(can_show)
        enabled = self.session is not None and self.turn is None
        for chip in self.starter_buttons:
            chip.setEnabled(enabled)

    def _set_running(self, running: bool):
        self.send_button.setVisible(not running)
        self.stop_button.setVisible(running)
        self.stop_button.setEnabled(running)
        self.send_button.setEnabled(not running and self.session is not None and self.turn is None)

    def _thinking_status_text(self, elapsed: int = 0) -> str:
        provider = self.session.provider if self.session is not None else None
        level = getattr(provider, "thinking_level", "")
        short = THINKING_SHORT_LABELS.get(level, "")
        base = f"Thinking deeply ({short})" if short else "Thinking"
        if elapsed >= 1:
            return f"{base} · {elapsed}s…"
        return f"{base}…"

    def _provider_tooltip(self, provider) -> str:
        if isinstance(provider, GoogleProvider):
            caption = THINKING_LABELS.get(provider.thinking_level, provider.thinking_level)
            return f"Google Gemini · {provider.model} · {caption} thinking"
        level = getattr(provider, "thinking_level", "")
        if level:
            caption = THINKING_LABELS.get(level, level)
            return f"{provider.label} · {caption} thinking"
        return provider.label

    def _sync_provider_header(self):
        provider = self.session.provider if self.session is not None else None
        if provider is None:
            self.provider_badge.setText("")
            self.provider_badge.setToolTip("")
            self.thinking_bar.hide()
            return
        self.provider_badge.setText(provider.label)
        self.provider_badge.setToolTip(self._provider_tooltip(provider))
        is_google = isinstance(provider, GoogleProvider)
        self.thinking_bar.setVisible(is_google)
        if is_google:
            with QSignalBlocker(self.thinking_combo):
                idx = self.thinking_combo.findData(provider.thinking_level)
                self.thinking_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.thinking_combo.setEnabled(self.turn is None)

    def _thinking_level_changed(self, _index: int):
        if self.session is None or not isinstance(self.session.provider, GoogleProvider):
            return
        level = normalize_thinking_level(self.thinking_combo.currentData())
        if level == self.session.provider.thinking_level:
            return
        self.session.provider.thinking_level = level
        values = load_designer_config().as_mapping()
        values["designer/google_thinking_level"] = level
        save_designer_config(values)
        self._sync_provider_header()
        if self.turn is None:
            self.status.setText(self.session.provider.label)
        caption = THINKING_LABELS.get(level, level)
        self._append("notice", f"Switched thinking depth to {caption}")

    def _attach_provider(self, provider):
        self.session = DesignerSession(provider, WindowDocumentPort(self.window))
        self.setup_card.hide()
        self.setup_error.hide()
        self.pages.setCurrentWidget(self.chat_page)
        self._sync_provider_header()
        self._set_chat_enabled(self.turn is None)
        self._set_running(False)
        self.status.setText(provider.label)
        self._append("notice", f"Now chatting with {provider.label}", force_scroll=True)
        self._sync_starters()

    def refresh_from_settings(self):
        config = load_designer_config()
        try:
            provider = make_provider(config)
        except ProviderError as exc:
            self._retire_active_turn()
            self.session = None
            self.pages.setCurrentWidget(self.onboarding_page)
            self.setup_card.show()
            env_var = detected_google_env_var()
            if env_var:
                self.quick_connect_button.setText(f"Enable Gemini 4 Neon ({env_var})")
            else:
                self.quick_connect_button.setText("Connect Gemini 4 Neon")
            message = "" if exc.kind == "not_configured" else exc.message
            self.setup_error.setText(message)
            self.setup_error.setVisible(bool(message))
            self.status.setText(message)
            self._set_chat_enabled(False)
            self._set_running(False)
            self._sync_starters()
            return
        self.set_provider(provider)

    def set_provider(self, provider):
        self._retire_active_turn()
        self._attach_provider(provider)

    def _set_chat_enabled(self, enabled):
        self.input.setEnabled(enabled)
        self.send_button.setEnabled(enabled)
        self.new_button.setEnabled(enabled)
        is_google = self.session is not None and isinstance(self.session.provider, GoogleProvider)
        self.thinking_combo.setEnabled(enabled and is_google)
        for chip in self.starter_buttons:
            chip.setEnabled(enabled)

    def open_setup(self):
        dialog = DesignerSetupDialog(self.window, load_designer_config())
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                save_designer_config(dialog.values())
                self.refresh_from_settings()
        finally:
            dialog.deleteLater()

    def send(self, text=None):
        if self.session is None or self.turn is not None:
            return
        text = (text if isinstance(text, str) else self.input.toPlainText()).strip()
        if not text:
            return
        self.input.clear()
        self._last_prompt = text
        self._turn_had_progress = False
        self._stopping = False
        self._append("user", text, force_scroll=True)
        self._sync_starters()
        self._set_running(True)
        self.thinking_combo.setEnabled(False)
        if getattr(self.session.provider, "supports_thinking_events", False):
            self._start_thinking_timer()
            self.status.setText(self._thinking_status_text(0))
        else:
            self._stop_thinking_timer()
            self.status.setText("Writing…")
        if self.inline:
            try:
                self.session.run_turn(text, self._event)
            finally:
                self._finished()
            return
        cancel_token = self.session.begin_turn()
        turn = DesignerTurn(self.session, text, self, cancel_token=cancel_token)
        turn.retired = False
        turn.thinking.connect(lambda text, turn=turn: self._turn_event(turn, "thinking", text))
        turn.assistant_delta.connect(lambda text, turn=turn: self._turn_event(turn, "assistant_delta", text))
        turn.assistant_reset.connect(lambda turn=turn: self._turn_event(turn, "assistant_reset", ""))
        turn.assistant_text.connect(lambda text, turn=turn: self._turn_event(turn, "assistant", text))
        turn.tool_start.connect(lambda name, turn=turn: self._turn_event(turn, "tool_start", name))
        turn.receipt.connect(lambda receipt, turn=turn: self._turn_event(turn, "receipt", receipt))
        turn.notice.connect(lambda text, turn=turn: self._turn_event(turn, "notice", text))
        turn.failed.connect(lambda text, turn=turn: self._turn_event(turn, "error", text))
        turn.finished.connect(lambda turn=turn: self._finished(turn))
        self.turn = turn
        turn.start()

    def _turn_event(self, turn, kind, payload):
        if not getattr(turn, "retired", False):
            self._event(kind, payload)

    def _event(self, kind, payload):
        if kind == "thinking":
            if not self._stopping:
                self._start_thinking_timer()
                self.status.setText(self._thinking_status_text(self._thinking_seconds))
            return
        if kind == "assistant_reset":
            if self._preview is not None:
                self._preview_settle(keep=False)
            return
        if kind == "assistant_delta":
            self._turn_had_progress = True
            self._stop_thinking_timer()
            if not self._stopping:
                self.status.setText("Writing…")
            self._preview_grow(payload)
            return
        if kind == "tool_start":
            self._turn_had_progress = True
            self._stop_thinking_timer()
            if self._preview is not None:
                self._preview_settle(keep=False)
            if not self._stopping:
                self.status.setText(TOOL_ACTIVITY.get(payload, "Working…"))
            return
        self._stop_thinking_timer()
        if self._preview is not None:
            self._preview_settle(keep=kind == "error")
        if kind == "receipt":
            self._turn_had_progress = True
            self._append_receipt(payload)
        elif kind in _STYLES:
            if kind == "assistant":
                self._turn_had_progress = True
            self._append(kind, payload)
            if kind == "error":
                err_kind = getattr(self.session, "last_error_kind", "") if self.session is not None else ""
                if (
                    not self._turn_had_progress
                    and err_kind in ("auth", "offline", "not_running")
                    and self._last_prompt
                    and not self.input.toPlainText().strip()
                ):
                    self.input.setPlainText(self._last_prompt)

    def _finished(self, turn=None):
        is_current = turn is None or turn is self.turn
        was_retired = getattr(turn, "retired", False) if turn is not None else False
        if turn is not None:
            turn.deleteLater()
            if turn is self.turn:
                self.turn = None
        elif self.turn is not None:
            self.turn.deleteLater()
            self.turn = None
        if not is_current:
            return
        self._stop_thinking_timer()
        self._closing = False
        self._stopping = False
        if not was_retired and self._preview is not None:
            self._preview_settle(keep=False)
        self._set_chat_enabled(self.session is not None)
        self._set_running(False)
        self.status.setText(self.session.provider.label if self.session is not None else "")
        self._sync_starters()

    def stop(self):
        self._stop_thinking_timer()
        if self.session is not None:
            self.session.cancel()
        if self.turn is not None:
            self._stopping = True
            self.status.setText("Stopping…")
        self.stop_button.setEnabled(False)

    def new_conversation(self):
        """Forget the conversation so far and start afresh with the same provider; a running turn is stopped first."""
        if self.session is None:
            return
        provider = self.session.provider
        self._retire_active_turn()
        self.transcript.clear()
        self.entries = []
        self._preview = None
        self._last_prompt = ""
        self._attach_provider(provider)
        if self.turn is not None:
            self._set_chat_enabled(False)

    def reset_for_project(self):
        if self.session is None or (self.turn is None and len(self.entries) <= 1):
            return
        self.new_conversation()

    def finish_then(self, callback) -> bool:
        """Stop the running turn and call back once its worker has ended. False when nothing is running."""
        if self.turn is None:
            self._closing = False
            return False
        self.stop()
        if not self._closing:
            self._closing = True

            def _after_turn():
                self._closing = False
                callback()

            self.turn.finished.connect(_after_turn)
        return True

    def eventFilter(self, watched, event):
        if watched is self.input and event.type() == QEvent.Type.KeyPress:
            if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                    and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                if self.session is not None and self.turn is None:
                    self.send()
                    return True
            elif event.key() == Qt.Key.Key_Escape and self.turn is not None:
                self.stop()
                return True
        return super().eventFilter(watched, event)

    def _is_near_bottom(self, threshold: int = 48) -> bool:
        bar = self.transcript.verticalScrollBar()
        return (bar.maximum() - bar.value()) <= threshold

    def _scroll_to_bottom(self, force: bool = False):
        bar = self.transcript.verticalScrollBar()
        if force or (bar.maximum() - bar.value()) <= 48:
            bar.setValue(bar.maximum())

    def _append(self, kind, text, *, force_scroll: bool = False):
        if kind == "assistant":
            text = strip_think_tags(text)
            if not text.strip():
                return
        follow = force_scroll or self._is_near_bottom()
        self.entries.append((kind, text))
        self.transcript.append(_message_html(kind, text))
        if follow:
            self._scroll_to_bottom(force=True)

    def _preview_grow(self, fragment):
        """Show the designer's words as they arrive, in a paragraph that only exists until the reply settles."""
        follow = self._is_near_bottom()
        if self._preview is None:
            if not fragment.strip():
                return
            self.transcript.append(
                f'<p style="color:{COLORS["text"]}; line-height:140%; margin-top:6px; margin-bottom:10px;">'
                f'{html.escape(fragment).replace(chr(10), "<br>")}</p>'
            )
            self._preview = [self.transcript.document().lastBlock().position(), [fragment]]
        else:
            self._preview[1].append(fragment)
            cursor = QTextCursor(self.transcript.document())
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertText(fragment)
        if follow:
            self._scroll_to_bottom(force=True)

    def _preview_settle(self, keep):
        """Take the live paragraph down; with ``keep`` its words stay as an ordinary entry."""
        if self._preview is None:
            return
        start, fragments = self._preview
        self._preview = None
        cursor = QTextCursor(self.transcript.document())
        cursor.setPosition(max(start - 1, 0))
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        if keep:
            cleaned = strip_think_tags("".join(fragments))
            if cleaned.strip():
                self._append("assistant", cleaned)

    def _append_receipt(self, receipt):
        follow = self._is_near_bottom()
        self.entries.append(("receipt", f"{receipt['title']} · {receipt['detail']}"))
        self.transcript.append(_receipt_html(receipt))
        if follow:
            self._scroll_to_bottom(force=True)

    def _anchor_clicked(self, url: QUrl):
        scheme = url.scheme()
        target = url.path()
        if scheme == "action":
            if target == "retry":
                if self.session is not None and self.turn is None and self._last_prompt:
                    self.send(self._last_prompt)
                return
            if target == "settings":
                self.open_setup()
                return
            return
        if scheme == "life":
            if hasattr(self.window, "open_life_editor"):
                self.window.open_life_editor(target)
            else:
                self.window.open_section("schedule" if target == "routines" else "dialogue")
            return
        if scheme == "story":
            self.window.open_section("story")
            parts = target.split(":", 1)
            event_id = parts[1] if len(parts) > 1 else ""
            if (event_id and hasattr(self.window, "story")
                    and hasattr(self.window.story, "open_event")
                    and self.window.story.open_event(event_id)):
                return
            if parts[0].isdigit() and hasattr(self.window, "story") and hasattr(self.window.story, "select_heart"):
                self.window.story.select_heart(int(parts[0]))
            return
        if scheme == "section":
            self.window.open_section(target)
            if target == "dialogue" and hasattr(self.window, "dialogue_tabs"):
                self.window.dialogue_tabs.setCurrentIndex(0)
            elif target == "schedule" and hasattr(self.window, "schedule_tabs"):
                self.window.schedule_tabs.setCurrentIndex(0)

    @staticmethod
    def remembered_visible() -> bool:
        value = game_import.game_import_settings().value(PANEL_VISIBLE_KEY, False)
        return str(value).lower() in ("true", "1")

    def remember_visible(self, visible):
        if not self._welcome_hidden:
            settings = game_import.game_import_settings()
            settings.setValue(PANEL_VISIBLE_KEY, bool(visible))
            settings.sync()

    def closeEvent(self, event):
        self.remember_visible(False)
        super().closeEvent(event)

    def set_workspace_visible(self, visible):
        if not visible:
            if not self._welcome_hidden:
                self._was_visible = not self.isHidden()
                self._welcome_hidden = True
                self.hide()
        elif self._welcome_hidden:
            self._welcome_hidden = False
            if self._was_visible:
                self.show()
