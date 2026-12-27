"""Vanilla Event Dissector & read-only vanilla story previews with v2 adaptation import.

Browses all 12 canonical Stardew Valley marriage candidates' heart events from a
local installation (graceful fallback when unavailable), annotates real cutscene
techniques (custom animations, temporary maps, multi-actor crowds, branching
choices, kiss moments, mood lighting/glows, creatures/cameos, camera pans),
plays events live on StageCanvas via StagePlaybackController, and imports
selected scenes as editable v2 StoryEvent adaptations while preserving 100%
backward compatibility with existing callers and tests.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any
import uuid

from PySide6.QtCore import Qt, Signal, QThread, QTimer, QSignalBlocker
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout,
    QListWidget, QListWidgetItem, QPlainTextEdit, QSizePolicy, QSplitter,
    QTabWidget, QVBoxLayout, QWidget, QMessageBox,
)

from meetcute_core.event_assets import EventAssetPack
from meetcute_core.game_scene_assets import content_root, discover_game_root
from meetcute_core.locations import location_name
from meetcute_core.projects import new_project
from meetcute_core.rehearsal import preview_dialogue
from meetcute_core.scene_preview import resolve_scene_preview
from meetcute_core.story import (
    ActorFx,
    ActorMotion,
    Beat,
    CameraAction,
    ChoiceAnchor,
    ChoiceBranch,
    DialogueAnchor,
    MoodAudioAction,
    OutfitAction,
    PropAction,
    SceneCut,
    SpriteAction,
    StoryEffect,
    StoryEvent,
    WalkAction,
)
from meetcute_core.vanilla_story import (
    VANILLA_NPCS,
    apply_vanilla_story,
    initialize_vanilla_story,
    load_vanilla_story,
    parse_vanilla_event_to_v2,
    preview_vanilla_initialization,
)
from meetcute_core.game_install import GameInstallError
from .events.icons import event_icon
from .events.stage_playback import StagePlaybackController
from .game_connection import game_connection
from .game_import import game_import_settings, LocalGameSourceWidget
from .skin import COLORS
from .stage_canvas import StageCanvas, image_from_pixels as _image
from .widgets import button, label
from .story_icons import story_icon


LEGACY_GAME_KEY = "localGame/installationFolder"
CATEGORIES = {"heart_event": "Heart event", "continuation": "Follow-up", "branch": "Branch", "appearance": "Other appearance"}
_MONO_FAMILIES = (
    "Menlo", "SF Mono", "Monaco", "Consolas", "Cascadia Mono",
    "DejaVu Sans Mono", "Liberation Mono", "Courier New",
)


def _fixed_font_family() -> str | None:
    installed = set(QFontDatabase.families())
    for candidate in _MONO_FAMILIES:
        if candidate in installed:
            return candidate
    fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family().strip()
    if fixed and fixed.casefold() != "monospace" and fixed in installed:
        return fixed
    return None


def _set_tone(widget, tone=""):
    value = tone or ""
    if widget.property("tone") != value:
        widget.setProperty("tone", value)
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
        widget.update()


def _story_counts(counts, *, drafts=False):
    names = (("events", "draft" if drafts else "event"), ("chapters", "chapter"),
             ("relationships", "relationship arc"))
    return " · ".join(f"{counts[key]} {name}{'' if counts[key] == 1 else 's'}" for key, name in names)


def _event_caption(entry):
    hearts = entry.get("hearts")
    threshold = f"{hearts:g} hearts" if isinstance(hearts, (int, float)) else CATEGORIES.get(entry.get("category"), "Relationship scene")
    return threshold + " · " + (location_name(entry.get("location", "")) or "Location unspecified")


def _preview_transcript(transcript, farmer_gender):
    lines = []
    for line in transcript.split("\n"):
        speaker, separator, payload = line.partition(": ")
        prefix = speaker + separator if separator else ""
        lines.append(prefix + preview_dialogue(payload if separator else line, farmer_gender=farmer_gender))
    return "\n".join(lines)


def analyze_event_techniques(event: StoryEvent, assets: EventAssetPack) -> list[str]:
    """Extract readable Stardew cutscene technique tags for the Dissector."""
    tags: list[str] = []

    def add(tag: str) -> None:
        if tag not in tags:
            tags.append(tag)

    max_actors = max((len(cut.actors) for cut in event.scenes), default=0)
    if max_actors >= 6:
        add(f"Multi-Actor Crowd ({max_actors})")
    if len(event.scenes) > 1:
        add(f"Multi-Scene ({len(event.scenes)} scenes)")
    if assets.cutscene_maps or any(c.map_ref.kind == "cutscene_map" for c in event.scenes):
        add("Temporary Map")
    if assets.temp_actors:
        add(f"Creature / Cameo ({len(assets.temp_actors)})")
    if event.branches:
        add(f"Branching Choice ({len(event.branches)} branches)")

    def scan_beat(beat: Beat) -> None:
        if isinstance(beat.anchor, ChoiceAnchor):
            if beat.anchor.mode == "quick_reply":
                add("Quick Reply")
            elif beat.anchor.mode == "branch":
                add("Branching Choice")
            elif beat.anchor.mode == "conditional_branch":
                add("Conditional Branch")
            elif beat.anchor.mode == "set_split":
                add("Split Dialogue")
        for cue in beat.cues:
            if isinstance(cue, SpriteAction):
                if cue.mode == "animate":
                    add("Custom Animation")
                elif cue.mode == "kiss_frame":
                    add("Kiss Moment")
            elif isinstance(cue, CameraAction) and cue.mode in ("pan_to_tile", "pan_to_actor"):
                add("Camera Pan")
            elif isinstance(cue, MoodAudioAction) and cue.mode in ("glow", "color_pulse", "ambient"):
                add("Mood Lighting / Glow")
            elif isinstance(cue, OutfitAction):
                add("Event Outfit")
            elif isinstance(cue, PropAction) and cue.mode == "spawn_temp_actor":
                add("Creature / Cameo")

    for cut in event.scenes:
        for b in cut.beats:
            scan_beat(b)
    for br in event.branches.values():
        for seg in br.segments:
            if isinstance(seg, SceneCut):
                for b in seg.beats:
                    scan_beat(b)
            else:
                scan_beat(seg)
    return tags


def _remap_actor_id(actor_id: str, source_npc_name: str) -> str:
    return "$npc" if source_npc_name and actor_id == source_npc_name else actor_id


def _remap_beat_npc(beat: Beat, source_npc_name: str) -> Beat:
    def remap_cue(c):
        if isinstance(c, SpriteAction):
            return replace(c, actor=_remap_actor_id(c.actor, source_npc_name))
        if isinstance(c, ActorMotion):
            return replace(c, actor=_remap_actor_id(c.actor, source_npc_name))
        if isinstance(c, WalkAction):
            return replace(c, actor=_remap_actor_id(c.actor, source_npc_name))
        if isinstance(c, ActorFx):
            return replace(c, actor=_remap_actor_id(c.actor, source_npc_name))
        if isinstance(c, OutfitAction):
            return replace(c, actor=_remap_actor_id(c.actor, source_npc_name))
        if isinstance(c, PropAction) and c.actor:
            return replace(c, actor=_remap_actor_id(c.actor, source_npc_name))
        if isinstance(c, CameraAction) and c.actor:
            return replace(c, actor=_remap_actor_id(c.actor, source_npc_name))
        if isinstance(c, StoryEffect):
            return replace(c, actor=_remap_actor_id(c.actor, source_npc_name))
        return c

    anc = beat.anchor
    if isinstance(anc, DialogueAnchor):
        anc = replace(anc, actor=_remap_actor_id(anc.actor, source_npc_name))
    elif isinstance(anc, WalkAction):
        anc = replace(anc, actor=_remap_actor_id(anc.actor, source_npc_name))
    elif isinstance(anc, ChoiceAnchor) and anc.quick_options:
        anc = replace(
            anc,
            quick_options=tuple(
                replace(opt, beats=tuple(_remap_beat_npc(sb, source_npc_name) for sb in opt.beats))
                for opt in anc.quick_options
            ),
        )
    return replace(beat, id=str(uuid.uuid4()), cues=tuple(remap_cue(c) for c in beat.cues), anchor=anc)


def _remap_cut_npc(cut: SceneCut, source_npc_name: str) -> SceneCut:
    actors = tuple(
        replace(a, id=str(uuid.uuid4()), actor_id=_remap_actor_id(a.actor_id, source_npc_name))
        for a in cut.actors
    )
    cam = replace(cut.camera_start, actor=_remap_actor_id(cut.camera_start.actor, source_npc_name))
    beats = tuple(_remap_beat_npc(b, source_npc_name) for b in cut.beats)
    return replace(cut, id=str(uuid.uuid4()), actors=actors, camera_start=cam, beats=beats)


def adapt_vanilla_entry_to_v2(
    entry: dict[str, Any],
    *,
    source_npc_name: str,
    target_character: dict[str, Any] | None = None,
) -> tuple[StoryEvent, EventAssetPack]:
    """Parse one vanilla catalog entry into an editable v2 StoryEvent mapped to `$npc`."""
    location = str(entry.get("location") or "Town")
    event_key = str(entry.get("event_key") or entry.get("event_id") or "vanilla")
    script = str(entry.get("script") or "continue/0 0/farmer 10 10 2/end")

    # Build related branch scripts map so parse_vanilla_event_to_v2 resolves branches too!
    events_by_loc: dict[str, dict[str, str]] = {location: {event_key: script}}
    reference = entry.get("event", {}).get("story", {}).get("vanilla_source", entry)
    for related in reference.get("related_scripts", []):
        if isinstance(related, dict) and related.get("location") and related.get("event_key"):
            events_by_loc.setdefault(str(related["location"]), {})[str(related["event_key"])] = str(related.get("script", ""))

    parsed, assets = parse_vanilla_event_to_v2(
        location,
        event_key,
        script,
        events_by_loc=events_by_loc,
        target_npc=source_npc_name,
        include_branches=True,
    )

    scenes = tuple(_remap_cut_npc(c, source_npc_name) for c in parsed.scenes)
    branches: dict[str, ChoiceBranch] = {}
    for bid, br in parsed.branches.items():
        segs = tuple(
            _remap_cut_npc(seg, source_npc_name) if isinstance(seg, SceneCut) else _remap_beat_npc(seg, source_npc_name)
            for seg in br.segments
        )
        end_b = replace(br.end_behavior, actor=_remap_actor_id(br.end_behavior.actor, source_npc_name))
        branches[bid] = replace(br, segments=segs, end_behavior=end_b)

    hearts_val = entry.get("hearts")
    clean_hearts = int(hearts_val) if isinstance(hearts_val, int) and 0 <= hearts_val <= 14 else parsed.hearts
    title = _event_caption(entry)
    end_b = replace(parsed.end_behavior, actor=_remap_actor_id(parsed.end_behavior.actor, source_npc_name))
    adapted = replace(
        parsed,
        id=str(uuid.uuid4()),
        name=f"{title} (Adapted)"[:100],
        hearts=clean_hearts,
        status="draft",
        scenes=scenes,
        branches=branches,
        end_behavior=end_b,
        vanilla_source=deepcopy(reference),
    )
    return adapted, assets


def _game_folder(preferred, exported, cancelled):
    if cancelled():
        return None
    if preferred:
        content_root(preferred)
        return preferred
    if exported:
        try:
            content_root(exported)
            return exported
        except (OSError, ValueError, RuntimeError):
            pass
    found = discover_game_root()
    if cancelled():
        return None
    if found is None:
        raise ValueError("Locate your Stardew Valley installation to read its original events.")
    return str(found)


def _catalog(template_id, preferred, exported, cancelled):
    folder = _game_folder(preferred, exported, cancelled)
    if cancelled():
        return None
    bundle = load_vanilla_story(template_id, folder, cancelled=cancelled)
    return {"game_root": folder, "bundle": bundle}


def _scenery(entry, preferred, exported, farmer_gender, cancelled):
    folder = _game_folder(preferred, exported, cancelled)
    if cancelled():
        return None
    source_event = entry.get("source_event") or {
        "location": entry.get("location", ""),
        "story": {"actors": deepcopy(entry.get("actors", [])), "music": entry.get("music", "none")},
    }
    document = new_project()
    document["character"].update(name="Source reference", internal_name="SourceReference")
    result = resolve_scene_preview(document, None, source_event, game_root=folder, farmer_gender=farmer_gender)
    if cancelled():
        return None
    return {"game_root": folder, "assets": result, "event": source_event}


class _Read(QThread):
    ready = Signal(int, object)
    failed = Signal(int, str)

    def __init__(self, token, action, parent):
        super().__init__(parent)
        self.token, self.action = token, action

    def run(self):
        try:
            result = self.action(self.isInterruptionRequested)
            if not self.isInterruptionRequested():
                self.ready.emit(self.token, result)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(self.token, str(exc))


class _ReferenceStage(StageCanvas):
    """Keep source positions immutable while allowing camera inspection and live read-only playback."""

    def fit(self):
        xs = [actor.get("x", 0) for actor in self.actors] or [8]
        ys = [actor.get("y", 0) for actor in self.actors] or [6]
        columns, rows = max(18, max(xs) - min(xs) + 6), max(8, max(ys) - min(ys) + 6)
        center_x, center_y = (min(xs) + max(xs) + 1) / 2, (min(ys) + max(ys)) / 2
        self.bounds = (center_x - columns / 2, center_y - rows / 2, columns, rows)
        self.zoom_factor = 1.0
        self._view_changed()

    def move_selected(self, x, y):
        pass

    def _update_accessibility(self):
        description = self.preview_note + ". " + self.source_note
        self.setAccessibleDescription(description + " Original actor positions are read-only.")
        self.setToolTip(description + "\nScroll to zoom. Middle-drag or hold Space and drag to pan.")


class VanillaStoryDialog(QDialog):
    """Vanilla Event Dissector: browse, study techniques, play live, and import editable v2 adaptations."""

    def __init__(self, character, parent=None, *, reference=None, mode="initialize"):
        super().__init__(parent)
        self.target_character = deepcopy(character)
        self.reference = deepcopy(reference) if reference is not None else None
        self.bundle = None
        self.entries = []
        self.worker = None
        self.scene_worker = None
        self.closing = False
        self._catalog_token = self._scene_token = 0
        self._pending_catalog = self._pending_scene = None
        self._parsed_v2_event: StoryEvent | None = None
        self._parsed_v2_assets: EventAssetPack = EventAssetPack()
        self._technique_tags: list[str] = []
        self.settings = game_import_settings()
        connection = game_connection()

        self.game_root = connection.folder() if connection.state() == "connected" else self._setting(LEGACY_GAME_KEY)
        self.export_root = self._setting(LocalGameSourceWidget.SETTINGS_KEY)
        self.setWindowTitle(
            "Original vanilla event" if reference is not None else "Browse Stardew Valley events"
        )
        self.resize(1040, 780)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(10)

        header = QHBoxLayout()
        header.addWidget(
            label(
                "Original scene reference" if reference is not None else "Browse Stardew Valley events",
                "sectionTitle",
            ),
            1,
        )
        self.mode = QComboBox()
        self.mode.addItem("Load template · replace story", "initialize")
        self.mode.addItem("Import as editable adaptation (add)", "append")
        self.mode.setCurrentIndex(max(0, self.mode.findData(mode)))
        self.mode.setAccessibleName("How to use this vanilla story")
        self.mode.setVisible(reference is None)
        header.addWidget(self.mode)
        root.addLayout(header)

        self.mapping = label("", "muted", True)
        self.mapping.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.mapping)

        source_row = QHBoxLayout()
        self.source = label("Reading local game source…", "hint")
        self.source.setTextFormat(Qt.TextFormat.PlainText)
        self.source.setMinimumWidth(0)
        self.source.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        source_row.addWidget(self.source, 1)
        self.change_source_button = button("Change…", self.change_source, "quiet")
        source_row.addWidget(self.change_source_button)
        root.addLayout(source_row)

        self.status = label("", "notice", True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.status)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(12)
        self.splitter.setChildrenCollapsible(False)

        selection = QWidget()
        selection_layout = QVBoxLayout(selection)
        selection_layout.setContentsMargins(0, 0, 0, 0)
        self.npc = QComboBox()
        self.npc.setAccessibleName("Vanilla reference NPC")
        for identity, npc in VANILLA_NPCS.items():
            self.npc.addItem(npc["name"], identity)
        selection_layout.addWidget(self.npc)
        self.show_appearances = QCheckBox("Show other appearances")
        self.show_appearances.setToolTip("Optional scenes in which this NPC appears, separate from their own relationship events.")
        selection_layout.addWidget(self.show_appearances)
        self.events = QListWidget()
        self.events.setWordWrap(True)
        self.events.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.events.setMinimumWidth(200)
        self.events.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.events.setAccessibleName("Vanilla scenes to inspect or adapt")
        selection_layout.addWidget(self.events, 1)
        choices = QHBoxLayout()
        choices.addWidget(button("Select shown", lambda: self.select_shown(True), "quiet"))
        choices.addWidget(button("Clear", lambda: self.select_shown(False), "quiet"))
        choices.addStretch()
        selection_layout.addLayout(choices)
        self.splitter.addWidget(selection)
        selection.setVisible(reference is None)

        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(6)
        self.event_title = label("Choose an event to inspect its original scene.", "sectionTitle", True)
        self.event_title.setTextFormat(Qt.TextFormat.PlainText)
        detail_layout.addWidget(self.event_title)

        # Annotated Stardew Techniques strip
        self.techniques_bar = QFrame()
        self.techniques_bar.setObjectName("techniqueStrip")
        self.techniques_bar.setStyleSheet(
            f"QFrame#techniqueStrip {{ background: {COLORS['gold_soft']}; border: 1px solid {COLORS['gold_rule']}; "
            f"border-radius: 5px; }}"
        )
        tb_lay = QHBoxLayout(self.techniques_bar)
        tb_lay.setContentsMargins(8, 4, 8, 4)
        tb_lay.setSpacing(6)
        self.techniques_label = label("Techniques: —", "hint", True)
        self.techniques_label.setTextFormat(Qt.TextFormat.PlainText)
        self.techniques_label.setStyleSheet(f"color: {COLORS['gold_ink']}; font-weight: 600; font-size: 11px;")
        tb_lay.addWidget(self.techniques_label, 1)
        self.techniques_bar.setVisible(False)
        detail_layout.addWidget(self.techniques_bar)

        self.preview_splitter = QSplitter(Qt.Orientation.Vertical)
        stage = QWidget()
        stage_layout = QVBoxLayout(stage)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.setSpacing(4)
        self.canvas = _ReferenceStage()
        self.canvas.set_header_visible(False)
        self.canvas.setAccessibleName("Original event staging, read-only")
        self.canvas.setMinimumHeight(180)
        stage_layout.addWidget(self.canvas, 1)

        # Live Playback & Framing Bar
        stage_controls = QHBoxLayout()
        stage_controls.setContentsMargins(0, 0, 0, 0)
        stage_controls.setSpacing(4)
        self.playback_controller = StagePlaybackController(self, fps=30)
        self.playback_controller.bind_canvas(self.canvas)
        self.playback_controller.playingChanged.connect(self._on_playback_toggled)

        self.restart_preview_btn = button("", self.restart_live_playback, "quiet")
        self.restart_preview_btn.setIcon(event_icon("rewind", 14))
        self.restart_preview_btn.setToolTip("Restart scene preview")
        self.restart_preview_btn.setAccessibleName("Restart live vanilla preview")
        self.step_prev_btn = button("", self.step_prev_live_playback, "quiet")
        self.step_prev_btn.setIcon(event_icon("prev", 14))
        self.step_prev_btn.setToolTip("Previous step")
        self.step_prev_btn.setAccessibleName("Previous step in vanilla preview")
        self.play_preview_btn = button("Play scene", self.toggle_live_playback, "primary")
        self.play_preview_btn.setIcon(event_icon("play", 14, tone="light"))
        self.play_preview_btn.setAccessibleName("Play or pause live vanilla scene preview")
        self.step_next_btn = button("", self.step_next_live_playback, "quiet")
        self.step_next_btn.setIcon(event_icon("next", 14))
        self.step_next_btn.setToolTip("Next step")
        self.step_next_btn.setAccessibleName("Next step in vanilla preview")
        stage_controls.addWidget(self.restart_preview_btn)
        stage_controls.addWidget(self.step_prev_btn)
        stage_controls.addWidget(self.play_preview_btn)
        stage_controls.addWidget(self.step_next_btn)
        stage_controls.addStretch()

        self.fit_cast_button = button("Fit cast", self.canvas.fit, "quiet")
        self.fit_map_button = button("Fit map", self.canvas.fit_map, "quiet")
        stage_controls.addWidget(self.fit_cast_button)
        stage_controls.addWidget(self.fit_map_button)
        stage_layout.addLayout(stage_controls)

        camera = QHBoxLayout()
        self.farmer = QComboBox()
        self.farmer.addItem("Woman farmer", "female")
        self.farmer.addItem("Man farmer", "male")
        self.farmer.setAccessibleName("Farmer gender for source scene and dialogue preview")
        camera.addWidget(self.farmer)
        camera.addStretch()
        detail_layout.addLayout(camera)

        self.stage_panel = stage
        stage.hide()
        self.preview_splitter.addWidget(stage)

        self.details = QTabWidget()
        self.details.setDocumentMode(True)
        self.texts = {}
        for key, title in (
            ("transcript", "Scene"),
            ("conditions", "Conditions"),
            ("warnings", "Adaptation notes"),
            ("script", "Original script"),
        ):
            text = QPlainTextEdit()
            text.setReadOnly(True)
            if key == "script":
                mono_family = _fixed_font_family()
                if mono_family:
                    text.setFont(QFont(mono_family))
                    escaped = mono_family.replace("\\", "\\\\").replace('"', '\\"')
                    text.setStyleSheet(f'QPlainTextEdit {{ font-family: "{escaped}"; }}')
            text.setAccessibleName("Original event " + title.lower())
            self.texts[key] = text
            self.details.addTab(
                text,
                story_icon({"transcript": "scene", "conditions": "trigger", "warnings": "aftermath", "script": "storyline"}[key]),
                title,
            )
        self.preview_splitter.addWidget(self.details)
        self.preview_splitter.setSizes([280, 220])
        detail_layout.addWidget(self.preview_splitter, 1)

        self.splitter.addWidget(detail)
        self.splitter.setSizes([280, 700])
        self.splitter.setStretchFactor(1, 1)
        root.addWidget(self.splitter, 1)

        self.impact = label("", "hint", True)
        self.impact.setTextFormat(Qt.TextFormat.PlainText)
        self.impact.setVisible(reference is None)
        root.addWidget(self.impact)
        self.summary = label("", "muted", True)
        root.addWidget(self.summary)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Close if reference is not None else QDialogButtonBox.StandardButton.Cancel
        )
        self.use_button = (
            self.buttons.addButton("Load template…", QDialogButtonBox.ButtonRole.AcceptRole)
            if reference is None else None
        )
        if self.use_button is not None:
            self.use_button.setObjectName("primary")
            self.use_button.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

        self.npc.currentIndexChanged.connect(self.reload)
        self.events.currentRowChanged.connect(self.show_event)
        self.events.itemChanged.connect(self.update_summary)
        self.show_appearances.toggled.connect(self.filter_events)
        self.mode.currentIndexChanged.connect(self.update_summary)
        self.farmer.currentIndexChanged.connect(self.refresh_event)
        QTimer.singleShot(0, self, self.reload)

    def technique_tags(self) -> list[str]:
        return list(self._technique_tags)

    def parsed_v2_event(self) -> StoryEvent | None:
        return self._parsed_v2_event

    def _ensure_playback_loaded(self) -> bool:
        if self._parsed_v2_event is None:
            return False
        if self.playback_controller.current_frame() is None:
            self.playback_controller.set_event(
                self._parsed_v2_event,
                self._parsed_v2_assets,
                farmer_gender=self.farmer.currentData() or "female",
                reset_cursor=True,
            )
        return True

    def toggle_live_playback(self) -> None:
        if not self._ensure_playback_loaded():
            return
        self.playback_controller.toggle_play()

    def restart_live_playback(self) -> None:
        if not self._ensure_playback_loaded():
            return
        self.playback_controller.restart(autoplay=True)

    def step_prev_live_playback(self) -> None:
        if not self._ensure_playback_loaded():
            return
        self.playback_controller.step_prev()

    def step_next_live_playback(self) -> None:
        if not self._ensure_playback_loaded():
            return
        self.playback_controller.step_next()

    def _on_playback_toggled(self, playing: bool) -> None:
        self.play_preview_btn.setText("Pause" if playing else "Play scene")
        self.play_preview_btn.setIcon(event_icon("pause" if playing else "play", 14, tone="light"))

    def build_v2_adaptations(
        self,
        character: dict[str, Any] | None = None,
        event_keys: list[str] | None = None,
    ) -> tuple[list[StoryEvent], EventAssetPack]:
        """Convert selected vanilla catalog entries into editable v2 StoryEvents + EventAssetPack."""
        if not self.bundle:
            return [], EventAssetPack()
        npc_name = str(self.bundle.get("npc", {}).get("name") or self.npc.currentText())
        chosen_keys = set(event_keys if event_keys is not None else self.selected_event_keys())
        events_out: list[StoryEvent] = []
        all_temp_actors = []
        all_maps = []
        seen_ta: set[str] = set()
        seen_cm: set[str] = set()

        for entry in self.entries:
            if entry.get("key") not in chosen_keys:
                continue
            ev, assets = adapt_vanilla_entry_to_v2(
                entry,
                source_npc_name=npc_name,
                target_character=character or self.target_character,
            )
            events_out.append(ev)
            for ta in assets.temp_actors:
                if ta.id not in seen_ta:
                    seen_ta.add(ta.id)
                    all_temp_actors.append(ta)
            for cm in assets.cutscene_maps:
                if cm.id not in seen_cm:
                    seen_cm.add(cm.id)
                    all_maps.append(cm)

        return events_out, EventAssetPack(
            temp_actors=tuple(all_temp_actors),
            cutscene_maps=tuple(all_maps),
        )

    def _set_status(self, text, tone=""):
        self.status.setText(text)
        _set_tone(self.status, tone)

    def _setting(self, key):
        value = self.settings.value(key, "")
        return value.strip() if isinstance(value, str) else ""

    def _remember_source(self, folder):
        self.game_root = str(folder)
        self.settings.setValue(LEGACY_GAME_KEY, self.game_root)
        connection = game_connection()
        current = connection.install()
        try:
            if current is None or Path(folder).resolve() != current.root:
                connection.set_folder(folder)
        except (GameInstallError, OSError):
            pass
        self.source.setText("Local game · " + Path(self.game_root).name)
        self.source.setToolTip(self.game_root)
        self.change_source_button.setText("Change…")

    def change_source(self):
        folder = QFileDialog.getExistingDirectory(self, "Locate Stardew Valley", self.game_root)
        if folder:
            self.game_root = folder
            self.reload()

    def reload(self, *_):
        if self.closing:
            return
        self.playback_controller.pause()
        self.playback_controller.set_event(None)
        self._parsed_v2_event = None
        self._technique_tags = []
        self.techniques_bar.setVisible(False)
        self._scene_token += 1
        self._pending_scene = None
        if self.scene_worker is not None:
            self.scene_worker.requestInterruption()
        self.stage_panel.hide()
        if self.reference is not None:
            self.entries = [deepcopy(self.reference)]
            self.show_event(0)
            return
        self._catalog_token += 1
        self.bundle = None
        self.entries = []
        self.events.clear()
        self.event_title.setText("Choose an event to inspect its original scene.")
        for text in self.texts.values():
            text.clear()
        self.mapping.setText(f"{self.npc.currentText()} → {self.target_character.get('name') or 'your character'} · editable adaptation drafts")
        self._set_status("Reading original relationship events…")
        self._pending_catalog = (self._catalog_token, self.npc.currentData(), self.game_root, self.export_root)
        if self.worker is not None:
            self.worker.requestInterruption()
        else:
            self._start_catalog()
        self.update_summary()

    def _start_catalog(self):
        token, npc, preferred, exported = self._pending_catalog
        self._pending_catalog = None
        self.worker = _Read(token, lambda cancelled: _catalog(npc, preferred, exported, cancelled), self)
        self.worker.ready.connect(self.receive_catalog)
        self.worker.failed.connect(self.catalog_failed)
        self.worker.finished.connect(self.catalog_finished)
        self.worker.start()

    def receive_catalog(self, token, result):
        if self.closing or token != self._catalog_token or result is None:
            return
        self._remember_source(result["game_root"])
        self.bundle = result["bundle"]
        self.entries = self.bundle["events"]
        captions = [_event_caption(entry) for entry in self.entries]
        totals, seen = Counter(captions), Counter()
        with QSignalBlocker(self.events):
            self.events.clear()
            for entry, caption in zip(self.entries, captions):
                hearts = entry.get("hearts")
                threshold = f"{hearts:g} hearts" if isinstance(hearts, (int, float)) else "Relationship scene"
                category = CATEGORIES.get(entry.get("category"), "Relationship scene")
                seen[caption] += 1
                distinction = f" · Scene {seen[caption]}" if totals[caption] > 1 else ""
                optional = " · Optional" if entry.get("optional") else ""
                item = QListWidgetItem(f"{caption}{distinction}\n{category}{optional}")
                item.setData(Qt.ItemDataRole.UserRole, entry["key"])
                item.setToolTip(f"{threshold} · source event {entry.get('event_id', '')}")
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked if entry.get("optional") else Qt.CheckState.Checked)
                self.events.addItem(item)
        self._set_status("Original scenes stay as references. Imported drafts need adaptation review before export.")
        self.filter_events()
        self.update_summary()

    def catalog_failed(self, token, message):
        if self.closing or token != self._catalog_token:
            return
        self._set_status("Couldn’t read these events. " + message, "error")
        self.source.setText("Game source unavailable")
        self.change_source_button.setText("Locate game…")

    def catalog_finished(self):
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.deleteLater()
        if self.closing:
            self._finish_close()
        elif self._pending_catalog is not None:
            self._start_catalog()
        else:
            self.update_summary()

    def filter_events(self, *_):
        if self.reference is not None:
            return
        with QSignalBlocker(self.events):
            for index, entry in enumerate(self.entries):
                hidden = entry.get("category") == "appearance" and not self.show_appearances.isChecked()
                item = self.events.item(index)
                item.setHidden(hidden)
                if hidden:
                    item.setCheckState(Qt.CheckState.Unchecked)
        current = self.events.currentItem()
        if current is None or current.isHidden():
            first = next((i for i in range(self.events.count()) if not self.events.item(i).isHidden()), -1)
            self.events.setCurrentRow(first)
        self.update_summary()

    def select_shown(self, selected):
        with QSignalBlocker(self.events):
            for index in range(self.events.count()):
                item = self.events.item(index)
                if not item.isHidden():
                    item.setCheckState(Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked)
        self.update_summary()

    def selected_event_keys(self):
        return [
            self.events.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(self.events.count())
            if self.events.item(index).checkState() == Qt.CheckState.Checked
        ]

    def update_summary(self, *_):
        if self.reference is not None:
            self.summary.setText("Read-only original reference. Your adaptation and project are unchanged.")
            return
        count = len(self.selected_event_keys())
        initialize = self.mode.currentData() == "initialize"
        name = self.npc.currentText()
        self.use_button.setText(f"Load {name} template…" if initialize else "Import as Editable Adaptation (Add)")
        self.summary.setText(f"{count} {'scene' if count == 1 else 'scenes'} selected · editable drafts")
        enabled = bool(self.bundle and count)
        message = "Select the scenes you want to work with."
        if enabled and initialize:
            try:
                impact = preview_vanilla_initialization(self.target_character, self.bundle, self.selected_event_keys())
                counts = impact["replace_counts"]
                message = (
                    f"Replaces {_story_counts(counts)}. "
                    "Your character, artwork and daily life stay. You’ll review this before loading."
                )
                if impact["blocked"]:
                    enabled = False
                    issues = impact["issues"]
                    message = "Cannot replace this story: " + " ".join(issue["message"] for issue in issues[:2])
                    if len(issues) > 2:
                        message += f" {len(issues) - 2} more daily-life links need review."
                    message += " You can add scenes instead."
                    self.impact.setToolTip("\n\n".join(issue["message"] for issue in issues))
            except ValueError as exc:
                enabled = False
                message = str(exc)
        elif enabled:
            message = "Adds new scenes and their chapters to your current story. Existing writing stays."
        self.impact.setText(message)
        if enabled or not self.bundle or not count:
            self.impact.setToolTip("")
        self.use_button.setEnabled(enabled and self.worker is None and self.scene_worker is None and not self.closing)

    def refresh_event(self, *_):
        self.show_event(0 if self.reference is not None else self.events.currentRow())

    def show_event(self, index):
        if self.closing or not 0 <= index < len(self.entries):
            return
        self.playback_controller.pause()
        self.playback_controller.set_event(None)
        entry = self.entries[index]
        reference = entry.get("event", {}).get("story", {}).get("vanilla_source", entry)
        npc = (self.bundle or entry).get("npc", {})
        npc_name = npc.get("name", self.npc.currentText())
        hearts = entry.get("hearts")
        threshold = f"{hearts:g} hearts" if isinstance(hearts, (int, float)) else "No simple heart threshold"
        self.event_title.setText(f"{npc_name} · {_event_caption(entry)}")
        if self.reference is not None:
            self.mapping.setText(f"{npc_name} · original event {entry.get('event_id', '')}")

        # Parse v2 representation for Dissector technique annotations & live playback
        try:
            loc = str(entry.get("location") or "Town")
            ekey = str(entry.get("event_key") or entry.get("event_id") or "ev")
            raw_script = str(entry.get("script") or "")
            events_by_loc = {loc: {ekey: raw_script}}
            for related in reference.get("related_scripts", []):
                if isinstance(related, dict) and related.get("location") and related.get("event_key"):
                    events_by_loc.setdefault(str(related["location"]), {})[str(related["event_key"])] = str(related.get("script", ""))
            parsed_ev, parsed_assets = parse_vanilla_event_to_v2(
                loc, ekey, raw_script, events_by_loc=events_by_loc, target_npc=npc_name, include_branches=True,
            )
            self._parsed_v2_event = parsed_ev
            self._parsed_v2_assets = parsed_assets
            self._technique_tags = analyze_event_techniques(parsed_ev, parsed_assets)
        except Exception:
            self._parsed_v2_event = None
            self._parsed_v2_assets = EventAssetPack()
            self._technique_tags = []

        if self._technique_tags:
            self.techniques_label.setText("Techniques:  " + "  ·  ".join(self._technique_tags))
            self.techniques_bar.setVisible(True)
        else:
            self.techniques_bar.setVisible(False)

        transcript = _preview_transcript(entry.get("transcript", ""), self.farmer.currentData())
        self.texts["transcript"].setPlainText(
            transcript or "This source has no dialogue transcript. Inspect its original script and adaptation notes."
        )
        self.texts["conditions"].setPlainText(
            f"Location: {location_name(entry.get('location', '')) or 'Unspecified'}\nMinimum friendship: {threshold}\n"
            f"Suggested chapter phase: {entry.get('phase', 'any').replace('_', ' ').capitalize()}\n"
            "Chapter phase is planning guidance. The original key governs source access.\n\n"
            "Original condition key:\n" + entry.get("event_key", "")
        )
        warnings = entry.get("warnings", [])
        self.texts["warnings"].setPlainText(
            "\n\n".join(warnings) if warnings else "Review the adapted scene, source conditions, and character references before export."
        )
        asset = reference.get("asset") or entry.get("source", {}).get("asset", "")
        header = f"Source event: {entry.get('event_id', '')}\nAsset: {asset}\nCondition key: {entry.get('event_key', '')}"
        scripts = [header + "\n\n" + entry.get("script", "")]
        for related in reference.get("related_scripts", []):
            scripts.append(
                "Related source script\nAsset: " + related.get("asset", "")
                + "\nCondition key: " + related.get("event_key", "")
                + "\n\n" + related.get("script", "")
            )
        self.texts["script"].setPlainText("\n\n──────────\n\n".join(scripts))
        self._scene_token += 1
        self._pending_scene = (self._scene_token, deepcopy(entry), self.game_root, self.export_root, self.farmer.currentData())
        self._set_status("Loading original scene artwork…")
        self.stage_panel.hide()
        if self.scene_worker is not None:
            self.scene_worker.requestInterruption()
        else:
            self._start_scene()
        self.update_summary()

    def _start_scene(self):
        token, entry, preferred, exported, gender = self._pending_scene
        self._pending_scene = None
        self.scene_worker = _Read(token, lambda cancelled: _scenery(entry, preferred, exported, gender, cancelled), self)
        self.scene_worker.ready.connect(self.receive_scene)
        self.scene_worker.failed.connect(self.scene_failed)
        self.scene_worker.finished.connect(self.scene_finished)
        self.scene_worker.start()

    def receive_scene(self, token, result):
        if self.closing or token != self._scene_token or result is None:
            return
        self._remember_source(result["game_root"])
        assets, event = result["assets"], result["event"]
        actors = event.get("story", {}).get("actors", [])
        width, height = assets.get("map_size") or (0, 0)
        visible = [actor for actor in actors if 0 <= actor.get("x", -1) < width and 0 <= actor.get("y", -1) < height]
        self.canvas.set_studio_mode(False)
        self.canvas.load(visible, {"farmer": "Farmer"}, fit=bool(visible))
        self.canvas.set_scene_preview(
            background=_image(assets.get("background")),
            map_size=assets.get("map_size"),
            sprites={name: _image(pixels) for name, pixels in assets.get("sprites", {}).items()},
            location_label=assets.get("location_label") or event.get("location") or "Source scene",
            source_note=assets.get("source_note", ""),
            farmer_gender=self.farmer.currentData(),
            foreground=_image(assets.get("foreground")),
        )
        if not visible:
            self.canvas.fit_map()
        self.stage_panel.setVisible(assets.get("background") is not None)
        if assets.get("background") is None:
            self._set_status("The original script is available; map artwork for this scene is unavailable.", "warning")
        elif len(visible) < len(actors):
            self._set_status("Offstage actors are omitted from the map preview. Their original positions remain in the source script.", "warning")
        else:
            self._set_status(
                "Read-only original scene." if self.reference is not None else
                "Original scenes stay as references. Imported drafts need adaptation review before export."
            )

    def scene_failed(self, token, message):
        if not self.closing and token == self._scene_token:
            self._set_status("The original script is available; its map preview could not load. " + message, "warning")
            if self.reference is not None:
                self.source.setText("Game source unavailable")
                self.source.setToolTip("")
                self.change_source_button.setText("Locate game…")

    def scene_finished(self):
        worker, self.scene_worker = self.scene_worker, None
        if worker is not None:
            worker.deleteLater()
        if self.closing:
            self._finish_close()
        elif self._pending_scene is not None:
            self._start_scene()
        else:
            self.update_summary()

    def accept(self):
        if self.reference is not None or self.use_button is None or not self.use_button.isEnabled():
            return
        self.playback_controller.pause()
        try:
            if self.mode.currentData() == "initialize":
                impact = preview_vanilla_initialization(self.target_character, self.bundle, self.selected_event_keys())
                initialize_vanilla_story(self.target_character, self.bundle, self.selected_event_keys())
                if not self.confirm_initialization(impact):
                    return
            else:
                apply_vanilla_story(self.target_character, self.bundle, self.selected_event_keys())
        except ValueError as exc:
            self._set_status(str(exc), "error")
            return
        super().accept()

    def confirm_initialization(self, impact):
        old, new = impact["replace_counts"], impact["create_counts"]
        name = impact["npc"]["name"]
        warning = QMessageBox(self)
        warning.setIcon(QMessageBox.Icon.Warning)
        warning.setWindowTitle("Replace the current story?")
        warning.setText(f"Start this character’s story from {name}?")
        warning.setInformativeText(
            "Loading a template starts a connected story from the selected scenes. Mixing it with the current story could leave duplicate chapters and conflicting arcs.\n\n"
            f"Replace: {_story_counts(old)}\n"
            f"Load: {_story_counts(new, drafts=True)}\n\n"
            "Keep: character identity, artwork, dialogue, schedule, gifts, daily life and story brief.\n\n"
            "You can undo this change. Review the adapted drafts before export."
        )
        if impact["life_links"]:
            warning.setDetailedText("\n\n".join(impact["warnings"]))
        load = warning.addButton(f"Load {name} template", QMessageBox.ButtonRole.AcceptRole)
        load.setObjectName("primary")
        load.style().polish(load)
        cancel = warning.addButton(QMessageBox.StandardButton.Cancel)
        warning.setDefaultButton(cancel)
        warning.setEscapeButton(cancel)
        warning.exec()
        return warning.clickedButton() is load

    def reject(self):
        self.closing = True
        self.playback_controller.pause()
        self._pending_catalog = self._pending_scene = None
        if self.worker is not None or self.scene_worker is not None:
            for worker in (self.worker, self.scene_worker):
                if worker is not None:
                    worker.requestInterruption()
            self.buttons.setEnabled(False)
            self._set_status("Stopping local preview…")
        self._finish_close()

    def _finish_close(self):
        if self.closing and self.worker is None and self.scene_worker is None:
            super().reject()

    def closeEvent(self, event):
        self.playback_controller.pause()
        if self.worker is not None or self.scene_worker is not None:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)


class VanillaSourceDialog(VanillaStoryDialog):
    def __init__(self, reference, parent=None):
        super().__init__({}, parent, reference=reference)


class VanillaEventDissectorDialog(VanillaStoryDialog):
    """Heart Events Studio Dissector defaulting to non-destructive v2 adaptation import."""

    def __init__(self, character, parent=None):
        super().__init__(character, parent, mode="append")
