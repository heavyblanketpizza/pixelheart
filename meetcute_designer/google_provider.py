"""Google Gemini REST provider: Gemini 4 Neon with highest thinking (XHIGH) by default."""
from __future__ import annotations

from copy import deepcopy
import itertools
import json
import os
import re
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .image_models import image_efforts
from .image_requests import DECLINED, INVALID_IMAGE, decode_image, image_error, image_prompt, read_image_response
from .providers import (
    CHECK_TIMEOUT,
    STREAM_RESET,
    ProviderError,
    Reply,
    StreamCancelled,
    Text,
    ToolCall,
    ToolResult,
    ToolSpec,
    Turn,
    _AbortHandle,
    _ThinkStreamFilter,
    _open_abortable,
    _timeout_label,
    strip_think_tags,
    validate_api_key,
)
from .thinking import AUTO, level_label, model_label

API_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-4-neon"
DEFAULT_THINKING_LEVEL = "XHIGH"
THINKING_LEVELS = (AUTO, "XHIGH", "HIGH", "MEDIUM", "LOW", "MINIMAL")
ENV_KEYS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
REQUEST_TIMEOUT = 300.0
MAX_OUTPUT_TOKENS = 16384
SKIP_THOUGHT_SIGNATURE = "skip_thought_signature_validator"

AUTH_MESSAGE = "MEETC#TE couldn't sign in to Google Gemini. Check your API key in Set up AI designer."
MISSING_KEY_MESSAGE = "Add a Gemini API key or set GEMINI_API_KEY or GOOGLE_API_KEY."

_REFUSAL_REASONS = {
    "SAFETY": "Google Gemini declined to answer due to safety filters.",
    "RECITATION": "Google Gemini stopped because the reply matched restricted source text.",
    "BLOCKLIST": "Google Gemini declined to answer due to a content policy filter.",
    "PROHIBITED_CONTENT": "Google Gemini declined to answer due to prohibited content policy.",
    "SPII": "Google Gemini stopped because the reply contained sensitive personal information.",
    "IMAGE_SAFETY": "Google Gemini declined to answer due to safety filters.",
    "MALFORMED_FUNCTION_CALL": "Google Gemini couldn't format a tool call cleanly. Try asking again.",
    "UNEXPECTED_TOOL_CALL": "Google Gemini requested an unexpected tool. Try asking again.",
}


def normalize_thinking_level(level: str | None) -> str:
    cleaned = str(level or "").strip().upper()
    if cleaned in ("HIGHEST", "MAX", "EXTRA_HIGH", "EXTRA-HIGH"):
        return "XHIGH"
    if cleaned in THINKING_LEVELS:
        return cleaned
    return DEFAULT_THINKING_LEVEL


def detected_google_env_var() -> str:
    for name in ENV_KEYS:
        if os.environ.get(name, "").strip():
            return name
    return ""


def resolve_google_api_key(api_key: str = "") -> tuple[str, str]:
    """Return ``(key, source)`` from explicit setting, GEMINI_API_KEY, or GOOGLE_API_KEY."""
    cleaned = str(api_key or "").strip()
    if cleaned:
        return cleaned, "settings"
    for name in ENV_KEYS:
        value = os.environ.get(name, "").strip()
        if value:
            return value, name
    return "", ""


def _model_name(model: str) -> str:
    cleaned = str(model or "").strip() or DEFAULT_MODEL
    if cleaned.startswith("models/"):
        cleaned = cleaned[len("models/"):].strip() or DEFAULT_MODEL
    return cleaned


def _model_path(model: str) -> str:
    return "/models/" + quote(_model_name(model), safe=".-_")


def _model_turn_parts(turn: Turn) -> list[dict]:
    """Build Gemini ``model`` parts, echoing exact raw parts when Google produced this turn."""
    raw = turn.raw if isinstance(turn.raw, dict) else {}
    if raw.get("provider") == "google" and isinstance(raw.get("parts"), list) and raw["parts"]:
        return [deepcopy(part) for part in raw["parts"] if isinstance(part, dict)]
    parts: list[dict] = []
    tagged_first_call = False
    for block in turn.content:
        if isinstance(block, Text) and block.text:
            parts.append({"text": block.text})
        elif isinstance(block, ToolCall):
            part: dict = {
                "functionCall": {
                    "id": block.id,
                    "name": block.name,
                    "args": dict(block.input) if isinstance(block.input, dict) else {},
                }
            }
            if not tagged_first_call:
                part["thoughtSignature"] = SKIP_THOUGHT_SIGNATURE
                tagged_first_call = True
            parts.append(part)
    return parts


