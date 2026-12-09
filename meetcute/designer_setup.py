"""Choose where the AI designer's words come from: Google Gemini, Anthropic, local server, or off."""
from __future__ import annotations

import os
import time

import shiboken6
from PySide6.QtCore import QSignalBlocker, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QFormLayout, QGridLayout, QHBoxLayout, QLineEdit,
    QRadioButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from meetcute_designer.config import (
    DEFAULTS, DesignerConfig, PROVIDERS, make_provider, url_is_loopback, validate_base_url,
)
from meetcute_designer.google_provider import (
    DEFAULT_MODEL as GOOGLE_DEFAULT_MODEL,
    DEFAULT_THINKING_LEVEL as GOOGLE_DEFAULT_THINKING_LEVEL,
    MISSING_KEY_MESSAGE as MISSING_GOOGLE_KEY,
    THINKING_LEVELS,
    GoogleProvider,
    detected_google_env_var,
)
from meetcute_designer.providers import LocalServerProvider, ProviderError

from .widgets import button, label


NOTICE = ("Your character's text is sent to this provider while you chat. "
          "Keys are stored in MEETC#TE's settings as plain text.")
GOOGLE_KEY_HINT = "Leave blank to use GEMINI_API_KEY or GOOGLE_API_KEY from your environment."
GOOGLE_MODELS = ("gemini-4-neon", "gemini-4-hydrogen", "gemini-2.5-pro", "gemini-2.5-flash")
THINKING_CHOICES = (
    ("XHIGH", "Highest (XHigh) — deepest reasoning"),
    ("HIGH", "High — balanced reasoning"),
    ("MEDIUM", "Medium — faster replies"),
    ("LOW", "Low — quick & light"),
)
ANTHROPIC_KEY_HINT = "Leave blank to use the ANTHROPIC_API_KEY environment variable."
ANTHROPIC_ENV_DETECTED = "ANTHROPIC_API_KEY is detected in your environment — you can leave API key blank."
LOCAL_MODEL_HINT = ("Run llama.cpp's llama-server with --jinja, or MLX's mlx_lm.server; both listen at port 8080. "
                    "Click Test connection to discover loaded models (even while Model is blank): llama-server "
                    "accepts any name, mlx_lm.server needs the model path. Pick a model that can call tools.")
UNENCRYPTED = "This address isn't on this computer, so the connection isn't encrypted."
MISSING_LOCAL_MODEL = "Enter a model name, or click Test connection to discover models from your server."
PROVIDER_TITLES = {
    "google": "Google (Gemini)",
    "anthropic": "Anthropic (Claude)",
    "local": "Local model server",
    "off": "Off",
}
CHECK_WAIT_MS = 12000

_PENDING = set()


def pending_checks():
    return [thread for thread in list(_PENDING) if shiboken6.isValid(thread) and thread.isRunning()]


def wait_for_checks(timeout_ms=CHECK_WAIT_MS):
    """Let running checks end before the application goes away within one shared deadline."""
    deadline = time.monotonic() + max(0, int(timeout_ms)) / 1000.0
    for thread in list(_PENDING):
        if not shiboken6.isValid(thread):
            _PENDING.discard(thread)
            continue
        remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
        thread.wait(remaining_ms)


def _release(thread):
    _PENDING.discard(thread)
    if shiboken6.isValid(thread):
        thread.deleteLater()


def _set_tone(widget, tone: str | None) -> None:
    value = tone or ""
    if widget.property("tone") != value:
        widget.setProperty("tone", value)
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
        widget.update()


def _run_provider_check(config: DesignerConfig) -> tuple[str, list[str]]:
    if config.provider == "local" and not config.local_model:
        try:
            base_url = validate_base_url(config.local_base_url)
        except ValueError as exc:
            raise ProviderError("not_running", str(exc)) from None
        provider = LocalServerProvider(base_url=base_url, model="", api_key=config.local_api_key)
    elif config.provider == "google" and not config.has_google_key:
        raise ProviderError("auth", MISSING_GOOGLE_KEY)
    else:
        provider = make_provider(config)
    if hasattr(provider, "check_details"):
        return provider.check_details()
    return provider.check(), []


