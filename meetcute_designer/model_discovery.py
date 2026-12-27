"""Fetch model IDs and advertised reasoning options without sending a chat request."""
from __future__ import annotations

import json
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .anthropic_provider import AnthropicProvider, anthropic_error
from .config import DesignerConfig, MISSING_KEYS, PROVIDERS, validate_base_url
from .google_provider import API_BASE_URL as GEMINI_URL, THINKING_LEVELS as GEMINI_LEVELS
from .image_models import is_image_model
from .openai_provider import API_BASE_URL as OPENAI_URL
from .providers import CHECK_TIMEOUT, OpenRouterProvider, ProviderError, validate_api_key
from .thinking import AUTO, EFFORT_ORDER, options


_ROUTER_TIMEOUT = 3.0


class Catalog(dict[str, tuple[str, ...] | None]):
    """Chat model efforts and a separate image list from the same paged request.

    None means no per-model metadata. (AUTO,) means no supported effort override.
    """

    def __init__(self):
        super().__init__()
        self.image_models: list[str] = []


def _effort_options(row: dict, provider: str) -> tuple[str, ...] | None:
    capabilities = row.get("capabilities")
    effort = capabilities.get("effort") if isinstance(capabilities, dict) else None
    if isinstance(effort, dict):
        if effort.get("supported") is False:
            return (AUTO,)
        supported = {name.upper() for name, spec in effort.items()
                     if isinstance(spec, dict) and spec.get("supported") is True}
        return options([key for key in EFFORT_ORDER if key in supported] + sorted(supported.difference(EFFORT_ORDER)))

    if row.get("thinking") is False or row.get("reasoning") is False:
        return (AUTO,)
    reasoning = row.get("reasoning")
    if isinstance(reasoning, dict) and reasoning.get("supported") is False:
        return (AUTO,)
    if isinstance(reasoning, dict) and "supported_efforts" in reasoning:
        levels = reasoning["supported_efforts"]
        if levels is None and provider == "openrouter":
            levels = EFFORT_ORDER
        if isinstance(levels, (list, tuple)):
            return options(value for value in levels
                           if not reasoning.get("mandatory") or str(value).lower() != "none")
    for field in ("supportedThinkingLevels", "supported_reasoning_efforts", "reasoning_efforts"):
        if isinstance(row.get(field), list):
            return options(row[field])
    return None


def _add_models(models: Catalog, rows: list, provider: str) -> None:
    for row in rows:
        if not isinstance(row, dict):
            continue
        model = row.get("name" if provider == "google" else "id")
        if not isinstance(model, str) or not model.strip():
            continue
        model = model.strip()
        if provider == "google":
            model = model.removeprefix("models/")
            methods = row.get("supportedGenerationMethods")
            if isinstance(methods, list) and "generateContent" not in methods:
                continue
        # Image models don't need to support function calls themselves.
        if is_image_model(provider, model):
            if model not in models.image_models:
                models.image_models.append(model)
            continue
        parameters = row.get("supported_parameters")
        if isinstance(parameters, list) and "tools" not in parameters:
            continue
        # OpenAI lists non-conversational endpoints alongside Responses models.
        # Exclude known incompatible types without requiring a known model prefix.
        if provider in ("openai", "google") and re.search(
            r"(^|[-/])(embedding|embeddings|tts|whisper|moderation|realtime|audio|transcribe|image|"
            r"dall-e|sora|imagen|veo|live|nano-banana)(-|$)", model.lower()
        ):
            continue
        if model and model not in models:
            models[model] = _effort_options(row, provider)


def _list_anthropic(config: DesignerConfig) -> Catalog:
    # Use the same SDK credential and endpoint resolution as Claude chat.
    provider = AnthropicProvider(model=config.model, api_key=config.anthropic_api_key)
    models = Catalog()
    try:
        client = provider.client.with_options(timeout=CHECK_TIMEOUT, max_retries=0)
        for model in client.models.list(limit=1000):  # SDK iterator follows after_id.
            _add_models(models, [model.model_dump(exclude_unset=True)], "anthropic")
    except Exception as exc:
        raise anthropic_error(exc, config.model) from None
    return models


def _fetch_page(url: str, key: str, provider: str, timeout: float) -> dict:
    request = Request(url, headers={"Accept": "application/json"})
    if key:
        key = validate_api_key(key, "Check the API key and try again.")
        if provider == "google":
            request.add_unredirected_header("x-goog-api-key", key)
        else:
            request.add_unredirected_header("Authorization", f"Bearer {key}")
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
    except HTTPError as exc:
        exc.close()
        if exc.code in (400, 401, 403):
            raise ProviderError("auth", "Couldn't load models. Check your API key and permissions.") from None
        if exc.code == 429:
            raise ProviderError("rate_limit", "Too many requests. Try refreshing in a minute.") from None
        raise ProviderError("server", f"Couldn't load models (HTTP {exc.code}). You can enter a model ID.") from None
    except (OSError, HTTPException):
        raise ProviderError("offline", "Couldn't reach the provider. You can still enter a model ID.") from None
    except ValueError:
        raise ProviderError("server", "The provider didn't return a model list.") from None
    if not isinstance(payload, dict):
        raise ProviderError("server", "The provider didn't return a model list.")
    return payload