def _index_call_meta(turn: Turn, call_meta: dict[str, tuple[str, bool]]) -> None:
    raw = turn.raw if isinstance(turn.raw, dict) else {}
    native_ids = set(raw.get("native_call_ids") or ()) if raw.get("provider") == "google" else None
    for block in turn.content:
        if isinstance(block, ToolCall):
            has_native_id = (block.id in native_ids) if native_ids is not None else True
            call_meta[block.id] = (block.name, has_native_id)


def google_request_body(
    model: str,
    system: str,
    tools: list[ToolSpec],
    turns: list[Turn],
    *,
    thinking_level: str = DEFAULT_THINKING_LEVEL,
) -> dict:
    contents: list[dict] = []
    call_meta: dict[str, tuple[str, bool]] = {}

    def append_content(role: str, parts: list[dict]) -> None:
        if not parts:
            return
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": parts})

    for turn in turns:
        if turn.role == "assistant":
            _index_call_meta(turn, call_meta)
            append_content("model", _model_turn_parts(turn))
        else:
            parts: list[dict] = []
            for block in turn.content:
                if isinstance(block, ToolResult):
                    fallback_name = block.name or "tool"
                    name, has_native_id = call_meta.get(block.id, (fallback_name, False))
                    if not name:
                        name = fallback_name
                    response_obj = {"error": block.content} if block.is_error else {"output": block.content}
                    fn_response: dict = {"name": name, "response": response_obj}
                    if has_native_id and block.id:
                        fn_response["id"] = block.id
                    parts.append({"functionResponse": fn_response})
            for block in turn.content:
                if isinstance(block, Text) and block.text:
                    parts.append({"text": block.text})
            append_content("user", parts)

    body: dict = {
        "contents": contents,
        "generationConfig": {"maxOutputTokens": MAX_OUTPUT_TOKENS},
    }
    if thinking_level.upper() != AUTO:
        body["generationConfig"]["thinkingConfig"] = {
            "thinkingLevel": thinking_level.upper(),
            "includeThoughts": True,
        }
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if tools:
        body["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "parametersJsonSchema": tool.input_schema,
                    }
                    for tool in tools
                ]
            }
        ]
        body["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
    return body


def _usage_from_metadata(metadata) -> dict[str, int]:
    if not isinstance(metadata, dict):
        return {}
    mapping = (
        ("promptTokenCount", "input_tokens"),
        ("candidatesTokenCount", "output_tokens"),
        ("thoughtsTokenCount", "thought_tokens"),
        ("cachedContentTokenCount", "cached_tokens"),
        ("totalTokenCount", "total_tokens"),
    )
    usage: dict[str, int] = {}
    for src, dst in mapping:
        value = metadata.get(src)
        if isinstance(value, int):
            usage[dst] = value
    return usage


def _extract_error_payload(payload) -> tuple[int | None, str, str] | None:
    if isinstance(payload, list):
        payload = next((item for item in payload if isinstance(item, dict)), None)
    if not isinstance(payload, dict) or not payload.get("error"):
        return None
    err = payload["error"]
    if isinstance(err, dict):
        code = err.get("code")
        code_int = int(code) if isinstance(code, int) else None
        status = str(err.get("status") or "").strip()
        message = str(err.get("message") or "").strip()
        return code_int, status, message
    return None, "", str(err).strip()


def _raise_if_google_error(payload, model: str) -> None:
    found = _extract_error_payload(payload)
    if found is None:
        return
    code, status, detail = found
    raise _classify_google_http(code or 500, detail, status, model)


def _classify_google_http(code: int, detail: str, status: str, model: str) -> ProviderError:
    lower = f"{status} {detail}".lower()
    if code in (401, 403) or status in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
        if "billing" in lower or "paid" in lower:
            return ProviderError(
                "auth",
                f"{model} requires a Google AI project with billing enabled. Check your API key or billing settings.",
            )
        return ProviderError("auth", AUTH_MESSAGE)
    if code == 429 or status == "RESOURCE_EXHAUSTED" or "quota" in lower or "rate limit" in lower:
        return ProviderError("rate_limit", "Google Gemini asked us to slow down. Try again in a minute.")
    if code == 404 or status == "NOT_FOUND":
        return ProviderError("model", f"{model} isn't available on Google Gemini. Check the model name in Set up AI designer.")
    if code == 400 or status == "INVALID_ARGUMENT":
        if "api key" in lower or "api_key_invalid" in lower:
            return ProviderError("auth", AUTH_MESSAGE)
        if "thinking" in lower:
            return ProviderError(
                "model",
                f"{model} rejected the selected thinking level ({detail or 'invalid thinking config'}). "
                "Try another thinking level in Set up AI designer.",
            )
        if re.search(r"tool|function", lower):
            return ProviderError("no_tools", f"{model} couldn't use the designer tools: {detail or 'invalid tool request'}")
    return ProviderError("server", f"Google Gemini returned an error: {detail or status or f'HTTP {code}'}")


def _http_error_info(error: HTTPError) -> tuple[str, str]:
    try:
        body = json.loads(error.read().decode("utf-8", "replace"))
    except (ValueError, AttributeError, OSError):
        return "", ""
    found = _extract_error_payload(body)
    if found is None:
        return "", ""
    _, status, detail = found
    return detail, status


def google_error(exc: Exception, model: str, *, timeout: float | None = None) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, HTTPError):
        detail, status = _http_error_info(exc)
        return _classify_google_http(exc.code, detail, status, model)
    if isinstance(exc, TimeoutError) or (isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError)):
        return ProviderError("server", f"Google Gemini didn't answer within {_timeout_label(timeout)}.")
    if isinstance(exc, URLError):
        return ProviderError("offline", "Couldn't reach Google Gemini. Check your internet connection.")
    if isinstance(exc, (ValueError, UnicodeEncodeError)) and "header" in str(exc).lower():
        return ProviderError("auth", AUTH_MESSAGE)
    return ProviderError("server", f"Google Gemini returned an error: {exc}")