class _AdaptiveStack(QStackedWidget):
    """Sizes itself to the active page so compact tabs like Off have no dead space."""

    def sizeHint(self):
        current = self.currentWidget()
        return current.sizeHint() if current is not None else super().sizeHint()

    def minimumSizeHint(self):
        current = self.currentWidget()
        return current.minimumSizeHint() if current is not None else super().minimumSizeHint()


class ConnectionCheck(QThread):
    """Ask the chosen provider whether it answers, off the GUI thread."""

    result = Signal(int, str, bool, object)
    done_generation = Signal(int)

    def __init__(self, config, generation: int = 0, parent=None):
        super().__init__(parent)
        self.config = config
        self.generation = generation

    def run(self):
        try:
            message, models = _run_provider_check(self.config)
            self.result.emit(self.generation, message, True, models)
        except ProviderError as exc:
            self.result.emit(self.generation, exc.message, False, [])
        except Exception as exc:
            self.result.emit(self.generation, f"The provider returned an error: {exc}", False, [])
        finally:
            self.done_generation.emit(self.generation)


def _secret_row(text: str, placeholder: str, accessible_name: str):
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    field = QLineEdit(text)
    field.setEchoMode(QLineEdit.EchoMode.Password)
    field.setPlaceholderText(placeholder)
    field.setAccessibleName(accessible_name)
    toggle = button("Show", lambda: None, "quiet")
    toggle.setCheckable(True)
    toggle.setAccessibleName(f"Show or hide {accessible_name}")

    def _toggle(checked: bool):
        field.setEchoMode(QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password)
        toggle.setText("Hide" if checked else "Show")

    toggle.toggled.connect(_toggle)
    layout.addWidget(field, 1)
    layout.addWidget(toggle)
    return row, field, toggle


