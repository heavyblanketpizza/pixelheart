"""Step 1 — When & Where: calm, centered setup for Heart Events Studio.

Gives writers a spacious single-column farmhouse cream screen (max width 780px)
with three clear parts:
1. Where this event happens — title/heart/category summary, starting place
   preview with "Choose place...", and an unobtrusive scene list when an event
   spans multiple scenes.
2. When it plays — embeds TriggerPopover cleanly without modal chrome or nested
   scrollbars, preserving 100% lossless round-trip across all 23 canonical
   Stardew 1.6 preconditions and live Trigger Sanity Checks.
3. Story notes (optional) — collapsed by default so writers only open it when
   jotting down Premise, Conflict, and Outcome (shared with the AI Designer).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import EventAssetPack, resolve_event_asset_path
from meetcute_core.locations import location_name
from meetcute_core.scene_preview import load_scene_map
from meetcute_core.story import EventTrigger, SceneCut, StoryEvent, StoryNotes
from meetcute_core.tmx_preview import TmxPreviewError, render_tmx_preview
from ..skin import COLORS, ui_font
from ..theme import heart_icon
from ..widgets import button, card, label
from .icons import event_icon, event_icon_pixmap
from .trigger_popover import TriggerPopover


_CATEGORY_LABELS: dict[str, str] = {
    "heart": "Heart event",
    "intro": "Introduction event",
    "romance": "Romance milestone",
    "marriage": "Marriage event",
    "friendship": "Friendship event",
    "festival": "Festival event",
    "special": "Special event",
}

_LIGHTING_LABELS: dict[str, str] = {
    "natural": "Natural time",
    "unlit_bright": "Full bright",
    "custom": "Custom tint",
}

_MUSIC_LABELS: dict[str, str] = {
    "continue": "Keep current music",
    "none": "Silence",
    "sweet": "Warm & tender",
    "sadpiano": "Quiet piano",
    "distantBanjo": "Cozy banjo",
    "jaunty": "Playful & upbeat",
    "shimmeringBastion": "Mysterious",
    "nightTime": "Evening crickets",
    "CloudCountry": "Dreamy",
    "AbigailFlute": "Soft flute",
    "starlight": "Starlight",
    "honkytonk": "Saloon lively",
    "rain": "Rain ambiance",
}


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


def _heart_badge_text(hearts: int | None) -> str:
    if hearts is None:
        return "Any hearts"
    return "1 heart" if hearts == 1 else f"{hearts} hearts"


def _scene_place_label(scene: SceneCut, assets: EventAssetPack, world: dict[str, Any]) -> tuple[str, str]:
    """Return ``(friendly_place_name, kind_subtitle)`` with zero technical jargon."""
    ref = scene.map_ref
    if ref.kind == "cutscene_map":
        cm = assets.get_cutscene_map(ref.target_id)
        if cm is not None:
            env = "Outdoor private set" if cm.is_outdoors else "Indoor private set"
            dims = f"{cm.width}×{cm.height}"
            return (cm.name or cm.slug or "Private set", f"{env} · {dims}")
        return (ref.target_id or "Private set", "Private cutscene set")
    if ref.kind == "world_location":
        for loc in world.get("locations", []):
            if isinstance(loc, dict) and str(loc.get("internal_name") or "") == ref.target_id:
                return (str(loc.get("name") or ref.target_id), "Custom place")
        return (ref.target_id or "Custom place", "Custom place")
    return (location_name(ref.target_id) or ref.target_id or "Pelican Town", "Valley place")


def _pil_to_pixmap(image) -> QPixmap:
    if image is None:
        return QPixmap()
    rgba = image.convert("RGBA")
    raw = rgba.tobytes("raw", "RGBA")
    qimg = QImage(raw, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(qimg)


def _padded_event_icon(name: str, size: int = 14, pad_right: int = 5) -> QIcon:
    pix = event_icon_pixmap(name, size)
    if pix.isNull():
        return event_icon(name, size)
    dpr = max(1.0, float(pix.devicePixelRatio()))
    canvas = QPixmap(int((size + pad_right) * dpr), int(size * dpr))
    canvas.setDevicePixelRatio(dpr)
    canvas.fill(Qt.GlobalColor.transparent)
    p = QPainter(canvas)
    p.drawPixmap(0, 0, pix)
    p.end()
    return QIcon(canvas)


class _PlaceThumbnail(QWidget):
    """Cozy 96×68 place preview tile (renders real private set preview or warm map emblem)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(96, 68)
        self.setAccessibleName("Starting place preview")
        self._pixmap = QPixmap()
        self._caption = ""
        self._kind = "vanilla"

    def set_place(self, caption: str, *, kind: str = "vanilla", pixmap: QPixmap | None = None) -> None:
        self._caption = caption
        self._kind = kind
        self._pixmap = pixmap if (pixmap is not None and not pixmap.isNull()) else QPixmap()
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        rect = self.rect()

        if not self._pixmap.isNull():
            painter.fillRect(rect, QColor(COLORS["stage_dark"]))
            scaled = self._pixmap.scaled(
                rect.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.FastTransformation,
            )
            sx = max(0, (scaled.width() - rect.width()) // 2)
            sy = max(0, (scaled.height() - rect.height()) // 2)
            painter.drawPixmap(rect, scaled, scaled.rect().adjusted(sx, sy, -sx, -sy))
        else:
            bg = COLORS["success_soft"] if self._kind == "vanilla" else COLORS["gold_soft"]
            painter.fillRect(rect, QColor(bg))
            # Soft subtle horizon band
            painter.fillRect(rect.left(), rect.bottom() - 24, rect.width(), 24, QColor(COLORS["highlight"]))
            icon_name = "palette" if self._kind == "cutscene_map" else ("prop" if self._kind == "world_location" else "scene")
            pix = event_icon_pixmap(icon_name, 28, dpr=max(1.0, float(self.devicePixelRatioF())))
            px = rect.center().x() - 14
            py = rect.top() + 14
            painter.drawPixmap(px, py, pix)

            painter.setFont(ui_font(10, semibold=True))
            painter.setPen(QColor(COLORS["muted"]))
            elided = painter.fontMetrics().elidedText(
                self._caption or "Valley",
                Qt.TextElideMode.ElideRight,
                rect.width() - 12,
            )
            painter.drawText(
                rect.adjusted(6, rect.height() - 22, -6, -3),
                Qt.AlignmentFlag.AlignCenter,
                elided,
            )

        painter.setPen(QPen(QColor(COLORS["cedar_button"]), 1))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.end()


class WhenWhereStep(QWidget):
    """Step 1 of Heart Events Studio: Where this event happens, When it plays, and Story notes."""

    choosePlaceRequested = Signal(int)
    buildCutsceneSetRequested = Signal()
    fixPlaceholderSetRequested = Signal(str)
    addSceneRequested = Signal()
    removeSceneRequested = Signal(int)
    triggerUpdated = Signal(object, str, str)
    notesUpdated = Signal(object)
    askAiNotesRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("whenWhereStep")
        self.setAccessibleName("Step 1: When and where this heart event plays")
        self._loading = False
        self._event: StoryEvent | None = None
        self._assets: EventAssetPack = EventAssetPack()
        self._world: dict[str, Any] = {}
        self._notes_base: StoryNotes = StoryNotes()
        self._starting_placeholder_id: str = ""
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(f"QScrollArea {{ background: {COLORS['page']}; border: none; }}")

        viewport_host = QWidget()
        viewport_host.setObjectName("whenWhereViewport")
        viewport_host.setStyleSheet(f"QWidget#whenWhereViewport {{ background: {COLORS['page']}; }}")
        shell = QHBoxLayout(viewport_host)
        shell.setContentsMargins(12, 8, 12, 16)
        shell.setSpacing(0)
        shell.addItem(QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))

        self.column = QWidget()
        self.column.setMinimumWidth(0)
        self.column.setMaximumWidth(780)
        self.column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        col_lay = QVBoxLayout(self.column)
        col_lay.setContentsMargins(0, 0, 0, 0)
        col_lay.setSpacing(9)

        self._build_where_card(col_lay)
        self._build_when_card(col_lay)
        self._build_notes_card(col_lay)
        col_lay.addStretch()

        shell.addWidget(self.column, 1)
        shell.addItem(QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))
        self.scroll.setWidget(viewport_host)
        outer.addWidget(self.scroll, 1)

    def _build_where_card(self, parent_lay: QVBoxLayout) -> None:
        where_card, wl = card()
        wl.setContentsMargins(12, 9, 12, 9)
        wl.setSpacing(7)

        # Kept for studio_page title sync without repeating the top-bar title in Card 1
        self.event_title_label = label("New event", "statusHeading")
        self.event_title_label.setParent(self)
        self.event_title_label.setVisible(False)

        # Compact header row: title + heart chip + category badge inline (keeps Trigger check above fold!)
        head_row = QHBoxLayout()
        head_row.setContentsMargins(0, 0, 0, 0)
        head_row.setSpacing(6)
        where_heading = label("Where this event happens", "sectionTitle")
        where_heading.setMinimumWidth(0)
        head_row.addWidget(where_heading, 1)

        heart_chip = QFrame()
        heart_chip.setObjectName("whereMetaChip")
        heart_chip.setStyleSheet(
            f"QFrame#whereMetaChip {{ background: {COLORS['highlight']}; border: 1px solid {COLORS['rule']}; border-radius: 11px; }}"
        )
        hcl = QHBoxLayout(heart_chip)
        hcl.setContentsMargins(7, 2, 8, 2)
        hcl.setSpacing(4)
        self.heart_icon_lbl = QLabel()
        self.heart_icon_lbl.setFixedSize(13, 13)
        self.heart_icon_lbl.setPixmap(heart_icon(13).pixmap(13, 13))
        hcl.addWidget(self.heart_icon_lbl)
        self.heart_summary_label = label("2 hearts", "fieldLabel")
        self.heart_summary_label.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {COLORS['text']};")
        hcl.addWidget(self.heart_summary_label)
        head_row.addWidget(heart_chip)

        self.category_badge = label("Heart event", "badge")
        head_row.addWidget(self.category_badge)
        wl.addLayout(head_row)

        wl.addWidget(label("Pick the starting place or build a private cutscene set.", "hint", True))

        # Starting place box — actions sit cleanly beneath place metadata so neither clips even at 600px!
        place_panel = QFrame()
        place_panel.setObjectName("startingPlacePanel")
        place_panel.setStyleSheet(
            f"QFrame#startingPlacePanel {{ border-image: none; background: {COLORS['highlight']}; "
            f"border: 1px solid {COLORS['rule']}; border-radius: 6px; }}"
        )
        pl = QHBoxLayout(place_panel)
        pl.setContentsMargins(9, 8, 9, 8)
        pl.setSpacing(10)

        self.place_thumb = _PlaceThumbnail()
        pl.addWidget(self.place_thumb, 0, Qt.AlignmentFlag.AlignTop)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(3)
        info_col.addWidget(label("STARTING PLACE", "eyebrow"))
        self.place_name_label = label("Pelican Town", "sceneLocation", True)
        self.place_name_label.setMinimumWidth(0)
        info_col.addWidget(self.place_name_label)
        self.place_meta_label = label("Valley place", "muted", True)
        self.place_meta_label.setMinimumWidth(0)
        info_col.addWidget(self.place_meta_label)

        place_btn_css = (
            f"QPushButton {{ border-image: none; background: {COLORS['paper']}; "
            f"border: 1px solid {COLORS['cedar_button']}; border-radius: 5px; "
            f"padding: 3px 9px; min-height: 24px; min-width: 0px; "
            f"font-size: 11px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QPushButton:hover {{ border-image: none; background: {COLORS['hover']}; border-color: {COLORS['cedar_dark']}; }}"
            f"QPushButton:pressed {{ border-image: none; background: {COLORS['pressed']}; }}"
        )
        place_btns = QHBoxLayout()
        place_btns.setContentsMargins(0, 3, 0, 0)
        place_btns.setSpacing(6)
        self.choose_place_btn = button("Choose place…", lambda: self.choosePlaceRequested.emit(0))
        self.choose_place_btn.setStyleSheet(place_btn_css)
        self.choose_place_btn.setIcon(_padded_event_icon("scene", 13, pad_right=4))
        self.choose_place_btn.setIconSize(QSize(17, 13))
        self.choose_place_btn.setAccessibleName("Choose starting place for this event")
        place_btns.addWidget(self.choose_place_btn)

        self.build_set_btn = button("Build private set…", self.buildCutsceneSetRequested.emit, "quiet")
        self.build_set_btn.setStyleSheet(place_btn_css)
        self.build_set_btn.setIcon(_padded_event_icon("palette", 13, pad_right=4))
        self.build_set_btn.setIconSize(QSize(17, 13))
        self.build_set_btn.setAccessibleName("Build a private cutscene set for this event")
        self.build_set_btn.setToolTip("Design a private indoor or outdoor cutscene set just for this story")
        place_btns.addWidget(self.build_set_btn)
        place_btns.addStretch(1)
        info_col.addLayout(place_btns)

        pl.addLayout(info_col, 1)
        wl.addWidget(place_panel)

        # Warm amber placeholder notice when Scene 1 uses an unbuilt AI private set
        self.starting_placeholder_banner = QFrame()
        self.starting_placeholder_banner.setObjectName("startingSetPlaceholderBanner")
        self.starting_placeholder_banner.setStyleSheet(
            f"QFrame#startingSetPlaceholderBanner {{ background: {COLORS['warning_soft']}; "
            f"border: 1px solid {COLORS['warning_rule']}; border-radius: 6px; }}"
        )
        spb_lay = QHBoxLayout(self.starting_placeholder_banner)
        spb_lay.setContentsMargins(10, 6, 10, 6)
        spb_lay.setSpacing(8)
        spb_icon = QLabel()
        spb_icon.setFixedSize(14, 14)
        spb_icon.setPixmap(event_icon_pixmap("warning", 14, tone="warning"))
        spb_lay.addWidget(spb_icon)
        self.starting_placeholder_label = label("Private set needs tiles.", "fieldLabel", True)
        self.starting_placeholder_label.setStyleSheet(f"color: {COLORS['warning']}; font-size: 12px; font-weight: 600;")
        spb_lay.addWidget(self.starting_placeholder_label, 1)
        self.starting_placeholder_btn = button("Build set…", self._on_fix_starting_placeholder)
        self.starting_placeholder_btn.setAccessibleName("Build placeholder private set")
        spb_lay.addWidget(self.starting_placeholder_btn)
        self.starting_placeholder_banner.setVisible(False)
        wl.addWidget(self.starting_placeholder_banner)

        # Multi-scene list (strictly hidden when single-scene so zero clutter!)
        self.scenes_list_host = QWidget()
        sl_outer = QVBoxLayout(self.scenes_list_host)
        sl_outer.setContentsMargins(0, 2, 0, 0)
        sl_outer.setSpacing(6)
        sl_outer.addWidget(label("SCENES IN THIS EVENT", "eyebrow"))
        self.scenes_list_layout = QVBoxLayout()
        self.scenes_list_layout.setContentsMargins(0, 0, 0, 0)
        self.scenes_list_layout.setSpacing(6)
        sl_outer.addLayout(self.scenes_list_layout)
        self.scenes_list_host.setVisible(False)
        wl.addWidget(self.scenes_list_host)

        # Quiet bottom action row
        scene_actions = QHBoxLayout()
        scene_actions.setContentsMargins(0, 0, 0, 0)
        scene_actions.setSpacing(8)
        self.add_scene_btn = button("+ Add another scene", self.addSceneRequested.emit, "quiet")
        self.add_scene_btn.setAccessibleName("Add another scene to this event")
        scene_actions.addWidget(self.add_scene_btn)
        scene_actions.addStretch()
        wl.addLayout(scene_actions)

        parent_lay.addWidget(where_card)

    def _build_when_card(self, parent_lay: QVBoxLayout) -> None:
        when_card, cl = card()
        cl.setContentsMargins(12, 9, 12, 9)
        cl.setSpacing(6)
        cl.addWidget(label("When it plays", "sectionTitle"))

        self.trigger_editor = TriggerPopover(embedded=True, hide_entry_location=True)
        self.trigger_editor.set_more_expanded(False)
        self.trigger_editor.triggerChanged.connect(self._on_trigger_changed)
        cl.addWidget(self.trigger_editor)

        parent_lay.addWidget(when_card)

    def _build_notes_card(self, parent_lay: QVBoxLayout) -> None:
        notes_frame = QFrame()
        notes_frame.setObjectName("card")
        nl = QVBoxLayout(notes_frame)
        nl.setContentsMargins(12, 8, 12, 8)
        nl.setSpacing(6)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        self.notes_toggle_btn = QToolButton()
        self.notes_toggle_btn.setText("▸ Story notes (optional)")
        self.notes_toggle_btn.setCheckable(True)
        self.notes_toggle_btn.setChecked(False)
        self.notes_toggle_btn.setObjectName("notesToggle")
        self.notes_toggle_btn.setAccessibleName("Toggle optional story notes")
        self.notes_toggle_btn.setStyleSheet(
            f"QToolButton#notesToggle {{ border-image: none; background: transparent; border: none; "
            f"padding: 2px 4px; min-height: 22px; font-weight: 600; color: {COLORS['text']}; }}"
            f"QToolButton#notesToggle:hover {{ color: {COLORS['cedar_dark']}; }}"
        )
        self.notes_toggle_btn.toggled.connect(self._on_notes_toggled)
        head.addWidget(self.notes_toggle_btn)

        self.notes_hint_lbl = label("Shared with the AI Designer", "muted")
        head.addWidget(self.notes_hint_lbl, 1)
        nl.addLayout(head)

        self.notes_body = QWidget()
        self.notes_body.setVisible(False)
        nbl = QVBoxLayout(self.notes_body)
        nbl.setContentsMargins(2, 4, 2, 4)
        nbl.setSpacing(8)

        for attr, title, placeholder in (
            ("premise_edit", "Premise", "What brings your character and the farmer together here?"),
            ("conflict_edit", "Conflict", "What emotional shift, question, or surprise shapes this moment?"),
            ("outcome_edit", "Outcome", "How does their relationship feel different afterward?"),
        ):
            nbl.addWidget(label(title, "fieldLabel"))
            edit = QPlainTextEdit()
            edit.setMinimumHeight(64)
            edit.setMaximumHeight(104)
            edit.setPlaceholderText(placeholder)
            edit.setAccessibleName(f"Story notes: {title}")
            edit.textChanged.connect(self._on_notes_changed)
            setattr(self, attr, edit)
            nbl.addWidget(edit)

        ai_row = QHBoxLayout()
        ai_row.setContentsMargins(0, 2, 0, 0)
        ai_row.addStretch(1)
        self.ask_ai_notes_btn = button("Draft scene from notes", self.askAiNotesRequested.emit, "quiet")
        self.ask_ai_notes_btn.setIcon(_padded_event_icon("sparkle", 13, pad_right=4))
        self.ask_ai_notes_btn.setIconSize(QSize(17, 13))
        self.ask_ai_notes_btn.setAccessibleName("Ask AI Designer to draft this scene from your story notes")
        ai_row.addWidget(self.ask_ai_notes_btn)
        nbl.addLayout(ai_row)

        nl.addWidget(self.notes_body)
        parent_lay.addWidget(notes_frame)

    def load_event(
        self,
        event: StoryEvent,
        assets: EventAssetPack,
        *,
        character: dict[str, Any] | None = None,
        project_document: dict[str, Any] | None = None,
        project_file: Path | str | None = None,
        game_root: Path | str | None = None,
    ) -> None:
        """Populate Step 1 from ``event`` and ``assets`` without emitting mutation signals."""
        self._loading = True
        try:
            self._event = event
            self._assets = assets or EventAssetPack()
            doc = project_document if isinstance(project_document, dict) else {}
            char = character if isinstance(character, dict) else doc.get("character", {})
            world = doc.get("world", {}) if isinstance(doc.get("world"), dict) else {}
            self._world = world
            proj_events = char.get("events", []) if isinstance(char, dict) and isinstance(char.get("events"), list) else []

            self.event_title_label.setText(event.name or "Untitled event")
            self.heart_summary_label.setText(_heart_badge_text(event.hearts))
            self.category_badge.setText(_CATEGORY_LABELS.get(event.category, "Heart event"))

            project_root = Path(project_file).parent if project_file else None
            game_dir = Path(game_root) if game_root else None
            self._project_doc = doc
            self._project_file = Path(project_file) if project_file else None
            self._refresh_places_ui(event, project_root=project_root, game_dir=game_dir)

            first_scene = event.scenes[0] if event.scenes else None
            is_cutscene_map = bool(first_scene is not None and first_scene.map_ref.kind == "cutscene_map")
            if first_scene is not None:
                start_place_name, _ = _scene_place_label(first_scene, self._assets, self._world)
                start_loc_id = None if is_cutscene_map else first_scene.map_ref.target_id
            else:
                start_loc_id = event.trigger_location
                start_place_name = location_name(event.trigger_location) or event.trigger_location or "Pelican Town"

            self.trigger_editor.load_trigger(
                event.trigger,
                location=event.trigger_location,
                slug=event.game_event_slug,
                character=char if isinstance(char, dict) else {},
                world=world,
                project_events=proj_events,
                starting_location=start_loc_id,
                starting_place_name=start_place_name,
                is_cutscene_map=is_cutscene_map,
            )

            self._notes_base = event.notes
            with (
                QSignalBlocker(self.premise_edit),
                QSignalBlocker(self.conflict_edit),
                QSignalBlocker(self.outcome_edit),
            ):
                self.premise_edit.setPlainText(event.notes.premise)
                self.conflict_edit.setPlainText(event.notes.conflict)
                self.outcome_edit.setPlainText(event.notes.outcome)
        finally:
            self._loading = False

    def current_trigger(self) -> EventTrigger:
        """Return the current canonical ``EventTrigger`` built from the embedded editor."""
        return self.trigger_editor.build_trigger()

    def trigger_location(self) -> str:
        """Return the active trigger entry location ID."""
        return self.trigger_editor.trigger_location()

    def event_slug(self) -> str:
        """Return the active optional event ID slug."""
        return self.trigger_editor.event_slug()

    def current_notes(self) -> StoryNotes:
        """Return current ``StoryNotes``, preserving untouched description & aftermath fields."""
        return StoryNotes(
            premise=self.premise_edit.toPlainText(),
            conflict=self.conflict_edit.toPlainText(),
            outcome=self.outcome_edit.toPlainText(),
            description=self._notes_base.description,
            aftermath_notes=self._notes_base.aftermath_notes,
        )

    def _try_render_place_pixmap(
        self,
        scene: SceneCut,
        *,
        project_root: Path | None,
        game_dir: Path | None,
    ) -> QPixmap | None:
        if scene.map_ref.kind == "cutscene_map" and project_root is not None:
            cm = self._assets.get_cutscene_map(scene.map_ref.target_id)
            if cm is not None and cm.tmx_ref:
                tmx_path = resolve_event_asset_path(cm.tmx_ref, project_root)
                if tmx_path is not None and tmx_path.is_file():
                    try:
                        preview = render_tmx_preview(tmx_path, game_dir=game_dir, max_size=240)
                        composed = preview.image.copy()
                        composed.alpha_composite(preview.foreground)
                        return _pil_to_pixmap(composed)
                    except (TmxPreviewError, OSError, ValueError):
                        return None
            return None
        doc = getattr(self, "_project_doc", None)
        pfile = getattr(self, "_project_file", None)
        if doc and (scene.map_ref.kind == "world_location" or game_dir is not None):
            try:
                res = load_scene_map(
                    doc,
                    pfile,
                    scene.map_ref.target_id,
                    game_root=game_dir,
                    max_map_size=320,
                    season=scene.map_ref.season_override or "spring",
                )
                img = res.get("image")
                if img is not None:
                    composed = img.copy().convert("RGBA")
                    fg = res.get("foreground")
                    if fg is not None and fg.size == composed.size:
                        composed.alpha_composite(fg.convert("RGBA"))
                    return _pil_to_pixmap(composed)
            except (OSError, ValueError):
                return None
        return None

    def _refresh_places_ui(
        self,
        event: StoryEvent,
        *,
        project_root: Path | None = None,
        game_dir: Path | None = None,
    ) -> None:
        scenes = event.scenes
        self._starting_placeholder_id = ""
        if scenes:
            first = scenes[0]
            place_name, kind_sub = _scene_place_label(first, self._assets, self._world)
            music_label = _MUSIC_LABELS.get(first.music, first.music or "Keep current music")
            light_label = _LIGHTING_LABELS.get(first.ambient_mood.lighting_mode, "Natural time")
            self.place_name_label.setText(place_name)
            self.place_meta_label.setText(f"{kind_sub} · {light_label} · Music: {music_label}")
            pix = self._try_render_place_pixmap(first, project_root=project_root, game_dir=game_dir)
            self.place_thumb.set_place(place_name, kind=first.map_ref.kind, pixmap=pix)
            if first.map_ref.kind == "cutscene_map":
                cm0 = self._assets.get_cutscene_map(first.map_ref.target_id)
                if cm0 is not None and cm0.placeholder:
                    self._starting_placeholder_id = cm0.id
                    self.starting_placeholder_label.setText(
                        f'Private set "{cm0.name or cm0.slug}" needs tiles.'
                    )
        else:
            fallback = location_name(event.trigger_location) or event.trigger_location or "Pelican Town"
            self.place_name_label.setText(fallback)
            self.place_meta_label.setText("Valley place")
            self.place_thumb.set_place(fallback, kind="vanilla")

        self.starting_placeholder_banner.setVisible(bool(self._starting_placeholder_id))

        _clear_layout(self.scenes_list_layout)
        multi = len(scenes) > 1
        self.scenes_list_host.setVisible(multi)
        if not multi:
            return

        for idx, sc in enumerate(scenes):
            place_name, kind_sub = _scene_place_label(sc, self._assets, self._world)
            row_frame = QFrame()
            row_frame.setObjectName("sceneSummaryRow")
            row_frame.setStyleSheet(
                f"QFrame#sceneSummaryRow {{ border-image: none; background: {COLORS['paper']}; "
                f"border: 1px solid {COLORS['rule']}; border-radius: 5px; }}"
            )
            rl = QHBoxLayout(row_frame)
            rl.setContentsMargins(10, 7, 10, 7)
            rl.setSpacing(8)

            icon_lbl = QLabel()
            icon_lbl.setFixedSize(16, 16)
            icon_lbl.setPixmap(event_icon_pixmap("scene", 16))
            rl.addWidget(icon_lbl)

            display_title = f"Scene {idx + 1} · {place_name}"
            if sc.name and sc.name.casefold() != place_name.casefold() and sc.name != "Opening scene":
                display_title = f"Scene {idx + 1} · {sc.name} ({place_name})"
            text_col = QVBoxLayout()
            text_col.setContentsMargins(0, 0, 0, 0)
            text_col.setSpacing(1)
            title_lbl = label(display_title, "fieldLabel", True)
            title_lbl.setMinimumWidth(0)
            text_col.addWidget(title_lbl)
            sub_lbl = label(kind_sub, "muted", True)
            sub_lbl.setMinimumWidth(0)
            text_col.addWidget(sub_lbl)
            rl.addLayout(text_col, 1)

            if sc.map_ref.kind == "cutscene_map":
                cm = self._assets.get_cutscene_map(sc.map_ref.target_id)
                if cm is not None and cm.placeholder:
                    build_btn = button(
                        "Build set…",
                        lambda _=False, cid=cm.id: self.fixPlaceholderSetRequested.emit(cid),
                    )
                    build_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                    build_btn.setAccessibleName(f"Build placeholder private set {cm.name or cm.slug}")
                    build_btn.setStyleSheet(
                        f"QPushButton {{ border-image: none; background: {COLORS['warning_soft']}; "
                        f"border: 1px solid {COLORS['warning_rule']}; border-radius: 5px; "
                        f"padding: 2px 8px; min-height: 22px; min-width: 0px; "
                        f"font-size: 11px; font-weight: 600; color: {COLORS['warning']}; }}"
                        f"QPushButton:hover {{ background: {COLORS['gold_soft']}; border-color: {COLORS['cedar_dark']}; }}"
                    )
                    rl.addWidget(build_btn)

            edit_btn = button("Change place…", lambda _=False, i=idx: self.choosePlaceRequested.emit(i), "quiet")
            edit_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            edit_btn.setAccessibleName(f"Change scene {idx + 1} place")
            rl.addWidget(edit_btn)

            if idx > 0:
                rm_btn = button("Remove", lambda _=False, i=idx: self.removeSceneRequested.emit(i), "quiet")
                rm_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                rm_btn.setAccessibleName(f"Remove scene {idx + 1}")
                rl.addWidget(rm_btn)

            self.scenes_list_layout.addWidget(row_frame)

    def _on_fix_starting_placeholder(self) -> None:
        if self._starting_placeholder_id:
            self.fixPlaceholderSetRequested.emit(self._starting_placeholder_id)

    def _on_notes_toggled(self, expanded: bool) -> None:
        self.notes_toggle_btn.setText(("▾ " if expanded else "▸ ") + "Story notes (optional)")
        self.notes_body.setVisible(expanded)

    def _on_trigger_changed(self, trigger: EventTrigger, location: str, slug: str) -> None:
        if self._loading:
            return
        self.triggerUpdated.emit(trigger, location, slug)

    def _on_notes_changed(self) -> None:
        if self._loading:
            return
        self.notesUpdated.emit(self.current_notes())
