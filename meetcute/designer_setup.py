"""Configure the AI designer and browse provider models without blocking the editor."""
from __future__ import annotations

import os
import time

import shiboken6
from PySide6.QtCore import QSignalBlocker, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QCompleter, QDialog, QFormLayout, QGridLayout, QHBoxLayout, QLineEdit,
    QRadioButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from meetcute_designer.config import (
    MISSING_KEYS, PROVIDERS, DesignerConfig, url_is_loopback, validate_base_url,
)
from meetcute_designer.google_provider import detected_google_env_var
from meetcute_designer.image_models import image_choices, image_efforts, image_models, listed_images
from meetcute_designer.model_discovery import Catalog, discover_models
from meetcute_designer.providers import ProviderError
from meetcute_designer.thinking import AUTO, fallback_options, level_label, options

from .widgets import button, label


KEY_NOTICE = "Keys entered here are saved in plain text on this computer."
NOTICE = f"Model lists refresh without sending character text. {KEY_NOTICE}"
LOCAL_MODEL_HINT = ("Use an OpenAI-compatible server with tool calling, such as llama.cpp’s llama-server "
                    "with --jinja or MLX’s mlx_lm.server.")
UNENCRYPTED = "This address isn't on this computer, so the connection isn't encrypted."
PROVIDER_TITLES = {
    "google": "Google (Gemini)",
    "anthropic": "Anthropic (Claude)",
    "openai": "OpenAI",
    "openrouter": "OpenRouter",
    "local": "Local model server",
    "off": "Off",
}
KEY_PLACEHOLDERS = {
    "google": "AIza…", "anthropic": "sk-ant-…", "openai": "sk-…",
    "openrouter": "sk-or-…", "local": "Optional server key",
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


def _run_provider_check(config: DesignerConfig) -> tuple[str, Catalog]:
    models = discover_models(config)
    images = getattr(models, "image_models", ())
    if images:
        return f"{len(models)} chat · {len(images)} image models", models
    if not models:
        return "No suitable models listed. You can enter a model ID.", models
    noun = "model" if len(models) == 1 else "models"
    return f"{len(models)} {noun} available", models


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
            self.result.emit(self.generation, exc.message, False, {})
        except Exception:
            self.result.emit(self.generation, "Couldn’t load models. Try refreshing.", False, {})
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


def _model_picker(name: str) -> QComboBox:
    picker = QComboBox()
    picker.setEditable(True)
    picker.setAccessibleName(name)
    picker.lineEdit().setPlaceholderText("Choose a model or enter an ID")
    picker.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    picker.setMinimumContentsLength(14)
    picker.setMaxVisibleItems(12)
    picker.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
    picker.completer().setFilterMode(Qt.MatchFlag.MatchContains)
    picker.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    return picker


def _set_models(picker, models, selected):
    with QSignalBlocker(picker):
        picker.clear()
        picker.addItems(list(models))
        picker.setCurrentIndex(picker.findText(selected))
        if picker.currentIndex() == -1:
            picker.setEditText(selected)


def _set_levels(picker, levels, selected):
    with QSignalBlocker(picker):
        picker.clear()
        for level in levels:
            picker.addItem(level_label(level), level)
        picker.setCurrentIndex(max(0, picker.findData(selected)))


class _ProviderForm(QWidget):
    """Keep each provider's key, model and effort independent while switching pages."""

    def __init__(self, provider: str, config: DesignerConfig):
        super().__init__()
        self.provider = provider
        self.catalog = Catalog()
        self.levels_by_model = {}
        title = PROVIDER_TITLES[provider]
        self.form = QFormLayout(self)
        self.form.setContentsMargins(0, 4, 0, 4)
        self.form.setHorizontalSpacing(14)
        self.form.setVerticalSpacing(8)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        if provider == "local":
            self.url = QLineEdit(config.local_base_url)
            self.url.setAccessibleName("Local server address")
            self.form.addRow("Address", self.url)

        row, self.key, self.toggle = _secret_row(
            getattr(config, f"{provider}_api_key"), KEY_PLACEHOLDERS[provider], f"{title} API key"
        )
        self.form.addRow("API key", row)
        if provider != "local":
            env = f"{provider.upper()}_API_KEY"
            detected = detected_google_env_var() if provider == "google" else (
                env if os.environ.get(env, "").strip() else ""
            )
            if detected:
                self.env_hint = label(f"{detected} detected. Leave the key blank to use it.", "hint", True)
                _set_tone(self.env_hint, "success")
            else:
                names = "GEMINI_API_KEY or GOOGLE_API_KEY" if provider == "google" else env
                self.env_hint = label(f"Or set {names} in your environment.", "hint", True)
            self.form.addRow("", self.env_hint)

        self.model = _model_picker(f"{title} model")
        model = getattr(config, f"{provider}_model")
        if model:
            self.model.addItem(model)
        cached = getattr(config, f"{provider}_thinking_options")
        if cached:
            self.catalog[model] = options(cached.split(","))
        self.form.addRow("Chat model" if image_models(provider) else "Model", self.model)
        self.thinking = QComboBox()
        caption = "Thinking" if provider == "google" else "Reasoning"
        self.thinking.setAccessibleName(f"{title} {caption.lower()} level")
        self.form.addRow(caption, self.thinking)
        if provider == "local":
            self.form.addRow("", label(LOCAL_MODEL_HINT, "hint", True))

        self.levels_by_model[model] = getattr(config, f"{provider}_thinking_level")
        self.sync_thinking()
        self.model.currentTextChanged.connect(self.sync_thinking)
        self.thinking.currentIndexChanged.connect(self._remember_level)

        self.image_model = None
        if image_models(provider):
            self.image_model = _model_picker(f"{title} image model")
            self.image_model.setToolTip("Choose Off to disable image generation in chat.")
            self.form.addRow("Image model", self.image_model)
            caption = "Image thinking" if provider == "google" else "Image quality"
            self.image_effort = QComboBox()
            self.image_effort.setAccessibleName(f"{title} {caption.lower()}")
            self.image_effort.setToolTip("Auto uses the image model’s default. Higher levels may cost more.")
            self.form.addRow(caption, self.image_effort)
            selected = getattr(config, f"{provider}_image_model")
            cached = getattr(config, f"{provider}_image_options")
            self.catalog.image_models.extend(listed_images(provider, cached.split(",")))
            self.image_levels = {selected: getattr(config, f"{provider}_image_effort")}
            self._set_image_models(selected)
            self.image_model.currentTextChanged.connect(self.sync_image_effort)
            self.image_effort.currentIndexChanged.connect(self._remember_image_effort)

    def _set_image_models(self, selected):
        choices = image_choices(self.provider, selected, getattr(self.catalog, "image_models", ()))
        if selected.lower() == "off":
            selected = "Off"
        _set_models(self.image_model, (*choices, "Off"), selected)
        self.sync_image_effort()

    def _remember_image_effort(self):
        self.image_levels[self.image_model.currentText().strip()] = self.image_effort.currentData()

    def sync_image_effort(self):
        model = self.image_model.currentText().strip()
        levels = image_efforts(self.provider, model)
        _set_levels(self.image_effort, levels, self.image_levels.get(model, AUTO))
        self.form.setRowVisible(self.image_effort, len(levels) > 1)

    def _remember_level(self):
        self.levels_by_model[self.model.currentText().strip()] = self.thinking.currentData()

    def sync_thinking(self):
        model = self.model.currentText().strip()
        advertised = self.catalog.get(model)
        levels = advertised or fallback_options(self.provider, model)
        current = self.levels_by_model.get(model, AUTO)
        _set_levels(self.thinking, levels, current)
        self.form.setRowVisible(self.thinking, len(levels) > 1)
        if advertised and self.provider in ("google", "openai"):
            source = "Levels come from the provider’s model list or OpenRouter’s public catalog."
        elif advertised:
            source = "Levels reported by the provider."
        else:
            source = "Suggested levels based on this model’s API."
        self.thinking.setToolTip(f"{source} Auto uses the model’s default.")

    def set_catalog(self, catalog: Catalog):
        self.catalog = catalog
        model = self.model.currentText()
        if not model and self.provider == "local" and catalog:
            model = next(iter(catalog))
        _set_models(self.model, catalog, model)
        self.sync_thinking()
        if self.image_model is not None:
            self._set_image_models(self.image_model.currentText())

    def values(self) -> dict:
        prefix = f"designer/{self.provider}_"
        model = self.model.currentText().strip()
        values = {
            prefix + "model": model,
            prefix + "api_key": self.key.text().strip(),
            prefix + "thinking_level": self.thinking.currentData() or AUTO,
            prefix + "thinking_options": ",".join(self.catalog.get(model) or ()),
        }
        if self.image_model is not None:
            image = self.image_model.currentText().strip()
            values[prefix + "image_model"] = "off" if not image or image.lower() == "off" else image
            values[prefix + "image_effort"] = self.image_effort.currentData() or AUTO
            values[prefix + "image_options"] = ",".join(getattr(self.catalog, "image_models", ()))
        return values


class DesignerSetupDialog(QDialog):
    def __init__(self, parent, config: DesignerConfig, *, inline: bool = False):
        super().__init__(parent)
        self.inline = inline
        self.check_thread = None
        self._connected_checks: list[ConnectionCheck] = []
        self._check_generation = 0
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self.run_check)
        self._saved_local_url = config.local_base_url.rstrip("/")
        self._model_count_message = ""
        self._url_error = None
        self.setWindowTitle("Set up AI designer")
        self.setMinimumWidth(600)
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 24, 26, 22)
        root.setSpacing(10)

        header = QVBoxLayout()
        header.setSpacing(4)
        header.addWidget(label("Set up AI designer", "title", True))
        header.addWidget(label(
            "Choose a provider to see its models. You can also type a model ID.",
            "muted", True,
        ))
        root.addLayout(header)

        choices = QGridLayout()
        choices.setContentsMargins(0, 0, 0, 0)
        choices.setHorizontalSpacing(18)
        choices.setVerticalSpacing(8)
        group = QButtonGroup(self)
        self.provider_buttons = {}
        for index, key in enumerate(PROVIDERS):
            row, col = divmod(index, 2)
            radio = QRadioButton(PROVIDER_TITLES[key])
            radio.setAccessibleName(f"Provider {PROVIDER_TITLES[key]}")
            group.addButton(radio)
            choices.addWidget(radio, row, col)
            self.provider_buttons[key] = radio
        choices.setColumnStretch(0, 1)
        choices.setColumnStretch(1, 1)
        root.addLayout(choices)

        self.pages = _AdaptiveStack()

        self.forms = {name: _ProviderForm(name, config) for name in PROVIDERS if name != "off"}
        for page in self.forms.values():
            self.pages.addWidget(page)
        self.local_url = self.forms["local"].url
        off_page = QWidget()
        off_layout = QVBoxLayout(off_page)
        off_layout.setContentsMargins(0, 6, 0, 6)
        off_layout.addWidget(label("The AI designer stays out of the way. You can turn it back on anytime from View → Set up AI designer.", "hint", True))
        self.pages.addWidget(off_page)
        self._provider_pages = {**self.forms, "off": off_page}
        root.addWidget(self.pages)
        self.check_row = QWidget()
        check_bar = QHBoxLayout(self.check_row)
        check_bar.setContentsMargins(0, 0, 0, 0)
        check_bar.setSpacing(12)
        self.check_button = button("Refresh models", self.run_check)
        self.check_button.setToolTip("Check the connection and load the latest model list")
        check_bar.addWidget(self.check_button)
        self.check_result = label("", "muted", True)
        check_bar.addWidget(self.check_result, 1)
        root.addWidget(self.check_row)
        self.url_notice = label("", "notice", True)
        self.url_notice.hide()
        root.addWidget(self.url_notice)
        self.notice = label(NOTICE, "notice", True)
        root.addWidget(self.notice)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addStretch()
        actions.addWidget(button("Cancel", self.reject))
        self.save_button = button("Save", self.accept, "primary")
        self.save_button.setDefault(True)
        actions.addWidget(self.save_button)
        root.addLayout(actions)

        group.buttonToggled.connect(self._provider_changed)
        for page in self.forms.values():
            page.key.textChanged.connect(self._credentials_changed)
            page.model.currentTextChanged.connect(self._model_changed)
            if page.image_model is not None:
                page.image_model.currentTextChanged.connect(self._model_changed)
        self.local_url.textChanged.connect(self._credentials_changed)
        self.provider_buttons[config.provider if config.provider in PROVIDERS else "off"].setChecked(True)
        group.checkedButton().setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        self._schedule_refresh()

    def selected_provider(self) -> str:
        return next((key for key, radio in self.provider_buttons.items() if radio.isChecked()), "off")

    def _fit_height(self):
        current = self.pages.currentWidget()
        for index in range(self.pages.count()):
            page = self.pages.widget(index)
            policy = QSizePolicy.Policy.Preferred if page is current else QSizePolicy.Policy.Ignored
            page.setSizePolicy(QSizePolicy.Policy.Expanding, policy)
        # The stack otherwise reserves space for hidden providers' image controls.
        layout = self.layout()
        width = max(self.minimumWidth(), layout.sizeHint().width())
        margins = layout.contentsMargins()
        page_width = width - margins.left() - margins.right()
        page_height = current.heightForWidth(page_width) if current.hasHeightForWidth() else current.sizeHint().height()
        self.pages.setFixedHeight(max(current.minimumSizeHint().height(), page_height))
        layout.activate()
        self.setMinimumHeight(0)
        height = layout.totalHeightForWidth(width)
        self.resize(width, height if height > 0 else layout.sizeHint().height())

    def _provider_changed(self, _button, checked):
        if not checked:
            return
        provider = self.selected_provider()
        self.pages.setCurrentWidget(self._provider_pages[provider])
        if provider in ("google", "openai"):
            self.notice.setText(
                f"Your key and chats go directly to {'Google' if provider == 'google' else 'OpenAI'}. "
                "Image requests use this key and may cost extra. "
                f"OpenRouter’s public catalog suggests missing effort levels. {KEY_NOTICE}"
            )
        else:
            self.notice.setText(NOTICE)
        self.notice.setVisible(provider != "off")
        self.check_row.setVisible(provider != "off")
        self._schedule_refresh()

    def _credentials_changed(self):
        page = self.forms.get(self.selected_provider())
        if page is not None:
            page.set_catalog(Catalog())
        self._schedule_refresh(650)

    def _schedule_refresh(self, delay=150):
        self._refresh_timer.stop()
        self._check_generation += 1
        self._model_count_message = ""
        self.check_result.clear()
        self.check_button.setEnabled(True)
        self._validate_url()
        self._fit_height()
        if not self.isVisible() or self._url_error or self.selected_provider() == "off":
            return
        config = DesignerConfig.from_mapping(self.values())
        if config.provider == "local":
            # Never forward an existing credential automatically to a newly typed host.
            if (config.local_base_url != self._saved_local_url
                    and (config.api_key or not url_is_loopback(config.local_base_url))):
                return
        elif not config.api_key:
            return
        self._refresh_timer.start(delay)

    def _model_changed(self):
        if self._model_count_message:
            self._show_model_count()
        self._validate_url()
        self._fit_height()

    def _show_model_count(self):
        page = self.forms[self.selected_provider()]
        model = page.model.currentText().strip()
        image = page.image_model.currentText().strip() if page.image_model is not None else ""
        images = getattr(page.catalog, "image_models", ())
        if model and model not in page.catalog:
            self.check_result.setText(f"{self._model_count_message}. The current ID isn’t listed.")
            _set_tone(self.check_result, "warning")
        elif (hasattr(page.catalog, "image_models") and image and image.lower() != "off"
              and image.removeprefix("models/") not in images):
            self.check_result.setText(f"{self._model_count_message}. The image ID isn’t listed.")
            _set_tone(self.check_result, "warning")
        else:
            self.check_result.setText(self._model_count_message)
            _set_tone(self.check_result, "success")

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
        values = {"designer/provider": self.selected_provider(), "designer/local_base_url": url}
        for form in self.forms.values():
            values.update(form.values())
        return values

    def accept(self):
        config = DesignerConfig.from_mapping(self.values())
        name = config.provider
        if name == "off":
            super().accept()
            return
        page = self.forms[name]
        if self._url_error:
            error, field = self._url_error, self.local_url
        elif name in ("google", "openai", "openrouter") and not config.api_key:
            error, field = MISSING_KEYS[name], page.key
        elif not page.model.currentText().strip():
            error, field = "Choose a model or enter its ID.", page.model
        else:
            super().accept()
            return
        self.url_notice.setText(error)
        _set_tone(self.url_notice, "error")
        self.url_notice.show()
        field.setFocus()
        self._fit_height()

    def _disconnect_checks(self):
        self._refresh_timer.stop()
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
        self._refresh_timer.stop()
        self._check_generation += 1
        generation = self._check_generation
        config = DesignerConfig.from_mapping(self.values())
        self._model_count_message = ""
        self.check_result.setText("Loading models…")
        _set_tone(self.check_result, "info")
        self.check_result.show()
        self._fit_height()
        if self.inline:
            try:
                message, models = _run_provider_check(config)
                self._on_check_result(generation, message, True, models)
            except ProviderError as exc:
                self._on_check_result(generation, exc.message, False, {})
            except Exception:
                self._on_check_result(generation, "Couldn’t load models. Try refreshing.", False, {})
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
        if ok and self.selected_provider() in self.forms:
            page = self.forms[self.selected_provider()]
            page.set_catalog(models)
            if models or getattr(models, "image_models", ()):
                self._model_count_message = message
                self._show_model_count()
        self._fit_height()

    @Slot(int)
    def _check_done(self, generation: int | None = None):
        if not shiboken6.isValid(self):
            return
        self._connected_checks = [t for t in self._connected_checks if shiboken6.isValid(t) and t.isRunning()]
        if generation is None or generation == self._check_generation:
            self.check_button.setEnabled(self.selected_provider() != "off")