class DesignerSetupDialog(QDialog):
    def __init__(self, parent, config: DesignerConfig, *, inline: bool = False):
        super().__init__(parent)
        self.inline = inline
        self.check_thread = None
        self._connected_checks: list[ConnectionCheck] = []
        self._check_generation = 0
        self._url_error = None
        self.setWindowTitle("Set up AI designer")
        self.setMinimumWidth(600)
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 24, 26, 22)
        root.setSpacing(14)

        header = QVBoxLayout()
        header.setSpacing(4)
        header.addWidget(label("Set up AI designer", "title", True))
        header.addWidget(label(
            "Defaults to Google Gemini 4 Neon with highest thinking (XHigh). Nothing is sent until you add a key or pick a server.",
            "muted", True,
        ))
        root.addLayout(header)

        choices = QGridLayout()
        choices.setContentsMargins(0, 0, 0, 0)
        choices.setHorizontalSpacing(18)
        choices.setVerticalSpacing(8)
        group = QButtonGroup(self)
        self.provider_buttons = {}
        provider_grid = (
            ("google", 0, 0),
            ("anthropic", 0, 1),
            ("local", 1, 0),
            ("off", 1, 1),
        )
        for key, row, col in provider_grid:
            radio = QRadioButton(PROVIDER_TITLES[key])
            radio.setAccessibleName(f"Provider {PROVIDER_TITLES[key]}")
            group.addButton(radio)
            choices.addWidget(radio, row, col)
            self.provider_buttons[key] = radio
        choices.setColumnStretch(0, 1)
        choices.setColumnStretch(1, 1)
        root.addLayout(choices)

        self.pages = _AdaptiveStack()

        google_page = QWidget()
        google_form = QFormLayout(google_page)
        google_form.setContentsMargins(0, 4, 0, 4)
        google_form.setHorizontalSpacing(14)
        google_form.setVerticalSpacing(10)
        self.google_model = QComboBox()
        self.google_model.setEditable(True)
        self.google_model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.google_model.setAccessibleName("Google Gemini model")
        for model_id in GOOGLE_MODELS:
            self.google_model.addItem(model_id)
        current_google_model = config.google_model or GOOGLE_DEFAULT_MODEL
        if self.google_model.findText(current_google_model) < 0:
            self.google_model.insertItem(0, current_google_model)
        self.google_model.setCurrentText(current_google_model)

        self.google_thinking = QComboBox()
        self.google_thinking.setAccessibleName("Google Gemini thinking level")
        for level, caption in THINKING_CHOICES:
            self.google_thinking.addItem(caption, level)
        thinking_idx = self.google_thinking.findData(config.google_thinking_level or GOOGLE_DEFAULT_THINKING_LEVEL)
        self.google_thinking.setCurrentIndex(thinking_idx if thinking_idx >= 0 else 0)

        google_key_row, self.google_key, self.google_key_toggle = _secret_row(
            config.google_api_key, "AIza…", "Google Gemini API key"
        )
        google_form.addRow("Model", self.google_model)
        google_form.addRow("Thinking", self.google_thinking)
        google_form.addRow("API key", google_key_row)
        google_env = detected_google_env_var()
        if google_env:
            self.google_env_hint = label(
                f"{google_env} is detected in your environment — you can leave API key blank.",
                "notice", True,
            )
            _set_tone(self.google_env_hint, "success")
        else:
            self.google_env_hint = label(GOOGLE_KEY_HINT, "hint", True)
        google_form.addRow("", self.google_env_hint)
        self.pages.addWidget(google_page)

        anthropic_page = QWidget()
        anthropic_form = QFormLayout(anthropic_page)
        anthropic_form.setContentsMargins(0, 4, 0, 4)
        anthropic_form.setHorizontalSpacing(14)
        anthropic_form.setVerticalSpacing(10)
        self.anthropic_model = QLineEdit(config.anthropic_model)
        self.anthropic_model.setAccessibleName("Anthropic model")
        key_row, self.anthropic_key, self.anthropic_key_toggle = _secret_row(
            config.anthropic_api_key, "sk-ant-…", "Anthropic API key"
        )
        anthropic_form.addRow("Model", self.anthropic_model)
        anthropic_form.addRow("API key", key_row)
        env_present = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
        if env_present:
            self.anthropic_env_hint = label(ANTHROPIC_ENV_DETECTED, "notice", True)
            _set_tone(self.anthropic_env_hint, "success")
        else:
            self.anthropic_env_hint = label(ANTHROPIC_KEY_HINT, "hint", True)
        anthropic_form.addRow("", self.anthropic_env_hint)
        self.pages.addWidget(anthropic_page)

        local_page = QWidget()
        local_form = QFormLayout(local_page)
        local_form.setContentsMargins(0, 4, 0, 4)
        local_form.setHorizontalSpacing(14)
        local_form.setVerticalSpacing(10)
        self.local_url = QLineEdit(config.local_base_url)
        self.local_url.setAccessibleName("Local server address")
        self.local_model = QLineEdit(config.local_model)
        self.local_model.setAccessibleName("Local model")
        self.local_model.setPlaceholderText("mlx-community/Qwen2.5-7B-Instruct-4bit")
        self.discovered_models = QComboBox()
        self.discovered_models.setAccessibleName("Discovered local models")
        self.discovered_models.currentTextChanged.connect(self._picked_discovered_model)
        self._discovered_label = label("Detected", "muted")
        self._discovered_label.hide()
        self.discovered_models.hide()
        local_key_row, self.local_key, self.local_key_toggle = _secret_row(
            config.local_api_key, "Only if your server asks for one", "Local server key"
        )
        local_form.addRow("Address", self.local_url)
        local_form.addRow("Model", self.local_model)
        local_form.addRow(self._discovered_label, self.discovered_models)
        local_form.addRow("", label(LOCAL_MODEL_HINT, "hint", True))
        local_form.addRow("Key", local_key_row)
        self.pages.addWidget(local_page)

        off_page = QWidget()
        off_layout = QVBoxLayout(off_page)
        off_layout.setContentsMargins(0, 6, 0, 6)
        off_layout.addWidget(label("The AI designer stays out of the way. You can turn it back on anytime from View → Set up AI designer.", "hint", True))
        self.pages.addWidget(off_page)
        self._provider_pages = {
            "google": google_page,
            "anthropic": anthropic_page,
            "local": local_page,
            "off": off_page,
        }

        root.addWidget(self.pages)

        self.url_notice = label("", "notice", True)
        self.url_notice.hide()
        root.addWidget(self.url_notice)
        self.notice = label(NOTICE, "notice", True)
        root.addWidget(self.notice)

        self.check_row = QWidget()
        check_layout = QVBoxLayout(self.check_row)
        check_layout.setContentsMargins(0, 0, 0, 0)
        check_layout.setSpacing(6)
        check_bar = QHBoxLayout()
        check_bar.setContentsMargins(0, 0, 0, 0)
        self.check_button = button("Test connection", self.run_check)
        check_bar.addWidget(self.check_button)
        check_bar.addStretch()
        check_layout.addLayout(check_bar)
        self.check_result = label("", "notice", True)
        self.check_result.hide()
        check_layout.addWidget(self.check_result)
        root.addWidget(self.check_row)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addStretch()
        actions.addWidget(button("Cancel", self.reject))
        self.save_button = button("Save", self.accept, "primary")
        self.save_button.setDefault(True)
        actions.addWidget(self.save_button)
        root.addLayout(actions)

        for key, radio in self.provider_buttons.items():
            radio.toggled.connect(self._provider_changed)
        self.google_key.textChanged.connect(self._google_key_changed)
        self.local_url.textChanged.connect(self._validate_url)
        self.local_model.textChanged.connect(self._local_model_changed)
        self.provider_buttons[config.provider if config.provider in PROVIDERS else "google"].setChecked(True)
        self._provider_changed()

    def selected_provider(self) -> str:
        return next((key for key, radio in self.provider_buttons.items() if radio.isChecked()), "off")

    def _fit_height(self):
        current = self.pages.currentWidget()
        for index in range(self.pages.count()):
            page = self.pages.widget(index)
            policy = QSizePolicy.Policy.Preferred if page is current else QSizePolicy.Policy.Ignored
            page.setSizePolicy(QSizePolicy.Policy.Expanding, policy)
            page.adjustSize()
        self.pages.updateGeometry()
        if self.layout() is not None:
            self.layout().activate()
        self.setMinimumHeight(0)
        hint = self.layout().sizeHint() if self.layout() is not None else self.sizeHint()
        self.resize(max(self.minimumWidth(), hint.width()), hint.height())

    def _provider_changed(self, *_):
        self._check_generation += 1
        provider = self.selected_provider()
        page = self._provider_pages.get(provider)
        if page is not None:
            self.pages.setCurrentWidget(page)
        active = provider != "off"
        self.notice.setVisible(active)
        self.check_row.setVisible(active)
        self.check_button.setEnabled(active)
        self.check_result.setText("")
        self.check_result.hide()
        self._validate_url()
        self._fit_height()

    def _google_key_changed(self, *_):
        if self.url_notice.isVisible() and self.url_notice.text() == MISSING_GOOGLE_KEY and self.google_key.text().strip():
            self.url_notice.hide()
            self._fit_height()

    def _local_model_changed(self, *_):
        if self.url_notice.isVisible() and self.url_notice.text() == MISSING_LOCAL_MODEL and self.local_model.text().strip():
            self._validate_url()
            self._fit_height()

    def _picked_discovered_model(self, model_id: str):
        if model_id.strip():
            self.local_model.setText(model_id.strip())

    def _validate_url(self, *_):
        self._url_error = None
        if self.selected_provider() != "local":
            self.url_notice.hide()
            return
        try:
            url = validate_base_url(self.local_url.text())
        except ValueError as exc:
            self._url_error = str(exc)
            self.url_notice.setText(self._url_error)
            _set_tone(self.url_notice, "error")
            self.url_notice.show()
            return
        if url.startswith("http://") and not url_is_loopback(url):
            self.url_notice.setText(UNENCRYPTED)
            _set_tone(self.url_notice, "warning")
            self.url_notice.show()
        else:
            self.url_notice.hide()

    def values(self) -> dict:
        url = self.local_url.text().strip()
        try:
            url = validate_base_url(url)
        except ValueError:
            pass
        thinking = self.google_thinking.currentData()
        if thinking not in THINKING_LEVELS:
            thinking = GOOGLE_DEFAULT_THINKING_LEVEL
        values = dict(DEFAULTS)
        values.update({
            "designer/provider": self.selected_provider(),
            "designer/google_model": self.google_model.currentText().strip() or DEFAULTS["designer/google_model"],
            "designer/google_thinking_level": thinking,
            "designer/google_api_key": self.google_key.text().strip(),
            "designer/anthropic_model": self.anthropic_model.text().strip() or DEFAULTS["designer/anthropic_model"],
            "designer/anthropic_api_key": self.anthropic_key.text().strip(),
            "designer/local_base_url": url,
            "designer/local_model": self.local_model.text().strip(),
            "designer/local_api_key": self.local_key.text().strip(),
        })
        return values

    def accept(self):
        provider = self.selected_provider()
        if provider == "google":
            if not self.google_key.text().strip() and not detected_google_env_var():
                self.url_notice.setText(MISSING_GOOGLE_KEY)
                _set_tone(self.url_notice, "error")
                self.url_notice.show()
                self.google_key.setFocus()
                self._fit_height()
                return
        elif provider == "local":
            if self._url_error:
                self.url_notice.setText(self._url_error)
                _set_tone(self.url_notice, "error")
                self.url_notice.show()
                self._fit_height()
                return
            if not self.local_model.text().strip():
                self.url_notice.setText(MISSING_LOCAL_MODEL)
                _set_tone(self.url_notice, "error")
                self.url_notice.show()
                self.local_model.setFocus()
                self._fit_height()
                return
        super().accept()

    def _disconnect_checks(self):
        self._check_generation += 1
        for thread in list(self._connected_checks):
            if shiboken6.isValid(thread):
                for sig, slot in ((thread.result, self._on_check_result), (thread.done_generation, self._check_done)):
                    try:
                        sig.disconnect(slot)
                    except (RuntimeError, TypeError):
                        pass
        self._connected_checks.clear()

    def done(self, result):
        self._disconnect_checks()
        super().done(result)

    def closeEvent(self, event):
        self._disconnect_checks()
        super().closeEvent(event)

    def run_check(self):
        self._check_generation += 1
        generation = self._check_generation
        config = DesignerConfig.from_mapping(self.values())
        self.check_result.setText("Checking…")
        _set_tone(self.check_result, "info")
        self.check_result.show()
        self._fit_height()
        if self.inline:
            try:
                message, models = _run_provider_check(config)
                self._on_check_result(generation, message, True, models)
            except ProviderError as exc:
                self._on_check_result(generation, exc.message, False, [])
            except Exception as exc:
                self._on_check_result(generation, f"The provider returned an error: {exc}", False, [])
            return
        self.check_button.setEnabled(False)
        thread = ConnectionCheck(config, generation)
        _PENDING.add(thread)
        self._connected_checks.append(thread)
        thread.result.connect(self._on_check_result)
        thread.done_generation.connect(self._check_done)
        thread.finished.connect(lambda thread=thread: _release(thread))
        self.check_thread = thread
        thread.start()

    @Slot(int, str, bool, object)
    def _on_check_result(self, generation: int, message: str, ok: bool, models=()):
        if not shiboken6.isValid(self) or generation != self._check_generation:
            return
        self._check_finished(message, ok, models)

    def _check_finished(self, message, ok, models=()):
        if not shiboken6.isValid(self):
            return
        self.check_result.setText(message)
        _set_tone(self.check_result, "success" if ok else "error")
        self.check_result.show()
        if ok and models and self.selected_provider() == "local":
            current_model = self.local_model.text().strip()
            with QSignalBlocker(self.discovered_models):
                self.discovered_models.clear()
                self.discovered_models.addItems(list(models))
                if current_model and current_model in models:
                    self.discovered_models.setCurrentText(current_model)
                else:
                    self.discovered_models.setCurrentIndex(0)
            self._discovered_label.show()
            self.discovered_models.show()
            if not current_model:
                self.local_model.setText(models[0])
        self._fit_height()

    @Slot(int)
    def _check_done(self, generation: int | None = None):
        if not shiboken6.isValid(self):
            return
        self._connected_checks = [t for t in self._connected_checks if shiboken6.isValid(t) and t.isRunning()]
        if generation is None or generation == self._check_generation:
            self.check_button.setEnabled(self.selected_provider() != "off")
