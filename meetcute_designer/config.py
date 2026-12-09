"""Designer settings as plain values, and the provider they describe."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from .anthropic_provider import AnthropicProvider
from .google_provider import (
    DEFAULT_MODEL as GOOGLE_DEFAULT_MODEL,
    DEFAULT_THINKING_LEVEL as GOOGLE_DEFAULT_THINKING_LEVEL,
    MISSING_KEY_MESSAGE as GOOGLE_MISSING_KEY_MESSAGE,
    GoogleProvider,
    normalize_thinking_level,
    resolve_google_api_key,
)
from .providers import LocalServerProvider, Provider, ProviderError


PROVIDERS = ("google", "anthropic", "local", "off")
DEFAULTS = {
    "designer/provider": "google",
    "designer/google_model": GOOGLE_DEFAULT_MODEL,
    "designer/google_thinking_level": GOOGLE_DEFAULT_THINKING_LEVEL,
    "designer/google_api_key": "",
    "designer/anthropic_model": "claude-opus-5-5",
    "designer/anthropic_api_key": "",
    "designer/local_base_url": "http://localhost:8080/v1",
    "designer/local_model": "",
    "designer/local_api_key": "",
}
URL_RULE = "Use an http or https address, such as http://localhost:8080/v1."


@dataclass(frozen=True)
class DesignerConfig:
    provider: str
    google_model: str
    google_thinking_level: str
    google_api_key: str
    anthropic_model: str
    anthropic_api_key: str
    local_base_url: str
    local_model: str
    local_api_key: str

    @classmethod
    def from_mapping(cls, values: Mapping) -> "DesignerConfig":
        """Missing or None values take the default; everything is text, stripped."""
        clean = {}
        for key, default in DEFAULTS.items():
            value = values.get(key) if isinstance(values, Mapping) else None
            clean[key] = default if value is None else str(value).strip()
        if clean["designer/provider"] not in PROVIDERS:
            clean["designer/provider"] = "off"
        if not clean["designer/google_model"]:
            clean["designer/google_model"] = DEFAULTS["designer/google_model"]
        clean["designer/google_thinking_level"] = normalize_thinking_level(clean["designer/google_thinking_level"])
        if not clean["designer/anthropic_model"]:
            clean["designer/anthropic_model"] = DEFAULTS["designer/anthropic_model"]
        return cls(
            provider=clean["designer/provider"],
            google_model=clean["designer/google_model"],
            google_thinking_level=clean["designer/google_thinking_level"],
            google_api_key=clean["designer/google_api_key"],
            anthropic_model=clean["designer/anthropic_model"],
            anthropic_api_key=clean["designer/anthropic_api_key"],
            local_base_url=clean["designer/local_base_url"],
            local_model=clean["designer/local_model"],
            local_api_key=clean["designer/local_api_key"],
        )

    def as_mapping(self) -> dict:
        return {
            "designer/provider": self.provider,
            "designer/google_model": self.google_model,
            "designer/google_thinking_level": self.google_thinking_level,
            "designer/google_api_key": self.google_api_key,
            "designer/anthropic_model": self.anthropic_model,
            "designer/anthropic_api_key": self.anthropic_api_key,
            "designer/local_base_url": self.local_base_url,
            "designer/local_model": self.local_model,
            "designer/local_api_key": self.local_api_key,
        }

    @property
    def has_google_key(self) -> bool:
        return bool(resolve_google_api_key(self.google_api_key)[0])

    @property
    def is_configured(self) -> bool:
        if self.provider == "off":
            return False
        if self.provider == "google":
            return self.has_google_key
        return True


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
    if config.provider == "google":
        if not config.has_google_key:
            raise ProviderError("not_configured", GOOGLE_MISSING_KEY_MESSAGE)
        return GoogleProvider(
            model=config.google_model,
            api_key=config.google_api_key,
            thinking_level=config.google_thinking_level,
        )
    if config.provider == "anthropic":
        return AnthropicProvider(model=config.anthropic_model, api_key=config.anthropic_api_key)
    if config.provider == "local":
        if not config.local_model:
            raise ProviderError("model", "Choose a model name in Set up AI designer.")
        try:
            base_url = validate_base_url(config.local_base_url)
        except ValueError as exc:
            raise ProviderError("not_running", str(exc)) from None
        return LocalServerProvider(base_url=base_url, model=config.local_model, api_key=config.local_api_key)
    raise ProviderError("not_configured", "The AI designer isn't set up yet.")
