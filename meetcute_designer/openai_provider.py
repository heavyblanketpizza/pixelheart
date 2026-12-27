"""OpenAI Responses for chat and the Images API for single-sheet previews."""
from __future__ import annotations

import json
import os
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .image_models import image_efforts
from .image_requests import INVALID_IMAGE, decode_image, image_error, image_prompt, read_image_response
from .providers import (
    CHECK_TIMEOUT, ProviderError, Reply, StreamCancelled, Text, ToolCall, ToolResult,
    ToolSpec, Turn, _AbortHandle, _open_abortable, _timeout_label, validate_api_key,
)
from .thinking import AUTO, model_label

API_BASE_URL = "https://api.openai.com/v1"
REQUEST_TIMEOUT = 300.0
MAX_OUTPUT_TOKENS = 16384
MISSING_KEY_MESSAGE = "Add an OpenAI API key or set OPENAI_API_KEY to use OpenAI."
AUTH_MESSAGE = "MEETC#TE couldn't sign in to OpenAI. Check the API key in Set up AI designer."
INVALID_REPLY = "OpenAI returned an unexpected response."


def resolve_openai_api_key(api_key: str = "") -> str:
    return (api_key or "").strip() or os.environ.get("OPENAI_API_KEY", "").strip()


def openai_request_body(model: str, system: str, tools: list[ToolSpec], turns: list[Turn],
                        *, thinking_level: str = AUTO) -> dict:
    items = []
    for turn in turns:
        raw = turn.raw or {}
        if turn.role == "assistant" and raw.get("provider") == "openai" and raw.get("output"):
            # Keep encrypted reasoning and assistant phase in their original positions.
            items.extend(raw["output"])
            continue
        for block in turn.content:
            if isinstance(block, Text):
                items.append({"role": turn.role, "content": block.text})
            elif isinstance(block, ToolCall):
                items.append({"type": "function_call", "call_id": block.id, "name": block.name,
                              "arguments": json.dumps(block.input, ensure_ascii=False)})
            elif isinstance(block, ToolResult):
                items.append({"type": "function_call_output", "call_id": block.id, "output": block.content})

    body = {
        "model": model, "instructions": system, "input": items,
        "stream": True, "store": False, "include": ["reasoning.encrypted_content"],
        "max_output_tokens": MAX_OUTPUT_TOKENS,
    }
    effort = thinking_level.strip().lower()
    if effort and effort != AUTO.lower():
        body["reasoning"] = {"effort": effort}
    if tools:
        body["tools"] = [{"type": "function", "name": tool.name, "description": tool.description,
                          "parameters": tool.input_schema, "strict": True} for tool in tools]
    return body


def _api_error(error, model: str, status: int = 0) -> ProviderError:
    """Classify errors without echoing provider messages, which may contain the key or prompt."""
    error = error if isinstance(error, dict) else {}
    code = error.get("code")
    param = str(error.get("param") or "")
    if status in (401, 403) or code == "invalid_api_key":
        return ProviderError("auth", AUTH_MESSAGE)
    if code == "insufficient_quota":
        return ProviderError("rate_limit", "Check your OpenAI API credits or spending limit.")
    if status == 429 or code == "rate_limit_exceeded":
        return ProviderError("rate_limit", "OpenAI asked us to slow down. Try again in a minute.")
    if status == 404 or code == "model_not_found" or param == "model":
        return ProviderError("model", f"{model} isn't available. Choose another model in Set up AI designer.")
    if param.startswith("reasoning"):
        return ProviderError("model", f"{model} rejected that reasoning effort. Try Auto.")
    if param in ("tools", "tool_choice"):
        return ProviderError("no_tools", f"{model} can't use these tools. Choose a model that supports tool calling.")
    if code == "context_length_exceeded":
        return ProviderError("server", "This chat is too long for the model. Start a new chat.")
    if status == 400:
        return ProviderError("model", "OpenAI rejected this request. Check that the model supports Responses and tools.")
    return ProviderError("server", "OpenAI couldn't complete this request. Try again later.")