def _native_efforts(provider: str, model: str, reasoning: dict) -> tuple[str, ...] | None:
    """OpenRouter can translate effort values that a direct endpoint would reject."""
    levels = reasoning.get("supported_efforts")
    if not isinstance(levels, list) or reasoning.get("supported") is False:
        # null means all gateway translations, not all native API values.
        return None
    if provider == "google":
        # Older generateContent models take a token budget instead of thinkingLevel.
        if not model.startswith("gemini-") or re.match(r"gemini-[12][.-]", model):
            return None
        allowed = set(GEMINI_LEVELS)
    else:
        allowed = set(EFFORT_ORDER)
        # The gateway can expose "none" even for reasoning-only Codex models.
        if reasoning.get("mandatory") or "-codex" in model:
            allowed.discard("NONE")
    filtered = options(level for level in levels if isinstance(level, str) and level.upper() in allowed)
    if levels and filtered == (AUTO,):
        return None
    return filtered


def _router_efforts(provider: str, rows: list) -> dict[str, tuple[str, ...]]:
    """Index plain provider IDs and exact checkpoints, never routing variants."""
    prefix = provider + "/"
    models = {}
    snapshots = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("reasoning"), dict):
            continue
        slug = row.get("id")
        if not isinstance(slug, str) or not slug.startswith(prefix) or ":" in slug:
            continue
        model = slug.removeprefix(prefix)
        levels = _native_efforts(provider, model, row["reasoning"])
        if levels is None:
            continue
        models[model] = levels
        # OpenRouter commonly uses YYYYMMDD where OpenAI uses YYYY-MM-DD.
        canonical = row.get("canonical_slug")
        if not isinstance(canonical, str) or not canonical.startswith(slug + "-"):
            continue
        date = canonical[len(slug) + 1:]
        if re.fullmatch(r"[0-9]{8}|[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
            compact = date.replace("-", "")
            snapshots[f"{model}-{compact}"] = levels
            snapshots[f"{model}-{compact[:4]}-{compact[4:6]}-{compact[6:]}"] = levels
    return snapshots | models


def _supplement_efforts(config: DesignerConfig, models: Catalog, deadline: float) -> None:
    """Fetch one public catalog for all gaps. Never send a key, model ID or chat."""
    missing = [model for model, levels in models.items() if levels is None]
    if not missing:
        return
    remaining = min(_ROUTER_TIMEOUT, deadline - time.monotonic())
    rows = None
    if remaining > 0:
        try:
            page = _fetch_page(OpenRouterProvider.API_BASE_URL + "/models", "", "openrouter", remaining)
            rows = page.get("data")
        except ProviderError:
            # A secondary lookup must never fail native discovery.
            pass
    hints = _router_efforts(config.provider, rows) if isinstance(rows, list) else {}
    if not hints:
        if config.model in missing and getattr(config, f"{config.provider}_thinking_options"):
            models[config.model] = config.thinking_options
        return
    for model in missing:
        if model in hints:
            models[model] = hints[model]


def discover_models(config: DesignerConfig) -> Catalog:
    """Only the direct provider determines which model IDs are available."""
    provider = config.provider
    if provider == "off" or provider not in PROVIDERS:
        return Catalog()
    if provider == "anthropic":
        return _list_anthropic(config)
    key = config.api_key
    if provider == "local":
        try:
            base_url = validate_base_url(config.local_base_url)
        except ValueError as exc:
            raise ProviderError("not_running", str(exc)) from None
    else:
        if not key:
            raise ProviderError("not_configured", MISSING_KEYS[provider])
        base_url = {"google": GEMINI_URL, "openai": OPENAI_URL, "openrouter": OpenRouterProvider.API_BASE_URL}[provider]
    url = base_url + "/models"
    models = Catalog()
    seen = set()
    params = {"pageSize": 1000} if provider == "google" else {}
    deadline = time.monotonic() + CHECK_TIMEOUT
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProviderError("offline", "Loading models timed out. Try refreshing.")
        page = _fetch_page(url + ("?" + urlencode(params) if params else ""), key, provider, remaining)
        rows = page.get("models" if provider == "google" else "data")
        if not isinstance(rows, list):
            raise ProviderError("server", "The provider didn't return a model list.")
        _add_models(models, rows, provider)
        if provider == "google":
            cursor = page.get("nextPageToken")
            if not cursor:
                break
            params["pageToken"] = cursor
        elif page.get("has_more"):
            cursor = page.get("last_id")
            params["after"] = cursor
        else:
            break
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise ProviderError("server", "The provider returned an incomplete model list. Try refreshing.")
        seen.add(cursor)
    if provider in ("google", "openai"):
        _supplement_efforts(config, models, deadline)
    return models
