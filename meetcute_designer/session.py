"""The designer's turn loop: one user message in, provider calls and tool calls until the model is done."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Protocol

from meetcute_core.pixel_sheets import SheetError

from .artwork import artwork_request, prepare_artwork
from .artwork_tool import ARTWORK_TOOL, ArtworkRequest, GeneratedArtwork, artwork_enabled, resolve_event_artwork_target
from .context import WORKSPACE_HEADING, WorkspaceContext
from .prompts import ARTWORK_SYSTEM_PROMPT, CONTEXT_HEADING, SYSTEM_PROMPT, context_block
from .providers import (
    STREAM_RESET,
    Provider,
    ProviderError,
    StreamCancelled,
    Text,
    ToolCall,
    ToolResult,
    Turn,
    strip_think_tags,
)
from .tools import ToolContext, ToolError, run_tool, tool_specs


BUDGET_NOTICE = "That's a lot of changes for one turn. Tell me what to do next."
LENGTH_NOTICE = "The reply was cut short. Ask me to continue."
EMPTY_REPLY_NOTICE = "The model didn't return a reply. Try asking again."
INVALID_JSON = "The tool input wasn't valid JSON. Send it again."
STOPPED = "Stopped"
PROJECT_CHANGED = "The project changed, so I stopped."


class PortClosed(RuntimeError):
    """The document port was retired (another project opened) while a turn was running."""


class CancelToken:
    """Per-turn cancellation flag created before launching a worker thread."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self.notice: str = STOPPED

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self, notice: str | None = None) -> None:
        if notice is not None:
            self.notice = notice
        self._event.set()


class DocumentPort(Protocol):
    def snapshot(self) -> dict: ...

    def apply(self, document: dict, receipt: dict) -> None: ...


@dataclass(frozen=True)
class Limits:
    tool_calls: int = 24
    repeated_failures: int = 3