def _append_raw_part(raw_parts: list[dict], part: dict) -> None:
    """Fold a candidate part into ``raw_parts`` while keeping every ``thoughtSignature`` verbatim."""
    is_thought = bool(part.get("thought"))
    has_sig = "thoughtSignature" in part and bool(part.get("thoughtSignature"))
    if "functionCall" in part:
        raw_parts.append(deepcopy(part))
        return
    if is_thought:
        if has_sig:
            raw_parts.append(deepcopy(part))
        return
    if "text" in part or has_sig:
        text_val = part.get("text") if isinstance(part.get("text"), str) else ""
        if (
            raw_parts
            and not raw_parts[-1].get("thought")
            and "text" in raw_parts[-1]
            and "functionCall" not in raw_parts[-1]
            and not raw_parts[-1].get("thoughtSignature")
            and not has_sig
        ):
            raw_parts[-1]["text"] += text_val
        elif (
            raw_parts
            and not raw_parts[-1].get("thought")
            and "text" in raw_parts[-1]
            and "functionCall" not in raw_parts[-1]
            and not raw_parts[-1].get("thoughtSignature")
            and has_sig
            and not text_val
        ):
            raw_parts[-1]["thoughtSignature"] = part["thoughtSignature"]
        else:
            copied = deepcopy(part)
            if "text" not in copied and not has_sig:
                return
            raw_parts.append(copied)