def openai_error(exc: Exception, model: str, *, timeout: float = REQUEST_TIMEOUT) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, HTTPError):
        try:
            with exc:
                payload = json.load(exc)
        except (OSError, TypeError, ValueError, AttributeError):
            payload = {}
        return _api_error(payload.get("error") if isinstance(payload, dict) else None, model, exc.code)
    if isinstance(exc, TimeoutError) or (isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError)):
        return ProviderError("server", f"OpenAI didn't answer within {_timeout_label(timeout)}.")
    if isinstance(exc, OSError):
        return ProviderError("offline", "Couldn't reach OpenAI. Check your connection.")
    return ProviderError("server", INVALID_REPLY)


def _read_stream(response, model, on_text, on_thinking) -> dict:
    """Preview text deltas, but only use a terminal Response object for tool execution."""
    for raw in response:
        line = raw.strip()
        if not line.startswith(b"data:"):
            continue
        data = line[5:].lstrip()
        if data == b"[DONE]":
            break
        event = json.loads(data)
        kind = event.get("type")
        if kind == "error":
            raise _api_error(event.get("error", event), model)
        if kind in ("response.completed", "response.incomplete", "response.failed"):
            payload = event["response"]
            status = kind.removeprefix("response.")
            if payload.setdefault("status", status) != status:
                raise ProviderError("server", INVALID_REPLY)
            return payload
        if kind == "response.output_item.added" and event["item"].get("type") == "reasoning":
            if on_thinking is not None:
                on_thinking("")
        if on_text is not None:
            on_text(event["delta"] if kind == "response.output_text.delta" else "")
    raise ProviderError("server", "The OpenAI stream ended before the reply was complete. Try again.")


def openai_reply(payload: dict, model: str) -> Reply:
    if payload.get("error") or payload.get("status") == "failed":
        raise _api_error(payload.get("error"), model)
    output = payload.get("output")
    if not isinstance(output, list) or payload.get("status") not in ("completed", "incomplete"):
        raise ProviderError("server", INVALID_REPLY)
    blocks = []
    refusal = ""
    for item in output:
        if item["type"] == "message":
            for part in item["content"]:
                if part["type"] == "output_text" and part["text"].strip():
                    blocks.append(Text(part["text"]))
                elif part["type"] == "refusal":
                    refusal = part.get("refusal") or "OpenAI declined to answer."
        elif item["type"] == "function_call" and payload["status"] == "completed":
            if item.get("status", "completed") != "completed":
                raise ProviderError("server", INVALID_REPLY)
            arguments = item["arguments"]
            try:
                parsed = json.loads(arguments)
            except (ValueError, TypeError):
                parsed = None
            if not isinstance(parsed, dict):
                parsed = {"_invalid_json": arguments}
            blocks.append(ToolCall(item["call_id"], item["name"], parsed))

    stop = "tool_use" if any(isinstance(block, ToolCall) for block in blocks) else "done"
    if payload["status"] == "incomplete":
        stop = "length"
        if (payload.get("incomplete_details") or {}).get("reason") == "content_filter":
            refusal = "OpenAI declined to answer."
    if refusal:
        stop = "refusal"
    return Reply(blocks, stop, payload.get("usage") or {}, refusal, raw={"provider": "openai", "output": output})