class DesignerSession:
    """Holds the transcript; ``run_turn`` blocks and reports through ``on_event``.

    Events: ``thinking`` (empty string when model reasoning begins), ``assistant_delta``
    (a fragment of the reply as it arrives), ``assistant_reset`` (clear streamed preview
    after bare ``</think>``), ``assistant`` (a whole text block, once the reply has settled),
    ``tool_start`` (tool name), ``artwork`` (GeneratedArtwork), ``receipt`` (dict),
    ``notice`` (text), ``error`` (text) and,
    last in every turn, ``done`` (None).
    """

    def __init__(self, provider: Provider, port: DocumentPort, *, limits: Limits = Limits()):
        self.provider = provider
        self.port = port
        self.limits = limits
        self.turns: list[Turn] = []
        self.last_error_kind: str = ""
        self._lock = threading.Lock()
        self._active_token: CancelToken | None = None

    def begin_turn(self) -> CancelToken:
        """Create and arm the active turn's cancel token before starting a worker thread."""
        token = CancelToken()
        with self._lock:
            self._active_token = token
        return token

    def cancel(self, token: CancelToken | None = None) -> None:
        with self._lock:
            target = token if token is not None else self._active_token
        if target is not None:
            target.cancel()
        abort = getattr(self.provider, "abort", None)
        if callable(abort):
            abort()

    def _workspace_context(self) -> WorkspaceContext | None:
        getter = getattr(self.port, "workspace_context", None)
        if not callable(getter):
            return None
        ctx = getter()
        return ctx if isinstance(ctx, WorkspaceContext) else None

    def _tool_context_paths(self) -> tuple[Path | None, Path | None]:
        getter = getattr(self.port, "tool_context_paths", None)
        if not callable(getter):
            return None, None
        result = getter()
        if isinstance(result, tuple) and len(result) == 2:
            pf = Path(result[0]) if result[0] is not None else None
            gr = Path(result[1]) if result[1] is not None else None
            return pf, gr
        return None, None

    def _strip_old_contexts(self) -> None:
        prefixes = (CONTEXT_HEADING + "\n", WORKSPACE_HEADING + "\n")
        for turn in self.turns:
            if (turn.role == "user" and len(turn.content) >= 2
                    and isinstance(turn.content[0], Text)
                    and turn.content[0].text.startswith(prefixes)):
                turn.content = turn.content[1:]

    def _close_turn(self, start: int, fallback: str) -> None:
        """Keep ``self.turns`` in a valid alternating user/assistant state on every exit."""
        if len(self.turns) <= start:
            return
        if self.turns[-1].role == "user":
            if len(self.turns) == start + 1:
                del self.turns[start:]
            else:
                self.turns.append(Turn("assistant", [Text(fallback)]))

    def run_turn(
        self,
        text: str | ArtworkRequest,
        on_event: Callable[[str, object], None],
        *,
        cancel_token: CancelToken | None = None,
    ) -> None:
        token = self.begin_turn() if cancel_token is None else cancel_token
        self.last_error_kind = ""
        start = len(self.turns)
        try:
            if isinstance(text, ArtworkRequest):
                # Regenerate the selected preview without replaying any other edits or calls.
                on_event("tool_start", ARTWORK_TOOL.name)
                try:
                    self._generate(text, on_event, token)
                except (ProviderError, SheetError, ToolError) as exc:
                    on_event("notice", str(exc))
            else:
                self._run(text, on_event, start, token)
        except StreamCancelled:
            on_event("notice", token.notice)
        except PortClosed:
            del self.turns[start:]
            on_event("notice", PROJECT_CHANGED)
        except Exception as exc:
            del self.turns[start:]
            on_event("error", f"Something went wrong in the designer ({type(exc).__name__}). Undo if anything looks off.")
        finally:
            with self._lock:
                if self._active_token is token:
                    self._active_token = None
            on_event("done", None)

    def _run(self, text, on_event, start, token: CancelToken):
        if token.cancelled:
            on_event("notice", token.notice)
            return
        snapshot = self.port.snapshot()
        workspace = self._workspace_context()
        self._strip_old_contexts()
        self.turns.append(Turn("user", [Text(context_block(snapshot, workspace=workspace)), Text(text)]))
        tools = tool_specs()
        system = SYSTEM_PROMPT
        if artwork_enabled(self.provider):
            tools.append(ARTWORK_TOOL)
            system = ARTWORK_SYSTEM_PROMPT
        attempted_images = set()
        calls_made = 0
        failures: dict[str, int] = {}
        last_failure = ""
        while True:
            if token.cancelled:
                self._close_turn(start, token.notice)
                on_event("notice", token.notice)
                return
            streamed = []
            thinking_announced = False

            def hear(fragment):
                if token.cancelled:
                    raise StreamCancelled()
                if fragment is STREAM_RESET:
                    if streamed:
                        streamed.clear()
                        on_event("assistant_reset", "")
                    return
                if fragment:
                    streamed.append(fragment)
                    on_event("assistant_delta", fragment)

            def hear_thinking(_fragment):
                nonlocal thinking_announced
                if token.cancelled:
                    raise StreamCancelled()
                if not thinking_announced:
                    thinking_announced = True
                    on_event("thinking", "")

            try:
                if getattr(self.provider, "supports_thinking_events", False):
                    reply = self.provider.complete(
                        system=system,
                        tools=tools,
                        turns=list(self.turns),
                        on_text=hear,
                        on_thinking=hear_thinking,
                    )
                else:
                    reply = self.provider.complete(system=system, tools=tools, turns=list(self.turns), on_text=hear)
            except StreamCancelled:
                partial = strip_think_tags("".join(streamed))
                if partial.strip():
                    on_event("assistant", partial)
                    self.turns.append(Turn("assistant", [Text(partial)]))
                self._close_turn(start, token.notice)
                on_event("notice", token.notice)
                return
            except ProviderError as exc:
                self.last_error_kind = exc.kind
                self._close_turn(start, exc.message)
                on_event("error", exc.message)
                return
            texts = [block for block in reply.content if isinstance(block, Text) and block.text.strip()]
            for block in texts:
                on_event("assistant", block.text)
            calls = [block for block in reply.content if isinstance(block, ToolCall)]
            if reply.stop in ("length", "refusal") or (token.cancelled and calls):
                if texts:
                    self.turns.append(Turn("assistant", list(texts)))
                if token.cancelled and calls:
                    notice = token.notice
                elif reply.stop == "length":
                    notice = LENGTH_NOTICE
                else:
                    notice = reply.detail or "The provider declined to answer."
                self._close_turn(start, notice)
                on_event("notice", notice)
                return
            if texts or calls:
                self.turns.append(Turn("assistant", list(reply.content), raw=reply.raw))
            if not calls:
                if not texts and calls_made == 0:
                    on_event("notice", EMPTY_REPLY_NOTICE)
                self._close_turn(start, "Done.")
                return
            results = []
            for call in calls:
                if token.cancelled:
                    results.append(ToolResult(call.id, token.notice, True, name=call.name))
                    continue
                on_event("tool_start", call.name)
                result = self._run_call(call, on_event, token, attempted_images)
                if result.is_error:
                    failures[call.name] = failures.get(call.name, 0) + 1
                    last_failure = result.content
                else:
                    failures[call.name] = 0
                results.append(result)
            self.turns.append(Turn("user", results))
            if token.cancelled:
                self._close_turn(start, token.notice)
                on_event("notice", token.notice)
                return
            calls_made += len(calls)
            if calls_made >= self.limits.tool_calls:
                self._close_turn(start, BUDGET_NOTICE)
                on_event("notice", BUDGET_NOTICE)
                return
            if any(count >= self.limits.repeated_failures for count in failures.values()):
                notice = "I couldn't make that change. " + last_failure
                self._close_turn(start, notice)
                on_event("notice", notice)
                return

    def _generate(self, request: ArtworkRequest, on_event, token: CancelToken, *, snapshot: dict | None = None) -> None:
        if not artwork_enabled(self.provider):
            raise ToolError("Choose an image model in Set up AI designer to generate artwork.")
        doc = snapshot if snapshot is not None else self.port.snapshot()
        character = doc["character"]
        # Pre-billing validation for Heart Event asset targets: fails BEFORE any paid image call.
        _, frame_size = resolve_event_artwork_target(doc, request)
        romanceable = request.needs_romance_frames(character)
        description = request.prompt
        if request.variant:
            description = f"{request.variant.title()} appearance. {description}"
        prompt, ratio = artwork_request(request.kind, description, romanceable=romanceable, frame_size=frame_size)
        if token.cancelled:
            raise StreamCancelled()
        payload = self.provider.generate_image(prompt, aspect_ratio=ratio, opaque=request.kind == "residence")
        if token.cancelled:
            raise StreamCancelled()
        png = prepare_artwork(payload, request.kind, romanceable=romanceable, frame_size=frame_size)
        if token.cancelled:
            raise StreamCancelled()
        on_event("artwork", GeneratedArtwork(request, character["id"], self.provider.provider_id,
                                             self.provider.image_model, png))

    def _run_call(self, call: ToolCall, on_event, token: CancelToken, attempted_images: set) -> ToolResult:
        if not isinstance(call.input, dict) or "_invalid_json" in call.input:
            return ToolResult(call.id, INVALID_JSON, True, name=call.name)
        try:
            if call.name == ARTWORK_TOOL.name:
                request = ArtworkRequest.from_input(call.input)
                # Pre-billing check BEFORE locking the per-turn attempt slot.
                doc = self.port.snapshot()
                resolve_event_artwork_target(doc, request)
                # A provider may retry a failed function automatically. Never bill twice for a preview.
                key = request.attempt_key
                if key in attempted_images:
                    raise ToolError("Only one preview of each kind/asset per message. Do not retry this turn.")
                attempted_images.add(key)
                self._generate(request, on_event, token, snapshot=doc)
                return ToolResult(call.id, f"{request.title} preview shown in chat. Awaiting the creator's "
                                  "choice to apply it. No project change yet.", name=call.name)
            document = self.port.snapshot()
            project_file, game_root = self._tool_context_paths()
        except PortClosed as exc:
            return self._project_changed(call, exc, token)
        except StreamCancelled:
            if not token.cancelled:
                token.cancel()
            return ToolResult(call.id, token.notice, True, name=call.name)
        except (ProviderError, SheetError) as exc:
            if not token.cancelled:
                on_event("notice", str(exc))
            return ToolResult(call.id, f"{exc} Do not retry this turn.", True, name=call.name)
        except ToolError as exc:
            return ToolResult(call.id, str(exc), True, name=call.name)
        try:
            tool_ctx = ToolContext(self.provider.label, project_file=project_file, game_root=game_root)
            outcome = run_tool(call.name, document, call.input, tool_ctx)
        except ToolError as exc:
            return ToolResult(call.id, str(exc), True, name=call.name)
        except Exception as exc:
            return ToolResult(
                call.id,
                f"The tool failed unexpectedly ({type(exc).__name__}). Try a different change.",
                True,
                name=call.name,
            )
        if outcome.receipt is not None:
            try:
                self.port.apply(outcome.document, outcome.receipt)
            except PortClosed as exc:
                return self._project_changed(call, exc, token)

            on_event("receipt", outcome.receipt)
        return ToolResult(call.id, outcome.message, name=call.name)

    def _project_changed(self, call, exc, token: CancelToken):
        token.cancel(PROJECT_CHANGED)
        return ToolResult(call.id, str(exc), True, name=call.name)
