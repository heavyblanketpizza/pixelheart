"""Provider-neutral message model and the contract every model provider meets."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from .thinking import AUTO, model_label


STOPS = ("done", "tool_use", "length", "refusal")
KINDS = ("not_configured", "auth", "rate_limit", "offline", "not_running", "no_tools", "model", "server")


@dataclass(frozen=True)
class Text:
    text: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass(frozen=True)
class ToolResult:
    id: str
    content: str
    is_error: bool = False
    name: str = ""


@dataclass
class Turn:
    """One side of the conversation. ``raw`` holds the producing provider's own blocks."""

    role: str
    content: list
    raw: dict | None = None


@dataclass(frozen=True)
class Reply:
    content: list
    stop: str
    usage: dict = field(default_factory=dict)
    detail: str = ""
    raw: dict | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict
    read_only: bool = False


class ProviderError(Exception):
    """A provider could not answer; ``message`` is already worded for the user."""

    def __init__(self, kind, message):
        if kind not in KINDS:
            raise ValueError(f"Unknown provider error kind: {kind!r}")
        super().__init__(message)
        self.kind = kind
        self.message = message


class StreamCancelled(Exception):
    """Raised inside ``on_text`` to abandon a reply midway; providers let it through and close the connection."""


class Provider(Protocol):
    label: str

    def complete(self, *, system: str, tools: list[ToolSpec], turns: list[Turn],
                 on_text: Callable[[str], None] | None = None) -> Reply:
        """Answer the conversation; ``on_text`` hears the assistant's words as they arrive.

        A provider calls ``on_text`` with each fragment of text, and may call it with
        an empty string between other events, so the caller can raise
        ``StreamCancelled`` to stop early. The whole ``Reply`` still comes back at the end.
        """

    def check(self) -> str: ...




import http.client  # noqa: E402
import itertools  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import urllib.request as _urllib_request  # noqa: E402
from urllib.error import HTTPError, URLError  # noqa: E402
from urllib.request import Request, urlopen  # noqa: E402

_STDLIB_URLOPEN = _urllib_request.urlopen


def _close_socket_now(sock) -> None:
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