def _join_google_stream(lines, on_text, on_thinking=None) -> dict:
    raw_parts: list[dict] = []
    finish_reason = None
    prompt_feedback = None
    usage_metadata = None
    saw_candidate = False
    think_filter = _ThinkStreamFilter()
    data_lines: list[str] = []

    def process_event(raw_json: str) -> dict | None:
        nonlocal finish_reason, prompt_feedback, usage_metadata, saw_candidate
        if not raw_json or raw_json == "[DONE]":
            return None
        try:
            event = json.loads(raw_json)
        except ValueError:
            return None
        if not isinstance(event, dict):
            return None
        if event.get("error") and not event.get("candidates"):
            return event
        if isinstance(event.get("usageMetadata"), dict):
            usage_metadata = event["usageMetadata"]
        if isinstance(event.get("promptFeedback"), dict):
            prompt_feedback = event["promptFeedback"]
        candidates = event.get("candidates")
        if isinstance(candidates, list) and candidates and isinstance(candidates[0], dict):
            saw_candidate = True
            candidate = candidates[0]
        else:
            candidate = {}
        content = candidate.get("content") if isinstance(candidate.get("content"), dict) else {}
        parts = content.get("parts") if isinstance(content.get("parts"), list) else []
        for part in parts:
            if not isinstance(part, dict):
                continue
            _append_raw_part(raw_parts, part)
            if part.get("thought"):
                thought_text = part.get("text") if isinstance(part.get("text"), str) else ""
                if on_thinking is not None:
                    on_thinking(thought_text)
                if on_text is not None:
                    on_text("")
                continue
            if "text" in part and isinstance(part["text"], str) and part["text"]:
                filtered = think_filter.feed(part["text"])
                if on_text is not None:
                    if think_filter.consume_reset():
                        on_text(STREAM_RESET)
                        if filtered:
                            on_text(filtered)
                    else:
                        on_text(filtered)
            elif on_text is not None:
                on_text("")
        if candidate.get("finishReason"):
            finish_reason = candidate["finishReason"]
        return None

    for raw in lines:
        line = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)).rstrip("\r\n")
        if not line:
            if data_lines:
                err_event = process_event("\n".join(data_lines))
                data_lines.clear()
                if err_event is not None:
                    return err_event
            elif on_text is not None:
                on_text("")
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
            candidate_json = "\n".join(data_lines)
            if candidate_json.strip() == "[DONE]":
                data_lines.clear()
                break
            try:
                json.loads(candidate_json)
            except ValueError:
                continue
            err_event = process_event(candidate_json)
            data_lines.clear()
            if err_event is not None:
                return err_event
        elif on_text is not None:
            on_text("")

    if data_lines:
        err_event = process_event("\n".join(data_lines))
        data_lines.clear()
        if err_event is not None:
            return err_event

    tail = think_filter.flush()
    if tail and on_text is not None:
        on_text(tail)

    payload: dict = {}
    if saw_candidate or raw_parts or finish_reason:
        payload["candidates"] = [
            {
                "finishReason": finish_reason,
                "content": {"role": "model", "parts": raw_parts},
            }
        ]
    if usage_metadata is not None:
        payload["usageMetadata"] = usage_metadata
    if prompt_feedback is not None:
        payload["promptFeedback"] = prompt_feedback
    return payload


def _read_google_payload(response, on_text, on_thinking=None, *, allow_stream: bool = True) -> dict:
    if not allow_stream:
        raw_bytes = response.read()
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ProviderError("server", "Google Gemini returned an unexpected non-JSON response.") from None
        if not isinstance(parsed, dict):
            raise ProviderError("server", "Google Gemini returned an unexpected response shape.")
        return parsed
    first = b""
    for raw in response:
        if raw.strip():
            first = raw
            break
    stripped = first.lstrip()
    if stripped.startswith((b"{", b"[")):
        parsed = json.loads((first + response.read()).decode("utf-8"))
        if isinstance(parsed, list):
            # Non-SSE array of chunks from streamGenerateContent without alt=sse
            sse_lines = [f"data: {json.dumps(item)}\n\n" for item in parsed if isinstance(item, dict)]
            return _join_google_stream(sse_lines, on_text, on_thinking)
        if not isinstance(parsed, dict):
            raise ProviderError("server", "Google Gemini returned an unexpected response shape.")
        return parsed
    return _join_google_stream(itertools.chain([first], response), on_text, on_thinking)


