"""Interactive 30/60fps live Stage Playback Controller for Heart Events Studio.

Thin Qt shell over pure-Python ``meetcute_core.stage_sim``. Drives a ``QTimer``
at 30fps (or 60fps), emits ``frameChanged(StageFrame)`` and
``cursorChanged(cut_idx, beat_idx, branch_path)``, pauses automatically on
interactive ``ChoiceAnchor`` prompts, supports live ``choose_option`` /
``rewind_to_choice``, and toggles ``View through Camera``.
"""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from meetcute_core.event_assets import EventAssetPack, parse_event_assets
from meetcute_core.stage_sim import (
    StageFrame,
    advance_playback_cursor,
    evaluate_scene_at,
    resolve_choice_cursor,
    rewind_choice_cursor,
    step_cursor,
)
from meetcute_core.story import StoryEvent, parse_event


class StagePlaybackController(QObject):
    """Drives deterministic real-time Heart Event playback on a StageCanvas."""

    frameChanged = Signal(object)
    cursorChanged = Signal(int, int, object)
    playingChanged = Signal(bool)
    speedChanged = Signal(float)
    cameraViewChanged = Signal(bool)
    choicePrompted = Signal(object)
    playbackFinished = Signal()

    def __init__(self, parent: QObject | None = None, *, fps: int = 30):
        super().__init__(parent)
        self._fps = 60 if fps >= 60 else 30
        self._base_interval_ms = max(16, round(1000 / self._fps))

        self._event: StoryEvent | None = None
        self._assets: EventAssetPack = EventAssetPack()
        self._map_meta: Any = None
        self._farmer_gender: str = "female"
        self._farmer_name: str = "Farmer"
        self._npc_name: str | None = None

        self._cut_index: int = 0
        self._beat_index: int = 0
        self._elapsed_ms: int = 0
        self._choice_path: tuple[Any, ...] = ()
        self._waiting_for_choice: bool = False
        self._finished: bool = False
        self._resume_after_choice: bool = False

        self._playing: bool = False
        self._speed: float = 1.0
        self._camera_view: bool = False
        self._last_frame: StageFrame | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(self._base_interval_ms)
        self._timer.timeout.connect(self._on_timeout)

    @property
    def cut_index(self) -> int:
        return self._cut_index

    @property
    def beat_index(self) -> int:
        return self._beat_index

    @property
    def elapsed_ms(self) -> int:
        return self._elapsed_ms

    @property
    def choice_path(self) -> tuple[Any, ...]:
        return self._choice_path

    @property
    def waiting_for_choice(self) -> bool:
        return self._waiting_for_choice

    @property
    def finished(self) -> bool:
        return self._finished

    def is_playing(self) -> bool:
        return self._playing

    def speed(self) -> float:
        return self._speed

    def camera_view(self) -> bool:
        return self._camera_view

    def current_frame(self) -> StageFrame | None:
        return self._last_frame

    def bind_canvas(self, canvas) -> None:
        """Connect playback outputs and interactive choice clicks to a StageCanvas."""
        self.frameChanged.connect(canvas.set_stage_frame)
        self.cameraViewChanged.connect(canvas.set_camera_view)
        canvas.choiceSelected.connect(self.choose_option)

    def set_event(
        self,
        event: StoryEvent | dict[str, Any] | None,
        assets: EventAssetPack | dict[str, Any] | None = None,
        *,
        map_meta: Any = None,
        farmer_gender: str = "female",
        farmer_name: str = "Farmer",
        npc_name: str | None = None,
        reset_cursor: bool = True,
    ) -> StageFrame | None:
        self.pause()
        self._event = None if event is None else (event if isinstance(event, StoryEvent) else parse_event(event))
        self._assets = assets if isinstance(assets, EventAssetPack) else parse_event_assets(assets)
        self._map_meta = map_meta
        self._farmer_gender = "male" if farmer_gender == "male" else "female"
        self._farmer_name = farmer_name or "Farmer"
        if npc_name is not None:
            self._npc_name = npc_name.strip() or None
        elif self._event is None:
            self._npc_name = None
        if reset_cursor or self._event is None:
            self._cut_index = 0
            self._beat_index = 0
            self._elapsed_ms = 0
            self._choice_path = ()
            self._waiting_for_choice = False
            self._finished = False
            self._resume_after_choice = False
        if self._event is None:
            self._last_frame = None
            return None
        return self._emit_current_frame(emit_cursor=True)

    def set_cursor(
        self,
        cut_index: int,
        beat_index: int,
        elapsed_ms: int = 0,
        choice_path: tuple[Any, ...] | list[Any] | None = None,
    ) -> StageFrame | None:
        if self._event is None:
            return None
        self._cut_index = max(0, int(cut_index))
        self._beat_index = int(beat_index)
        self._elapsed_ms = max(0, int(elapsed_ms))
        if choice_path is not None:
            self._choice_path = tuple(choice_path)
        self._finished = False
        return self._emit_current_frame(emit_cursor=True)

    def play(self) -> None:
        if self._event is None:
            return
        if self._finished:
            self._cut_index = 0
            self._beat_index = 0
            self._elapsed_ms = 0
            self._choice_path = ()
            self._finished = False
        frame = self._emit_current_frame(emit_cursor=False)
        if frame is not None and frame.waiting_for_choice:
            self._waiting_for_choice = True
            self._resume_after_choice = True
            self._set_playing(False)
            if frame.dialogue is not None:
                self.choicePrompted.emit(frame.dialogue)
            return
        self._set_playing(True)

    def pause(self) -> None:
        self._resume_after_choice = False
        self._set_playing(False)

    def toggle_play(self) -> None:
        if self._playing:
            self.pause()
        else:
            self.play()

    def play_from_current(self) -> None:
        if self._event is None:
            return
        self._elapsed_ms = 0
        self._finished = False
        self.play()

    def restart(self, *, autoplay: bool = True) -> StageFrame | None:
        if self._event is None:
            return None
        self._cut_index = 0
        self._beat_index = 0
        self._elapsed_ms = 0
        self._choice_path = ()
        self._waiting_for_choice = False
        self._finished = False
        self._resume_after_choice = False
        frame = self._emit_current_frame(emit_cursor=True)
        if autoplay:
            self.play()
        else:
            self.pause()
        return frame

    def step_prev(self) -> StageFrame | None:
        if self._event is None:
            return None
        self.pause()
        cur = step_cursor(
            self._event,
            self._cut_index,
            self._beat_index,
            -1,
            self._choice_path,
            assets=self._assets,
            map_meta=self._map_meta,
            farmer_gender=self._farmer_gender,
            farmer_name=self._farmer_name,
            npc_name=self._npc_name,
        )
        self._apply_cursor(cur)
        return self._emit_current_frame(emit_cursor=True)

    def step_next(self) -> StageFrame | None:
        if self._event is None:
            return None
        self.pause()
        cur = step_cursor(
            self._event,
            self._cut_index,
            self._beat_index,
            +1,
            self._choice_path,
            assets=self._assets,
            map_meta=self._map_meta,
            farmer_gender=self._farmer_gender,
            farmer_name=self._farmer_name,
            npc_name=self._npc_name,
        )
        self._apply_cursor(cur)
        return self._emit_current_frame(emit_cursor=True)

    def set_speed(self, multiplier: float) -> None:
        val = float(multiplier)
        if not math.isfinite(val):
            return
        clamped = max(0.25, min(4.0, val))
        if abs(clamped - self._speed) > 1e-6:
            self._speed = clamped
            self.speedChanged.emit(clamped)

    def choose_option(self, index: int) -> StageFrame | None:
        """Select an interactive choice option and step directly into that option/branch."""
        if self._event is None:
            return None
        was_playing_or_waiting = self._playing or self._resume_after_choice
        cur = resolve_choice_cursor(
            self._event,
            self._cut_index,
            self._beat_index,
            int(index),
            self._choice_path,
            assets=self._assets,
            map_meta=self._map_meta,
            farmer_gender=self._farmer_gender,
            farmer_name=self._farmer_name,
            npc_name=self._npc_name,
        )
        self._apply_cursor(cur)
        frame = self._emit_current_frame(emit_cursor=True)
        if cur.finished:
            self._set_playing(False)
            self.playbackFinished.emit()
        elif frame is not None and frame.waiting_for_choice:
            self._waiting_for_choice = True
            self._resume_after_choice = was_playing_or_waiting
            self._set_playing(False)
            if frame.dialogue is not None:
                self.choicePrompted.emit(frame.dialogue)
        elif was_playing_or_waiting:
            self._resume_after_choice = False
            self._set_playing(True)
        return frame

    def rewind_to_choice(self) -> StageFrame | None:
        """Rewind back to the most recent branch/reply choice point so the user can test another option."""
        if self._event is None:
            return None
        self.pause()
        cur = rewind_choice_cursor(
            self._event,
            self._choice_path,
            assets=self._assets,
            map_meta=self._map_meta,
            farmer_gender=self._farmer_gender,
            farmer_name=self._farmer_name,
            npc_name=self._npc_name,
        )
        self._apply_cursor(cur)
        frame = self._emit_current_frame(emit_cursor=True)
        if frame is not None and frame.waiting_for_choice and frame.dialogue is not None:
            self.choicePrompted.emit(frame.dialogue)
        return frame

    def set_camera_view(self, enabled: bool) -> None:
        flag = bool(enabled)
        if flag != self._camera_view:
            self._camera_view = flag
            self.cameraViewChanged.emit(flag)

    def _on_timeout(self) -> None:
        self.tick()

    def tick(self, delta_ms: int | None = None) -> StageFrame | None:
        """Advance playback by ``delta_ms`` (scaled by speed when omitted) and emit the new StageFrame."""
        if self._event is None:
            return None
        step_ms = (
            max(1, round(self._base_interval_ms * self._speed))
            if delta_ms is None
            else max(0, int(round(delta_ms * self._speed)))
        )
        prev_key = (self._cut_index, self._beat_index, self._choice_path)
        cur = advance_playback_cursor(
            self._event,
            self._cut_index,
            self._beat_index,
            self._elapsed_ms,
            step_ms,
            self._choice_path,
            assets=self._assets,
            map_meta=self._map_meta,
            farmer_gender=self._farmer_gender,
            farmer_name=self._farmer_name,
            npc_name=self._npc_name,
        )
        self._apply_cursor(cur)
        moved_beat = (self._cut_index, self._beat_index, self._choice_path) != prev_key
        frame = self._emit_current_frame(emit_cursor=moved_beat)

        if cur.waiting_for_choice or (frame is not None and frame.waiting_for_choice):
            self._waiting_for_choice = True
            self._resume_after_choice = self._playing or self._resume_after_choice
            self._set_playing(False)
            if frame is not None and frame.dialogue is not None:
                self.choicePrompted.emit(frame.dialogue)
        elif cur.finished:
            self._set_playing(False)
            self.playbackFinished.emit()
        return frame

    def _set_playing(self, playing: bool) -> None:
        if playing:
            if not self._timer.isActive():
                self._timer.start(self._base_interval_ms)
        else:
            if self._timer.isActive():
                self._timer.stop()
        if self._playing != playing:
            self._playing = playing
            self.playingChanged.emit(playing)

    def _apply_cursor(self, cur) -> None:
        self._cut_index = cur.cut_index
        self._beat_index = cur.beat_index
        self._elapsed_ms = cur.elapsed_ms
        self._choice_path = tuple(cur.choice_path)
        self._waiting_for_choice = bool(cur.waiting_for_choice)
        self._finished = bool(cur.finished)

    def _emit_current_frame(self, *, emit_cursor: bool) -> StageFrame | None:
        if self._event is None:
            return None
        frame = evaluate_scene_at(
            self._event,
            self._assets,
            self._cut_index,
            self._beat_index,
            self._elapsed_ms,
            self._choice_path,
            map_meta=self._map_meta,
            farmer_gender=self._farmer_gender,
            farmer_name=self._farmer_name,
            npc_name=self._npc_name,
        )
        self._last_frame = frame
        self._waiting_for_choice = frame.waiting_for_choice
        self.frameChanged.emit(frame)
        if emit_cursor:
            self.cursorChanged.emit(frame.cut_index, frame.beat_index, frame.branch_stack)
        return frame