class OpenAIProvider:
    provider_id = "openai"
    supports_thinking_events = True

    def __init__(self, *, model: str, api_key: str = "", thinking_level: str = AUTO,
                 image_model: str = "", image_effort: str = AUTO,
                 timeout: float = REQUEST_TIMEOUT):
        self.model = model.strip()
        self.api_key = resolve_openai_api_key(api_key)
        self.thinking_level = thinking_level.strip().upper() or AUTO
        self.image_model = "" if image_model.strip().lower() == "off" else image_model.strip()
        self.image_effort = image_effort.strip().upper() or AUTO
        self.timeout = timeout
        self._handle_lock = threading.Lock()
        self._active_handle: _AbortHandle | None = None

    @property
    def label(self) -> str:
        return model_label(self.model, self.thinking_level)

    def abort(self) -> None:
        with self._handle_lock:
            handle = self._active_handle
        if handle is not None:
            handle.abort()

    def _request(self, path, *, body=None, on_text=None, on_thinking=None, image=False) -> dict:
        if not self.api_key:
            raise ProviderError("auth", MISSING_KEY_MESSAGE)
        if not self.model:
            raise ProviderError("model", "Choose an OpenAI model in Set up AI designer.")
        key = validate_api_key(self.api_key, AUTH_MESSAGE)
        data = json.dumps(body).encode() if body is not None else None
        timeout = self.timeout if body is not None else CHECK_TIMEOUT
        request = Request(API_BASE_URL + path, data=data, headers={
            "Content-Type": "application/json", "Accept": "text/event-stream" if body and not image else "application/json",
        })
        request.add_unredirected_header("Authorization", f"Bearer {key}")
        handle = _AbortHandle()
        with self._handle_lock:
            self._active_handle = handle
        try:
            with _open_abortable(request, timeout=timeout, urlopen_fn=urlopen, handle=handle) as response:
                handle.attach_response(response)
                if image:
                    payload = read_image_response(response)
                elif body is None or "application/json" in response.headers.get("Content-Type", ""):
                    payload = json.load(response)
                else:
                    payload = _read_stream(response, self.model, on_text, on_thinking)
        except StreamCancelled:
            raise
        except Exception as exc:
            if handle.aborted:
                raise StreamCancelled() from None
            if image:
                raise image_error(exc) from None
            raise openai_error(exc, self.model, timeout=timeout) from None
        finally:
            with self._handle_lock:
                if self._active_handle is handle:
                    self._active_handle = None
        if handle.aborted:
            raise StreamCancelled()
        if not isinstance(payload, dict):
            raise ProviderError("server", INVALID_REPLY)
        return payload

    def generate_image(self, prompt: str, *, aspect_ratio: str, opaque: bool = False) -> bytes:
        """Request one image directly, without attaching chat history or reasoning."""
        model = self.image_model
        transparent = not opaque and model.startswith(("gpt-image-2.5-", "gpt-image-2.6-"))
        prompt = image_prompt(model, prompt, aspect_ratio, transparent=transparent, opaque=opaque)
        sizes = {"1:1": "1024x1024", "2:3": "1024x1536", "1:2": "768x1536"}
        body = {"model": model, "prompt": prompt, "size": sizes[aspect_ratio], "n": 1, "output_format": "png"}
        if transparent:
            body["background"] = "transparent"
        if self.image_effort != AUTO and self.image_effort in image_efforts(self.provider_id, model):
            body["quality"] = self.image_effort.lower()
        payload = self._request("/images/generations", body=body, image=True)
        data = payload.get("data")
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            raise ProviderError("server", INVALID_IMAGE)
        return decode_image(data[0].get("b64_json"))

    def complete(self, *, system: str, tools: list[ToolSpec], turns: list[Turn],
                 on_text=None, on_thinking=None) -> Reply:
        body = openai_request_body(self.model, system, tools, turns, thinking_level=self.thinking_level)
        payload = self._request("/responses", body=body, on_text=on_text, on_thinking=on_thinking)
        try:
            return openai_reply(payload, self.model)
        except (KeyError, TypeError, AttributeError):
            raise ProviderError("server", INVALID_REPLY) from None

    def check(self) -> str:
        payload = self._request("/models/" + quote(self.model, safe=""))
        if not payload.get("id"):
            raise ProviderError("server", INVALID_REPLY)
        return f"Connected to OpenAI · {payload['id']}"
