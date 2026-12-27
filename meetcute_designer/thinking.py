"""Reasoning controls shared by model discovery, setup and the active chat."""
from __future__ import annotations

import re


AUTO = "AUTO"  # Omit the option entirely, letting the model choose.
EFFORT_ORDER = ("MAX", "XHIGH", "HIGH", "MEDIUM", "LOW", "MINIMAL", "NONE")


def level_label(level: str) -> str:
    return "XHigh" if level == "XHIGH" else level.replace("_", " ").title()


def model_label(model: str, level: str) -> str:
    return model if level == AUTO else f"{model} ({level_label(level)})"


def options(levels) -> tuple[str, ...]:
    """Accept new provider enum values without treating arbitrary metadata as UI text."""
    valid = dict.fromkeys(item.upper() for item in levels
                          if isinstance(item, str) and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,31}", item))
    valid.pop(AUTO, None)
    return (AUTO, *valid)


def fallback_options(provider: str, model: str) -> tuple[str, ...]:
    """Conservative choices for catalogs that omit per-model effort metadata.

    These are optional overrides. New or unrecognized models work with Auto
    even if the provider does not accept a reasoning parameter at all.
    """
    name = model.lower().removeprefix("models/")
    standard = ("HIGH", "MEDIUM", "LOW")
    if provider == "anthropic" and name == "claude-opus-5-5":
        # Preserve the original preset for offline users until Claude sends its capabilities.
        return (AUTO, "MAX", "XHIGH", *standard)
    if provider == "google":
        if name.startswith(("gemini-4-neon", "gemini-4-hydrogen")):
            return (AUTO, "XHIGH", *standard)
        if name.startswith("gemini-helium"):
            return (AUTO, "XHIGH", *standard, "MINIMAL")
        if name.startswith("gemini-3-pro"):
            return (AUTO, "HIGH", "LOW")
        if re.match(r"gemini-3(?:\.[156])?-flash", name):
            return (AUTO, *standard, "MINIMAL")
        if re.match(r"gemini-([3-9]|[1-9]\d+)[.-]", name):
            return (AUTO, *standard)
    if provider == "openai":
        if "-pro" in name or "-chat" in name:
            return (AUTO,)
        if name.startswith("gpt-6"):
            optional = ("NONE",) if "-terra" in name or "-luna" in name else ()
            return (AUTO, "MAX", "XHIGH", *standard, *optional)
        if name.startswith("gpt-5."):
            extra = () if name.startswith("gpt-5.1-") or name == "gpt-5.1" else ("XHIGH",)
            optional = () if "-codex" in name else ("NONE",)
            return (AUTO, *extra, *standard, *optional)
        if re.match(r"(gpt-([5-9]|[1-9]\d+)|o\d+)(-|$|\.)", name):
            return (AUTO, *standard)
    return (AUTO,)