def google_reply(payload: dict, model: str) -> Reply:
    usage = _usage_from_metadata(payload.get("usageMetadata"))
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
        feedback = payload.get("promptFeedback") if isinstance(payload.get("promptFeedback"), dict) else {}
        block_reason = str(feedback.get("blockReason") or "").strip().upper()
        if block_reason:
            detail = _REFUSAL_REASONS.get(block_reason, f"Google Gemini declined to answer ({block_reason}).")
            return Reply([], "refusal", usage, detail)
        return Reply([], "done", usage)

    candidate = candidates[0]
    content_obj = candidate.get("content") if isinstance(candidate.get("content"), dict) else {}
    parts = content_obj.get("parts") if isinstance(content_obj.get("parts"), list) else []

    blocks: list = []
    raw_parts: list[dict] = []
    native_call_ids: list[str] = []
    text_chunks: list[str] = []
    call_index = 0

    def flush_text() -> None:
        if not text_chunks:
            return
        joined = strip_think_tags("".join(text_chunks))
        text_chunks.clear()
        if joined.strip():
            blocks.append(Text(joined))

    for part in parts:
        if not isinstance(part, dict):
            continue
        _append_raw_part(raw_parts, part)
        if part.get("thought"):
            continue
        if "text" in part and isinstance(part["text"], str):
            text_chunks.append(part["text"])
        elif "functionCall" in part and isinstance(part["functionCall"], dict):
            flush_text()
            fc = part["functionCall"]
            name = str(fc.get("name") or "")
            raw_id = fc.get("id")
            if isinstance(raw_id, str) and raw_id.strip():
                call_id = raw_id.strip()
                native_call_ids.append(call_id)
            else:
                call_id = f"call_{call_index}"
            call_index += 1
            args = fc.get("args")
            if isinstance(args, dict):
                parsed = args
            elif isinstance(args, str):
                try:
                    loaded = json.loads(args) if args.strip() else {}
                    parsed = loaded if isinstance(loaded, dict) else {"_invalid_json": args}
                except ValueError:
                    parsed = {"_invalid_json": args}
            elif args is None:
                parsed = {}
            else:
                parsed = {"_invalid_json": str(args)}
            blocks.append(ToolCall(call_id, name, parsed))

    flush_text()

    finish = str(candidate.get("finishReason") or "").strip().upper()
    detail = ""
    if any(isinstance(b, ToolCall) for b in blocks):
        stop = "tool_use"
    elif finish == "MAX_TOKENS":
        stop = "length"
    elif finish in _REFUSAL_REASONS:
        stop = "refusal"
        detail = _REFUSAL_REASONS[finish]
    else:
        feedback = payload.get("promptFeedback") if isinstance(payload.get("promptFeedback"), dict) else {}
        block_reason = str(feedback.get("blockReason") or "").strip().upper()
        if not blocks and not finish and block_reason:
            stop = "refusal"
            detail = _REFUSAL_REASONS.get(block_reason, f"Google Gemini declined to answer ({block_reason}).")
        else:
            stop = "done"

    raw = {
        "provider": "google",
        "parts": raw_parts,
        "native_call_ids": native_call_ids,
    }
    return Reply(blocks, stop, usage, detail, raw=raw)


