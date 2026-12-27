"""Image model choices for the native Images and Gemini generateContent APIs."""
from __future__ import annotations

import re
from collections.abc import Iterable

from .thinking import AUTO


def image_models(provider: str) -> tuple[str, ...]:
    """Offline choices, with the default first. Discovery uses the same API key as chat."""
    if provider == "openai":
        return (
            "gpt-image-2.5-sunburst", "gpt-image-2.5-flare",
            "gpt-image-2.6-sunburst", "gpt-image-2.6-flare", "gpt-image-2",
        )
    if provider == "google":
        return (
            "gemini-nano-banana-3", "gemini-nano-banana-2.1", "gemini-3.1-flash-image",
            "gemini-3.1-flash-lite-image", "gemini-3-pro-image", "gemini-2.5-flash-image",
        )
    return ()


def is_image_model(provider: str, model: str) -> bool:
    """Only list families served by our image endpoints, excluding DALL·E and Imagen."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", model):
        return False
    name = model.lower()
    if provider == "openai":
        return name.startswith("gpt-image-")
    if provider == "google":
        return name.startswith("gemini-") and bool(re.search(r"-(image|nano-banana)(-|$)", name))
    return False


def listed_images(provider: str, models: Iterable[str]) -> tuple[str, ...]:
    """Validate cached provider IDs before showing them again in setup or the dock."""
    return tuple(dict.fromkeys(model for model in models if is_image_model(provider, model)))


def image_choices(provider: str, selected: str, available: Iterable[str]) -> tuple[str, ...]:
    """Keep a manually selected ID available even when the provider omits it."""
    choices = listed_images(provider, available) or image_models(provider)
    if selected and selected.lower() != "off" and selected not in choices:
        return (*choices, selected)
    return choices


def image_efforts(provider: str, model: str) -> tuple[str, ...]:
    """Image quality (OpenAI) or image thinking (Google), independent of chat effort."""
    name = model.lower().removeprefix("models/")
    if provider == "openai":
        if re.match(r"gpt-image-2\.[56]-(sunburst|flare)(-|$)", name):
            return (AUTO, "MAX", "XHIGH", "HIGH", "MEDIUM", "LOW")
        if re.match(r"gpt-image-2(-|$)", name):
            return (AUTO, "HIGH", "MEDIUM", "LOW")
    if provider == "google":
        if re.match(r"gemini-nano-banana-(3|2\.1)(-|$)", name):
            return (AUTO, "HIGH", "MEDIUM", "MINIMAL")
        if re.match(r"gemini-3\.1-flash(-lite)?-image(-|$)", name):
            return (AUTO, "HIGH", "MINIMAL")
    return (AUTO,)
