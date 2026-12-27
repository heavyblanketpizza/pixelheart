"""Shared safeguards for the designer's single-image requests."""
from __future__ import annotations

import base64
from http.client import HTTPException
import json
from urllib.error import HTTPError, URLError

from .providers import ProviderError


# One ~1 MP image, including the base64 envelope and any model metadata.
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
DECLINED = "The image provider declined this request. Try a different description."
INVALID_IMAGE = "The provider didn't return a usable image. Try another description or image model."


def image_prompt(model: str, prompt: str, aspect_ratio: str, *, transparent: bool, opaque: bool = False) -> str:
    if not model or model.lower() == "off":
        raise ProviderError("not_configured", "Choose an image model in Set up AI designer.")
    if not prompt.strip() or aspect_ratio not in ("1:1", "1:2", "2:3"):
        raise ProviderError("model", "Choose a supported sheet format and describe the artwork.")
    if opaque:
        background = "Fill every pixel with the requested opaque wallpaper and flooring, edge to edge with no gutters."
    elif transparent:
        background = "Use a fully transparent background with real alpha, without a painted checkerboard."
    else:
        background = "Use a flat, solid magenta (#ff00ff) background. Never use this color on the subject."
    return f"{prompt.strip()}\n{background}"


def decode_image(encoded: str) -> bytes:
    if not isinstance(encoded, str) or not encoded:
        raise ProviderError("server", INVALID_IMAGE)
    try:
        return base64.b64decode(encoded, validate=True)
    except ValueError:
        raise ProviderError("server", INVALID_IMAGE) from None


def _api_error(error, status=0) -> ProviderError:
    """Classify errors without echoing a provider's prompt, credentials or response."""
    error = error if isinstance(error, dict) else {}
    code = error.get("code")
    if isinstance(code, int):
        status = status or code
    reason = error.get("status")
    if code in ("moderation_blocked", "content_policy_violation", "safety_violations"):
        return ProviderError("server", DECLINED)
    if (status in (401, 403) or code == "invalid_api_key" or reason in ("PERMISSION_DENIED", "UNAUTHENTICATED")
            or "api key" in str(error.get("message", "")).lower()):
        return ProviderError("auth", "Check your API key, image model access and billing for this provider.")
    if (status == 429 or code in ("rate_limit_exceeded", "insufficient_quota")
            or reason == "RESOURCE_EXHAUSTED"):
        return ProviderError("rate_limit", "Image generation reached a limit. Check your quota or try again later.")
    if (status in (400, 404) or code == "model_not_found" or reason in ("INVALID_ARGUMENT", "NOT_FOUND")):
        return ProviderError("model", "Image request rejected. Check the image model and settings in Set up AI designer.")
    return ProviderError("server", "The provider couldn't generate an image. Try again later.")


def read_image_response(response) -> dict:
    data = response.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise ProviderError("server", "The image response was too large. Try a different image model.")
    payload = json.loads(data)
    if not isinstance(payload, dict):
        raise ProviderError("server", INVALID_IMAGE)
    if payload.get("error"):
        raise _api_error(payload["error"])
    return payload


def image_error(exc: Exception) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, HTTPError):
        try:
            with exc:
                payload = json.loads(exc.read(64 * 1024))
        except (OSError, HTTPException, ValueError, RecursionError):
            payload = {}
        return _api_error(payload.get("error") if isinstance(payload, dict) else None, exc.code)
    if isinstance(exc, TimeoutError) or (isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError)):
        return ProviderError("server", "The image request timed out. The provider may still finish it.")
    if isinstance(exc, OSError):
        return ProviderError("offline", "Couldn't reach the image provider. Check your connection.")
    return ProviderError("server", INVALID_IMAGE)