class GoogleProvider:

    provider_id = "google"
    supports_thinking_events = True

    def __init__(
        self,
        *,
        model: str = DEFAULT_MODEL,
        api_key: str = "",
        thinking_level: str = DEFAULT_THINKING_LEVEL,
        image_model: str = "",
        image_effort: str = AUTO,
        base_url: str = API_BASE_URL,
        timeout: float = REQUEST_TIMEOUT,
    ):
        self.model = _model_name(model)
        self.api_key = str(api_key or "").strip()
        self.thinking_level = thinking_level.strip().upper()
        image_model = image_model.strip().removeprefix("models/").strip()
        self.image_model = "" if image_model.lower() == "off" else image_model
        self.image_effort = image_effort.strip().upper() or AUTO
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._handle_lock = threading.Lock()
        self._active_handle: _AbortHandle | None = None

    @property
    def label(self) -> str:
        return model_label(self.model, self.thinking_level)

    def abort(self) -> None:
        """Unblock any active HTTP request without blocking on BufferedReader."""
        with self._handle_lock:
            handle = self._active_handle
        if handle is not None:
            handle.abort()

    def _effective_key(self) -> str:
        key, _ = resolve_google_api_key(self.api_key)
        if not key:
            raise ProviderError("auth", MISSING_KEY_MESSAGE)
        return validate_api_key(key, AUTH_MESSAGE)

    def _request(
        self,
        path: str,
        body: dict | None = None,
        *,
        timeout: float | None = None,
        on_text=None,
        on_thinking=None,
        allow_stream: bool = True,
        image: bool = False,
    ) -> dict:
        key = self._effective_key()
        headers = {
            "Accept": "application/json, text/event-stream" if allow_stream else "application/json",
        }
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = Request(
            self.base_url + path,
            data=data,
            headers=headers,
            method="POST" if body is not None else "GET",
        )
        if image:
            request.add_unredirected_header("x-goog-api-key", key)
        else:
            request.add_header("x-goog-api-key", key)
        effective_timeout = self.timeout if timeout is None else timeout
        handle = _AbortHandle()
        with self._handle_lock:
            self._active_handle = handle
        try:
            with _open_abortable(request, timeout=effective_timeout, urlopen_fn=urlopen, handle=handle) as response:
                handle.attach_response(response)
                if image:
                    payload = read_image_response(response)
                else:
                    payload = _read_google_payload(response, on_text, on_thinking, allow_stream=allow_stream)
        except StreamCancelled:
            raise
        except Exception as exc:
            if handle.aborted:
                raise StreamCancelled() from None
            if image:
                raise image_error(exc) from None
            raise google_error(exc, self.model, timeout=effective_timeout) from None
        finally:
            with self._handle_lock:
                if self._active_handle is handle:
                    self._active_handle = None
        if handle.aborted:
            raise StreamCancelled()
        if not image:
            _raise_if_google_error(payload, self.model)
        return payload

    def generate_image(self, prompt: str, *, aspect_ratio: str, opaque: bool = False) -> bytes:
        """Use a separate non-streaming Gemini image request on the active key."""
        model = self.image_model
        transparent = not opaque and model.startswith("gemini-nano-banana-3")
        prompt = image_prompt(model, prompt, aspect_ratio, transparent=transparent, opaque=opaque)
        # Gemini's closest supported aspect ratio for a 1:2 walking sheet is 9:16.
        image_config = {"aspectRatio": "9:16" if aspect_ratio == "1:2" else aspect_ratio}
        if transparent:
            image_config["background"] = "TRANSPARENT"
        config = {"responseModalities": ["TEXT", "IMAGE"], "imageConfig": image_config}
        if self.image_effort != AUTO and self.image_effort in image_efforts(self.provider_id, model):
            config["thinkingConfig"] = {"thinkingLevel": self.image_effort}
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": config}
        payload = self._request(f"{_model_path(model)}:generateContent", body, allow_stream=False, image=True)
        feedback = payload.get("promptFeedback")
        if isinstance(feedback, dict) and feedback.get("blockReason"):
            raise ProviderError("server", DECLINED)
        candidates = payload.get("candidates")
        if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
            raise ProviderError("server", INVALID_IMAGE)
        candidate = candidates[0]
        finish = candidate.get("finishReason")
        if finish and finish != "STOP":
            raise ProviderError("server", INVALID_IMAGE if finish in ("MAX_TOKENS", "NO_IMAGE") else DECLINED)
        content = candidate.get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        if isinstance(parts, list):
            for part in parts:
                if not isinstance(part, dict) or part.get("thought"):
                    continue
                blob = part.get("inlineData")
                if isinstance(blob, dict) and blob.get("mimeType") in ("image/png", "image/jpeg", "image/webp"):
                    return decode_image(blob.get("data"))
        raise ProviderError("server", INVALID_IMAGE)

    def complete(
        self,
        *,
        system: str,
        tools: list[ToolSpec],
        turns: list[Turn],
        on_text=None,
        on_thinking=None,
    ) -> Reply:
        body = google_request_body(
            self.model,
            system,
            tools,
            turns,
            thinking_level=self.thinking_level,
        )
        path = f"{_model_path(self.model)}:streamGenerateContent?alt=sse"
        payload = self._request(path, body, on_text=on_text, on_thinking=on_thinking, allow_stream=True)
        try:
            return google_reply(payload, self.model)
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError("server", "Google Gemini returned an unexpected reply shape.") from None

    def check(self) -> str:
        payload = self._request(_model_path(self.model), timeout=CHECK_TIMEOUT, allow_stream=False)
        if not (payload.get("name") or payload.get("displayName")):
            raise ProviderError("server", "Google Gemini returned an unexpected model response.")
        display = str(payload.get("displayName") or self.model).strip()
        thinking_caption = "Highest (XHigh)" if self.thinking_level == "XHIGH" else level_label(self.thinking_level)
        return f"Connected to Google Gemini · {display} · {thinking_caption} thinking"
