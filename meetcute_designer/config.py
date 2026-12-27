"""Designer settings as plain values, and the provider they describe."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

from .anthropic_provider import (
    DEFAULT_MODEL as ANTHROPIC_DEFAULT_MODEL,
    DEFAULT_THINKING_LEVEL as ANTHROPIC_DEFAULT_THINKING_LEVEL,
    AnthropicProvider,
)
from .google_provider import (
    DEFAULT_MODEL as GOOGLE_DEFAULT_MODEL,
    DEFAULT_THINKING_LEVEL as GOOGLE_DEFAULT_THINKING_LEVEL,
    MISSING_KEY_MESSAGE as GOOGLE_MISSING_KEY_MESSAGE,
    GoogleProvider,
    normalize_thinking_level,
    resolve_google_api_key,
)
from .image_models import image_choices, image_efforts, image_models, listed_images
from .openai_provider import MISSING_KEY_MESSAGE as OPENAI_MISSING_KEY_MESSAGE, OpenAIProvider, resolve_openai_api_key
from .providers import LocalServerProvider, OpenRouterProvider, Provider, ProviderError
from .thinking import AUTO, fallback_options, options


PROVIDERS = ("google", "anthropic", "openai", "openrouter", "local", "off")
URL_RULE = "Use an http or https address, such as http://localhost:8080/v1."
MISSING_KEYS = {
    "google": GOOGLE_MISSING_KEY_MESSAGE,
    "openai": OPENAI_MISSING_KEY_MESSAGE,
    "openrouter": "Add an OpenRouter API key or set OPENROUTER_API_KEY.",
    "anthropic": "Add an Anthropic API key or set ANTHROPIC_API_KEY.",
}


@dataclass(frozen=True)
class DesignerConfig:
    provider: str = "google"
    google_model: str = GOOGLE_DEFAULT_MODEL
    google_thinking_level: str = GOOGLE_DEFAULT_THINKING_LEVEL
    google_api_key: str = ""
    anthropic_model: str = ANTHROPIC_DEFAULT_MODEL
    anthropic_api_key: str = ""
    local_base_url: str = "http://localhost:8080/v1"
    local_model: str = ""
    local_api_key: str = ""
    openai_model: str = ""
    openai_api_key: str = ""
    openrouter_model: str = ""
    openrouter_api_key: str = ""
    openai_thinking_level: str = AUTO
    openrouter_thinking_level: str = AUTO
    anthropic_thinking_level: str = ANTHROPIC_DEFAULT_THINKING_LEVEL
    local_thinking_level: str = AUTO
    # Only cache the selected model's advertised options so the dock works offline.
    # Empty means no metadata. "AUTO" means the API explicitly offers no overrides.
    google_thinking_options: str = ""
    anthropic_thinking_options: str = ""
    openai_thinking_options: str = ""
    openrouter_thinking_options: str = ""
    local_thinking_options: str = ""
    google_image_model: str = image_models("google")[0]
    google_image_effort: str = AUTO
    google_image_options: str = ""
    openai_image_model: str = image_models("openai")[0]
    openai_image_effort: str = AUTO
    openai_image_options: str = ""

    @classmethod
    def from_mapping(cls, values: Mapping) -> "DesignerConfig":
        clean = {}
        for key, default in DEFAULTS.items():
            value = values.get(key) if isinstance(values, Mapping) else None
            clean[key.removeprefix("designer/")] = default if value is None else str(value).strip()
        if clean["provider"] not in PROVIDERS:
            clean["provider"] = "off"
        for provider in PROVIDERS:
            if provider == "off":
                continue
            model_key = f"{provider}_model"
            clean[model_key] = clean[model_key] or DEFAULTS[f"designer/{model_key}"]
            cached = clean[f"{provider}_thinking_options"]
            key = f"{provider}_thinking_level"
            level = clean[key].upper() or AUTO
            if cached:
                allowed = options(cached.split(","))
                clean[f"{provider}_thinking_options"] = ",".join(allowed)
                level = level if level in allowed else AUTO
            elif provider == "google":
                level = normalize_thinking_level(level)
            clean[key] = level
        for provider in ("google", "openai"):
            key = f"{provider}_image_model"
            model = clean[key].removeprefix("models/") if provider == "google" else clean[key]
            clean[key] = "off" if not model or model.lower() == "off" else model
            key = f"{provider}_image_effort"
            effort = clean[key].upper()
            clean[key] = effort if effort in image_efforts(provider, model) else AUTO
            key = f"{provider}_image_options"
            clean[key] = ",".join(listed_images(provider, clean[key].split(",")))
        return cls(**clean)

    def as_mapping(self) -> dict:
        return {f"designer/{name}": value for name, value in asdict(self).items()}

    @property
    def model(self) -> str:
        return getattr(self, f"{self.provider}_model", "")

    @property
    def image_model(self) -> str:
        model = getattr(self, f"{self.provider}_image_model", "").strip()
        return "" if model.lower() == "off" else model

    @property
    def image_effort(self) -> str:
        effort = getattr(self, f"{self.provider}_image_effort", AUTO).upper()
        return effort if effort in image_efforts(self.provider, self.image_model) else AUTO

    @property
    def image_options(self) -> tuple[str, ...]:
        cached = getattr(self, f"{self.provider}_image_options", "")
        return image_choices(self.provider, self.image_model, cached.split(","))

    @property
    def api_key(self) -> str:
        """Resolve the active credential without ever saving an environment variable."""
        if self.provider not in MISSING_KEYS:
            return self.local_api_key if self.provider == "local" else ""
        if self.provider == "google":
            return resolve_google_api_key(self.google_api_key)[0]
        if self.provider == "openai":
            return resolve_openai_api_key(self.openai_api_key)
        return (getattr(self, f"{self.provider}_api_key", "")
                or os.environ.get(f"{self.provider.upper()}_API_KEY", "").strip())

    @property
    def thinking_options(self) -> tuple[str, ...]:
        cached = getattr(self, f"{self.provider}_thinking_options", "")
        return options(cached.split(",")) if cached else fallback_options(self.provider, self.model)

    @property
    def is_configured(self) -> bool:
        return bool(self.model and (self.provider in ("anthropic", "local") or self.api_key))


DEFAULTS = DesignerConfig().as_mapping()


def validate_base_url(url: str) -> str:
    url = str(url or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(URL_RULE)
    return url.rstrip("/")


def url_is_loopback(url: str) -> bool:
    try:
        host = (urlsplit(str(url)).hostname or "").lower()
    except ValueError:
        return False
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")


def make_provider(config: DesignerConfig) -> Provider:
    name = config.provider
    if name == "off" or name not in PROVIDERS:
        raise ProviderError("not_configured", "The AI designer isn't set up yet.")
    if name in ("google", "openai", "openrouter") and not config.api_key:
        raise ProviderError("not_configured", MISSING_KEYS[name])
    if not config.model:
        raise ProviderError("model", "Choose a model in Set up AI designer.")

    levels = config.thinking_options
    level = getattr(config, f"{name}_thinking_level")
    if level not in levels:
        level = AUTO
    if name == "google":
        provider = GoogleProvider(model=config.model, api_key=config.google_api_key, thinking_level=level,
                                  image_model=config.image_model, image_effort=config.image_effort)
    elif name == "anthropic":
        provider = AnthropicProvider(model=config.model, api_key=config.anthropic_api_key, thinking_level=level)
    elif name == "openai":
        provider = OpenAIProvider(model=config.model, api_key=config.openai_api_key, thinking_level=level,
                                  image_model=config.image_model, image_effort=config.image_effort)
    elif name == "openrouter":
        provider = OpenRouterProvider(model=config.model, api_key=config.api_key, thinking_level=level)
    else:
        try:
            base_url = validate_base_url(config.local_base_url)
        except ValueError as exc:
            raise ProviderError("not_running", str(exc)) from None
        provider = LocalServerProvider(base_url=base_url, model=config.model, api_key=config.local_api_key,
                                       thinking_level=level)
    provider.thinking_options = levels
    if name in ("google", "openai"):
        provider.image_options = config.image_options
    return provider