class _AbortHandle:
    """Cancels an in-flight HTTP request via raw socket shutdown without blocking on BufferedReader."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.aborted = False
        self._sock = None
        self._fallback_response = None

    def attach_socket(self, sock) -> None:
        with self._lock:
            if self.aborted:
                self._sock = None
            else:
                self._sock = sock
                return
        _close_socket_now(sock)
        raise StreamCancelled()

    def attach_response(self, response) -> None:
        sock = None
        fallback = None
        with self._lock:
            if self._sock is None:
                fp = getattr(response, "fp", None)
                raw = getattr(fp, "raw", None)
                found = getattr(raw, "_sock", None)
                if found is not None:
                    self._sock = found
                else:
                    self._fallback_response = response
            if not self.aborted:
                return
            sock, fallback = self._sock, self._fallback_response
            self._sock = None
            self._fallback_response = None
        if sock is not None:
            _close_socket_now(sock)
        elif fallback is not None:
            try:
                fallback.close()
            except Exception:
                pass
        raise StreamCancelled()

    def abort(self) -> None:
        with self._lock:
            self.aborted = True
            sock, fallback = self._sock, self._fallback_response
            self._sock = None
            self._fallback_response = None
        if sock is not None:
            _close_socket_now(sock)
        elif fallback is not None:
            try:
                fallback.close()
            except Exception:
                pass


def _open_abortable(request: Request, *, timeout: float, urlopen_fn, handle: _AbortHandle):
    """Open ``request`` while tracking the TCP/TLS socket so ``abort()`` unblocks pre-header and mid-stream."""
    if handle.aborted:
        raise StreamCancelled()
    if urlopen_fn is not _STDLIB_URLOPEN or _urllib_request.urlopen is not _STDLIB_URLOPEN:
        return urlopen_fn(request, timeout=timeout)

    class _TrackingHTTPConnection(http.client.HTTPConnection):
        def connect(self):
            if handle.aborted:
                raise StreamCancelled()
            super().connect()
            handle.attach_socket(self.sock)

    class _TrackingHTTPSConnection(http.client.HTTPSConnection):
        def connect(self):
            if handle.aborted:
                raise StreamCancelled()
            super().connect()
            handle.attach_socket(self.sock)

    class _TrackingHTTPHandler(_urllib_request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(_TrackingHTTPConnection, req)

    class _TrackingHTTPSHandler(_urllib_request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(_TrackingHTTPSConnection, req, context=self._context)

    opener = _urllib_request.build_opener(_TrackingHTTPHandler(), _TrackingHTTPSHandler())
    return opener.open(request, timeout=timeout)


def validate_api_key(key: str, auth_message: str) -> str:
    """Reject control characters or non-latin-1 bytes before constructing HTTP auth headers."""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in key):
        raise ProviderError("auth", auth_message)
    try:
        key.encode("latin-1")
    except UnicodeEncodeError:
        raise ProviderError("auth", auth_message) from None
    return key


class _StreamReset(str):
    """Empty string marker signaling that prior streamed text was reasoning before a bare </think>."""


STREAM_RESET = _StreamReset("")


LOCAL_TIMEOUT = 300.0
CHECK_TIMEOUT = 10.0


class StreamRefused(ProviderError):
    """The server answered 400 to a streaming request; the caller may ask again without it."""


def _join_text(blocks):
    return "\n\n".join(block.text for block in blocks if isinstance(block, Text))


_THINK_PAIR = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_CLOSE = re.compile(r"</think>", re.IGNORECASE)
_THINK_UNCLOSED = re.compile(r"<think>.*\Z", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_TAG = "<think>"
_THINK_CLOSE_TAG = "</think>"


def strip_think_tags(text: str) -> str:
    """Keep only the answer after reasoning a model emitted as plain content.

    A ``<think>…</think>`` pair goes with its contents. An unclosed ``<think>…``
    (for instance when a reply is cut short by max_tokens) is dropped too. A bare
    ``</think>`` ends everything before it: mlx_lm.server's reasoning parser misses
    the block when the model skips the opening tag, so the thinking arrives as
    ordinary words.
    """
    cleaned = _THINK_PAIR.sub("", text)
    if _THINK_CLOSE.search(cleaned):
        cleaned = _THINK_CLOSE.split(cleaned)[-1]
    cleaned = _THINK_UNCLOSED.sub("", cleaned)
    if cleaned != text:
        return cleaned.lstrip()
    return text


_drop_leaked_reasoning = strip_think_tags


def _tag_prefix_len(text: str, tags: tuple[str, ...]) -> int:
    lower = text.lower()
    best = 0
    for tag in tags:
        limit = min(len(lower), len(tag) - 1)
        for length in range(limit, best, -1):
            if lower.endswith(tag[:length]):
                best = length
                break
    return best


class _ThinkStreamFilter:
    """Incrementally hides ``<think>…</think>`` reasoning while streaming plain content."""

    def __init__(self):
        self.inside_think = False
        self.pending = ""
        self.trim_leading_ws = False
        self.emitted_any = False
        self.reset_pending = False

    def consume_reset(self) -> bool:
        had_reset = self.reset_pending
        self.reset_pending = False
        return had_reset

    def feed(self, piece: str) -> str:
        if not piece:
            return ""
        buf = self.pending + piece
        self.pending = ""
        out = []
        while buf:
            if self.inside_think:
                match = _THINK_CLOSE.search(buf)
                if match is not None:
                    buf = buf[match.end():]
                    self.inside_think = False
                    self.trim_leading_ws = not self.emitted_any
                else:
                    keep = _tag_prefix_len(buf, (_THINK_CLOSE_TAG,))
                    self.pending = buf[-keep:] if keep else ""
                    break
            else:
                if self.trim_leading_ws:
                    buf = buf.lstrip()
                    if not buf:
                        break
                lower = buf.lower()
                open_idx = lower.find(_THINK_OPEN_TAG)
                close_idx = lower.find(_THINK_CLOSE_TAG)
                if open_idx != -1 and (close_idx == -1 or open_idx < close_idx):
                    if open_idx > 0:
                        out.append(buf[:open_idx])
                        self.emitted_any = True
                        self.trim_leading_ws = False
                    buf = buf[open_idx + len(_THINK_OPEN_TAG):]
                    self.inside_think = True
                elif close_idx != -1:
                    out.clear()
                    buf = buf[close_idx + len(_THINK_CLOSE_TAG):]
                    self.emitted_any = False
                    self.trim_leading_ws = True
                    self.reset_pending = True
                else:
                    keep = _tag_prefix_len(buf, (_THINK_OPEN_TAG, _THINK_CLOSE_TAG))
                    if keep:
                        safe = buf[:-keep]
                        self.pending = buf[-keep:]
                    else:
                        safe = buf
                    if safe:
                        out.append(safe)
                        self.emitted_any = True
                        self.trim_leading_ws = False
                    break
        return "".join(out)

    def flush(self) -> str:
        if self.inside_think or not self.pending:
            self.pending = ""
            return ""
        tail = self.pending.lstrip() if self.trim_leading_ws else self.pending
        self.pending = ""
        if tail:
            self.emitted_any = True
            self.trim_leading_ws = False
        return tail


def local_request_body(model: str, system: str, tools: list[ToolSpec], turns: list[Turn], *,
                       stream: bool = False, provider_id: str = "local") -> dict:
    messages = [{"role": "system", "content": system}]
    for turn in turns:
        if turn.role == "assistant":
            raw = turn.raw if isinstance(turn.raw, dict) else {}
            if raw.get("provider") == provider_id and isinstance(raw.get("message"), dict):
                messages.append(dict(raw["message"]))
                continue
            message = {"role": "assistant", "content": _join_text(turn.content)}
            calls = [block for block in turn.content if isinstance(block, ToolCall)]
            if calls:
                message["tool_calls"] = [{"id": call.id, "type": "function",
                                          "function": {"name": call.name, "arguments": json.dumps(call.input, ensure_ascii=False)}}
                                         for call in calls]
            messages.append(message)
        else:
            for block in turn.content:
                if isinstance(block, ToolResult):
                    messages.append({"role": "tool", "tool_call_id": block.id, "content": block.content})
            text = _join_text(turn.content)
            if text:
                messages.append({"role": "user", "content": text})
    body = {"model": model, "messages": messages, "stream": stream}
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": tool.name, "description": tool.description,
                                                           "parameters": tool.input_schema}} for tool in tools]
        body["tool_choice"] = "auto"
    return body


def local_reply(payload: dict, model: str, *, provider_id: str = "local") -> Reply:
    choice = payload["choices"][0]
    message = choice.get("message") or {}
    content = []
    text = message.get("content")
    if isinstance(text, list):
        text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
    if isinstance(text, str):
        cleaned = strip_think_tags(text)
        if cleaned != text:
            text = cleaned
            message = {**message, "content": text}
    if isinstance(text, str) and text.strip():
        content.append(Text(text))
    raw_calls = []
    for index, call in enumerate(message.get("tool_calls") or []):
        if not isinstance(call, dict):
            continue
        function = call.get("function") if isinstance(call.get("function"), dict) else {}
        call_id = str(call.get("id") or f"call_{index}")
        name = str(function.get("name", ""))
        arguments = function.get("arguments", "")
        if isinstance(arguments, dict):
            parsed = arguments
            raw_arguments = json.dumps(arguments, ensure_ascii=False)
        else:
            raw_arguments = str(arguments) if arguments is not None else ""
            try:
                parsed = json.loads(raw_arguments) if raw_arguments.strip() else {}
            except (TypeError, ValueError):
                parsed = {"_invalid_json": raw_arguments}
            if not isinstance(parsed, dict):
                parsed = {"_invalid_json": raw_arguments}
        content.append(ToolCall(call_id, name, parsed))
        raw_calls.append({
            **call,
            "id": call_id,
            "type": call.get("type") or "function",
            "function": {**function, "name": name, "arguments": raw_arguments},
        })
    if raw_calls:
        message = {**message, "tool_calls": raw_calls}
    if any(isinstance(block, ToolCall) for block in content):
        stop = "tool_use"
    elif choice.get("finish_reason") == "length":
        stop = "length"
    else:
        stop = "done"
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    return Reply(content, stop, usage, raw={"provider": provider_id, "message": {"role": "assistant", **message}})


def _merge_call(calls: dict, call: dict) -> None:
    """Fold one streamed tool-call fragment into its slot; whole calls and pieces both arrive this way."""
    index = call.get("index")
    if not isinstance(index, int):
        index = max(calls, default=-1) + 1
    slot = calls.setdefault(index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
    if call.get("id"):
        slot["id"] = str(call["id"])
    function = call.get("function") if isinstance(call.get("function"), dict) else {}
    if function.get("name"):
        slot["function"]["name"] = str(function["name"])
    arguments = function.get("arguments")
    if isinstance(arguments, dict):
        slot["function"]["arguments"] = json.dumps(arguments, ensure_ascii=False)
    elif isinstance(arguments, str) and arguments:
        slot["function"]["arguments"] += arguments


def _raise_if_error_payload(payload, base_url: str, model: str) -> None:
    if not isinstance(payload, dict) or not payload.get("error"):
        return
    error = payload["error"]
    detail = error.get("message", "") if isinstance(error, dict) else str(error)
    code = error.get("code") if isinstance(error, dict) else None
    err_type = str(error.get("type", "")) if isinstance(error, dict) else ""
    detail = str(detail or "").strip()
    if code == 429 or "rate" in err_type.lower() or "rate limit" in detail.lower():
        raise ProviderError("rate_limit", detail or "The model server asked us to slow down. Try again in a minute.")
    if code in (401, 403) or "auth" in err_type.lower():
        raise ProviderError("auth", "MEETC#TE couldn't sign in to the model server. Check the key in Set up AI designer.")
    if (code == 404 or "model_not_found" in err_type.lower()) and ("model" in detail.lower() or "model" in err_type.lower()):
        raise ProviderError("model", f"{model} isn't available. Check the model name in Set up AI designer.")
    raise ProviderError("server", f"The provider returned an error: {detail or 'unknown error'}")


def _join_stream(lines, on_text) -> dict:
    """Fold a server-sent event stream back into the one-message payload ``local_reply`` reads."""
    text = []
    reasoning_details = []
    calls: dict[int, dict] = {}
    finish_reason = None
    usage = None
    think_filter = _ThinkStreamFilter()
    for raw in lines:
        line = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)).strip()
        if not line.startswith("data:"):

            if on_text is not None:
                on_text("")
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            event = json.loads(data)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("error") and not event.get("choices"):
            return event
        if isinstance(event.get("usage"), dict):
            usage = event["usage"]
        choices = event.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else choice.get("message")
        delta = delta if isinstance(delta, dict) else {}
        if isinstance(delta.get("reasoning_details"), list):
            # OpenRouter requires opaque reasoning blocks alongside tool calls on replay.
            reasoning_details.extend(delta["reasoning_details"])
        piece = delta.get("content")
        if isinstance(piece, list):
            piece = "".join(part.get("text", "") for part in piece if isinstance(part, dict))
        if not isinstance(piece, str):
            piece = ""
        if piece:
            text.append(piece)
        for call in delta.get("tool_calls") or []:
            if isinstance(call, dict):
                _merge_call(calls, call)
        if choice.get("finish_reason"):
            finish_reason = choice["finish_reason"]
        if on_text is not None:
            filtered = think_filter.feed(piece)
            if think_filter.consume_reset():
                on_text(STREAM_RESET)
                if filtered:
                    on_text(filtered)
            else:
                on_text(filtered)
    tail = think_filter.flush()
    if tail and on_text is not None:
        on_text(tail)
    message = {"role": "assistant", "content": "".join(text) or None}
    if calls:
        message["tool_calls"] = [calls[index] for index in sorted(calls)]
        if reasoning_details:
            message["reasoning_details"] = reasoning_details
    payload = {"choices": [{"finish_reason": finish_reason, "message": message}]}
    if usage is not None:
        payload["usage"] = usage
    return payload


def _read_payload(response, on_text) -> dict:
    """A whole JSON answer, or an event stream folded into one."""
    first = b""
    for raw in response:
        if raw.strip():
            first = raw
            break
    if first.lstrip().startswith((b"{", b"[")):
        return json.loads((first + response.read()).decode("utf-8"))
    return _join_stream(itertools.chain([first], response), on_text)


def _http_error_message(error):
    try:
        with error:
            body = json.loads(error.read().decode("utf-8", "replace"))
    except (ValueError, AttributeError, OSError):
        return ""
    detail = body.get("error", body.get("message", "")) if isinstance(body, dict) else ""
    if isinstance(detail, dict):
        detail = detail.get("message", "")
    return str(detail or "")


def _timeout_label(timeout: float | None) -> str:
    seconds = LOCAL_TIMEOUT if timeout is None else float(timeout)
    if seconds >= 60 and seconds % 60 == 0:
        minutes = int(seconds // 60)
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    whole = max(1, int(round(seconds)))
    return f"{whole} second{'' if whole == 1 else 's'}"


def local_error(exc: Exception, base_url: str, model: str, *, timeout: float | None = None) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, HTTPError):
        detail = _http_error_message(exc)
        if exc.code in (401, 403):
            return ProviderError("auth", "MEETC#TE couldn't sign in to the model server. Check the key in Set up AI designer.")
        if exc.code == 429:
            return ProviderError("rate_limit", detail or "The model server asked us to slow down. Try again in a minute.")
        if exc.code == 404:
            if "model" in detail.lower():
                return ProviderError("model", f"{model} isn't available. Check the model name in Set up AI designer.")
            return ProviderError("not_running", f"Nothing answered at {base_url} for that request. "
                                                "Check the address; it usually ends in /v1.")
        if exc.code == 400 and re.search(r"\bstream\w*\b", detail, re.IGNORECASE):

            return StreamRefused("server", f"The provider returned an error: {detail}")
        if exc.code == 400 and re.search(r"tool|function", detail, re.IGNORECASE):
            return ProviderError("no_tools", f"{model} can't use tools. Choose a model that supports tool calling.")
        return ProviderError("server", f"The provider returned an error: {detail or f'HTTP {exc.code}'}")
    if isinstance(exc, TimeoutError) or (isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError)):
        return ProviderError("server", f"The model server didn't answer within {_timeout_label(timeout)}.")
    if isinstance(exc, URLError):
        return ProviderError("not_running", f"Nothing is answering at {base_url}. Start your model server, then try again.")
    if isinstance(exc, (ValueError, UnicodeEncodeError)) and "header" in str(exc).lower():
        return ProviderError("auth", "MEETC#TE couldn't sign in to the model server. Check the key in Set up AI designer.")
    return ProviderError("server", f"The provider returned an error: {exc}")


class LocalServerProvider:
    """Talks to an OpenAI-compatible server over urllib; tool calls arrive as function calls.

    Replies are streamed so the words can be shown as they arrive. A server that
    refuses a streaming request is asked plainly from then on.
    """

    provider_id = "local"

    def __init__(self, *, base_url: str, model: str, api_key: str = "", timeout: float = LOCAL_TIMEOUT,
                 thinking_level: str = AUTO):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.thinking_level = thinking_level
        self.timeout = timeout
        self.streaming = True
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

    def _request(self, path, body=None, *, timeout=None, on_text=None):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = Request(self.base_url + path, data=data, headers=headers, method="POST" if body is not None else "GET")
        if self.api_key:
            key = validate_api_key(
                self.api_key,
                "MEETC#TE couldn't sign in to the model server. Check the key in Set up AI designer.",
            )
            request.add_unredirected_header("Authorization", f"Bearer {key}")
        effective_timeout = self.timeout if timeout is None else timeout
        handle = _AbortHandle()
        with self._handle_lock:
            self._active_handle = handle
        try:
            with _open_abortable(request, timeout=effective_timeout, urlopen_fn=urlopen, handle=handle) as response:
                handle.attach_response(response)
                payload = _read_payload(response, on_text)
        except StreamCancelled:
            raise
        except Exception as exc:
            if handle.aborted:
                raise StreamCancelled() from None
            raise local_error(exc, self.base_url, self.model, timeout=effective_timeout) from None
        finally:
            with self._handle_lock:
                if self._active_handle is handle:
                    self._active_handle = None
        if handle.aborted:
            raise StreamCancelled()
        _raise_if_error_payload(payload, self.base_url, self.model)
        return payload

    def _set_effort(self, body: dict) -> None:
        body["reasoning_effort"] = self.thinking_level.lower()

    def complete(self, *, system: str, tools: list[ToolSpec], turns: list[Turn], on_text=None) -> Reply:
        body = local_request_body(self.model, system, tools, turns, stream=self.streaming, provider_id=self.provider_id)
        if self.thinking_level != AUTO:
            self._set_effort(body)
        try:
            payload = self._request("/chat/completions", body, on_text=on_text)
        except StreamRefused:
            if not self.streaming:
                raise
            self.streaming = False
            payload = self._request("/chat/completions", {**body, "stream": False})
        try:
            return local_reply(payload, self.model, provider_id=self.provider_id)
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError("server", "The provider returned an error: unexpected reply shape.") from None

    def check_details(self) -> tuple[str, list[str]]:
        payload = self._request("/models", timeout=CHECK_TIMEOUT)
        rows = payload.get("data", []) if isinstance(payload, dict) else []
        ids = [str(row.get("id", "")).strip() for row in rows if isinstance(row, dict) and str(row.get("id", "")).strip()]
        if not ids:
            return "Connected, but the server lists no models.", []
        if self.model and self.model not in ids:
            message = (f"Connected · serving {', '.join(ids[:3])}" + (" and more" if len(ids) > 3 else "")
                       + " · the model field doesn't match it, which llama-server ignores but mlx_lm.server needs.")
            return message, ids
        noun = "model" if len(ids) == 1 else "models"
        return f"Connected · {len(ids)} {noun} available", ids

    def check(self) -> str:
        return self.check_details()[0]


class OpenRouterProvider(LocalServerProvider):
    """OpenRouter speaks Chat Completions with a nested reasoning option."""

    provider_id = "openrouter"
    API_BASE_URL = "https://openrouter.ai/api/v1"

    def __init__(self, *, model: str, api_key: str, thinking_level: str = AUTO):
        super().__init__(base_url=self.API_BASE_URL, model=model, api_key=api_key, thinking_level=thinking_level)

    def _set_effort(self, body: dict) -> None:
        body["reasoning"] = {"effort": self.thinking_level.lower()}
