"""Visual Animations & Special Sprites Library dialog for Daily & Festival routines."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
import re
import uuid

from PIL import Image
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from meetcute_core.event_assets import (
    AnimationClip,
    EventAssetPack,
    EventOutfit,
    FrameStep,
    TempActorSheet,
)
from meetcute_core.routine import ACTIVE_FESTIVAL_BY_ID, RoutinePack
from .sprite_preview import AnimatedSpritePreview
from ..schedule_time import install_wheel_guard
from ..skin import COLORS
from ..widgets import button, label


def _slug(text: str, fallback: str = "custom") -> str:
    s = re.sub(r"[^A-Za-z0-9_]+", "_", (text or "").strip()).strip("_")
    return s[:40] or fallback


def _set_tone(widget: QWidget, tone: str) -> None:
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class RoutineAssetsDialog(QDialog):
    """Unified visual manager for routine AnimationClips, festival EventOutfits, and TempActorSheets."""

    assetsUpdated = Signal(object)            # EventAssetPack
    openSpritesRequested = Signal(int, str)   # (frame_index, outfit)

    def __init__(
        self,
        *,
        pack: RoutinePack,
        assets: EventAssetPack,
        sprite_image: Image.Image | None = None,
        sprite_path: Path | None = None,
        project_root: Path | None = None,
        game_root: Path | None = None,
        outfit_frame_counts: Mapping[str, int] | None = None,
        npc_slug: str = "npc",
        edit_clip_callback: Callable[[AnimationClip | None], AnimationClip | None] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._pack = pack
        self._assets = assets
        self._sprite_image = sprite_image
        self._sprite_path = sprite_path
        self._project_root = project_root
        self._game_root = game_root
        self._outfit_frame_counts = dict(outfit_frame_counts or {})
        self._npc_slug = npc_slug or "npc"
        self._edit_clip_callback = edit_clip_callback

        self.setWindowTitle("Animations & Special Sprites — Daily & Festival Library")
        self.setMinimumSize(720, 520)
        self.resize(840, 600)
        self.setAccessibleName("Animations and special sprites library")

        self._build_ui()
        self._refresh_all()

    def assets(self) -> EventAssetPack:
        return self._assets

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        title_col.addWidget(label("Animations & Special Sprites", "sectionTitle"))
        title_col.addWidget(
            label(
                "Manage reusable schedule animations (Data/animationDescriptions), festival costumes (changeSprite), and festival props/creatures (addTemporaryActor).",
                "muted",
                True,
            )
        )
        head.addLayout(title_col, 1)
        paint_btn = button("Open Sprite Studio…", lambda: self.openSpritesRequested.emit(16, "default"), "quiet")
        head.addWidget(paint_btn)
        root.addLayout(head)

        # Outfit frame budget summary strip
        if self._outfit_frame_counts:
            budget_bar = QFrame()
            budget_bar.setObjectName("statTile")
            bl = QHBoxLayout(budget_bar)
            bl.setContentsMargins(10, 6, 10, 6)
            bl.setSpacing(8)
            bl.addWidget(label("Loaded Sprite Sheets:", "fieldLabel"))
            for sheet_name, count in sorted(self._outfit_frame_counts.items()):
                pill = label(f"{sheet_name.title()}: {count} frames (0–{max(0, count - 1)})", "badge")
                bl.addWidget(pill)
            bl.addStretch(1)
            root.addWidget(budget_bar)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        # Tab 1: Animation Clips
        clips_tab = QWidget()
        cl = QVBoxLayout(clips_tab)
        cl.setContentsMargins(6, 8, 6, 6)
        cl.setSpacing(8)
        c_bar = QHBoxLayout()
        c_bar.addWidget(label("Reusable animations shared across Daily stops, Conditional rules, and Festivals.", "muted", True), 1)
        self.new_clip_btn = button("+ New Animation…", self._create_new_clip, "primary")
        c_bar.addWidget(self.new_clip_btn)
        cl.addLayout(c_bar)

        self.clips_scroll = QScrollArea()
        self.clips_scroll.setWidgetResizable(True)
        self.clips_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.clips_host = QWidget()
        self.clips_layout = QVBoxLayout(self.clips_host)
        self.clips_layout.setContentsMargins(2, 2, 4, 2)
        self.clips_layout.setSpacing(8)
        self.clips_scroll.setWidget(self.clips_host)
        cl.addWidget(self.clips_scroll, 1)
        self.tabs.addTab(clips_tab, "Animations (0)")

        # Tab 2: Special Costumes / Event Outfits (`changeSprite`)
        outfits_tab = QWidget()
        ol = QVBoxLayout(outfits_tab)
        ol.setContentsMargins(6, 8, 6, 6)
        ol.setSpacing(8)
        o_bar = QHBoxLayout()
        o_bar.addWidget(
            label(
                "Special scene costumes (Characters/<NPC>_<suffix>) selectable via 'Festival costume' (changeSprite) in Festivals.",
                "muted",
                True,
            ),
            1,
        )
        self.new_outfit_btn = button("+ Register Costume", self._create_outfit, "primary")
        o_bar.addWidget(self.new_outfit_btn)
        ol.addLayout(o_bar)

        self.outfits_scroll = QScrollArea()
        self.outfits_scroll.setWidgetResizable(True)
        self.outfits_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.outfits_host = QWidget()
        self.outfits_layout = QVBoxLayout(self.outfits_host)
        self.outfits_layout.setContentsMargins(2, 2, 4, 2)
        self.outfits_layout.setSpacing(6)
        self.outfits_scroll.setWidget(self.outfits_host)
        ol.addWidget(self.outfits_scroll, 1)
        self.tabs.addTab(outfits_tab, "Festival Costumes (0)")

        # Tab 3: Temporary Actors / Festival Props (`addTemporaryActor`)
        props_tab = QWidget()
        pl = QVBoxLayout(props_tab)
        pl.setContentsMargins(6, 8, 6, 6)
        pl.setSpacing(8)
        p_bar = QHBoxLayout()
        p_bar.addWidget(
            label(
                "Custom-sized props, animals, or cameos spawned into festival scenes via addTemporaryActor.",
                "muted",
                True,
            ),
            1,
        )
        self.new_temp_btn = button("+ Register Festival Prop / Creature", self._create_temp_actor, "primary")
        p_bar.addWidget(self.new_temp_btn)
        pl.addLayout(p_bar)

        self.temps_scroll = QScrollArea()
        self.temps_scroll.setWidgetResizable(True)
        self.temps_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.temps_host = QWidget()
        self.temps_layout = QVBoxLayout(self.temps_host)
        self.temps_layout.setContentsMargins(2, 2, 4, 2)
        self.temps_layout.setSpacing(6)
        self.temps_scroll.setWidget(self.temps_host)
        pl.addWidget(self.temps_scroll, 1)
        self.tabs.addTab(props_tab, "Festival Props && Creatures (0)")

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = button("Done", self.accept, "primary")
        close_btn.setDefault(True)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def _usage_map(self) -> dict[str, list[str]]:
        usage: dict[str, list[str]] = {}
        for rule in self._pack.rules:
            rlabel = rule.name or rule.resolved_schedule_key() or "Rule"
            for s_idx, st in enumerate(rule.stops):
                if st.behavior_kind == "animation":
                    if st.animation_clip_id:
                        usage.setdefault(st.animation_clip_id, []).append(f"{rlabel} · Stop {s_idx + 1}")
                    elif st.animation_key:
                        usage.setdefault(f"key:{st.animation_key.casefold()}", []).append(f"{rlabel} · Stop {s_idx + 1}")
        for fid, entry in self._pack.festivals.items():
            if not entry.attends:
                continue
            fname = ACTIVE_FESTIVAL_BY_ID[fid].name if fid in ACTIVE_FESTIVAL_BY_ID else fid
            for spot in (entry.year1.setup, entry.year1.main_event, entry.year2.setup, entry.year2.main_event):
                if spot is None:
                    continue
                for act in spot.staging:
                    if act.clip_id:
                        usage.setdefault(act.clip_id, []).append(f"{fname} ({act.phase})")
        return usage

    @staticmethod
    def _clear(layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _refresh_all(self) -> None:
        self._refresh_clips()
        self._refresh_outfits()
        self._refresh_temp_actors()

    def _refresh_clips(self) -> None:
        self._clear(self.clips_layout)
        usage = self._usage_map()
        self.tabs.setTabText(0, f"Animations ({len(self._assets.clips)})")

        if not self._assets.clips:
            empty = label(
                "No custom routine animations yet. Click '+ New Animation…' to pick poses from your sprite sheet and build an Enter / Loop / Leave animation.",
                "muted",
                True,
            )
            self.clips_layout.addWidget(empty)
            self.clips_layout.addStretch(1)
            return

        for clip in self._assets.clips:
            card_frame = QFrame()
            card_frame.setObjectName("card")
            row = QHBoxLayout(card_frame)
            row.setContentsMargins(10, 8, 10, 8)
            row.setSpacing(10)

            preview = AnimatedSpritePreview(width_px=68, height_px=84)
            preview.set_sprite_sheet(self._sprite_image)
            preview.set_clip(clip)
            row.addWidget(preview)

            info = QVBoxLayout()
            info.setContentsMargins(0, 0, 0, 0)
            info.setSpacing(4)

            top = QHBoxLayout()
            top.setSpacing(6)
            top.addWidget(label(clip.name or clip.schedule_animation_key or clip.id, "fieldLabel"))
            if clip.schedule_animation_key:
                top.addWidget(label(clip.schedule_animation_key, "badge"))
            if clip.laying_down:
                ld = label("Lying down", "badge")
                _set_tone(ld, "info")
                top.addWidget(ld)
            if clip.pixel_offset != (0, 0):
                top.addWidget(label(f"Offset ({clip.pixel_offset[0]}, {clip.pixel_offset[1]})", "badge"))
            top.addStretch(1)
            info.addLayout(top)

            parts = [
                f"Enter: {len(clip.expanded_intro_frames())}f",
                f"Loop: {len(clip.expanded_frames())}f",
                f"Leave: {len(clip.expanded_outro_frames())}f",
                f"Max frame: #{clip.max_frame_index()}",
            ]
            if clip.schedule_dialogue_mode == "silent":
                parts.append("Silent")
            elif clip.schedule_dialogue_mode == "line":
                parts.append("Custom dialogue")
            info.addWidget(label(" · ".join(parts), "muted", True))

            uses = list(usage.get(clip.id, []))
            if clip.schedule_animation_key:
                uses.extend(usage.get(f"key:{clip.schedule_animation_key.casefold()}", []))
            if uses:
                dedup = list(dict.fromkeys(uses))
                used_txt = "Used in: " + ", ".join(dedup[:4]) + (f" (+{len(dedup) - 4} more)" if len(dedup) > 4 else "")
                info.addWidget(label(used_txt, "hint", True))
            else:
                info.addWidget(label("Not assigned to any stop or festival yet", "hint"))

            # Multi-outfit bounds check
            max_f = clip.max_frame_index()
            if max_f >= 0 and self._outfit_frame_counts:
                bad = [
                    f"{k.title()} ({v}f)"
                    for k, v in sorted(self._outfit_frame_counts.items())
                    if k != "beach" and v > 0 and max_f >= v
                ]
                if bad:
                    warn = label("Exceeds: " + ", ".join(bad), "badge")
                    _set_tone(warn, "error")
                    info.addWidget(warn, 0, Qt.AlignmentFlag.AlignLeft)

            row.addLayout(info, 1)

            actions = QVBoxLayout()
            actions.setSpacing(4)
            edit_btn = QToolButton()
            edit_btn.setText("Edit…")
            edit_btn.setObjectName("painterToggle")
            edit_btn.clicked.connect(lambda _=False, c=clip: self._edit_clip(c))
            actions.addWidget(edit_btn)

            dup_btn = QToolButton()
            dup_btn.setText("Duplicate")
            dup_btn.setObjectName("painterToggle")
            dup_btn.clicked.connect(lambda _=False, c=clip: self._duplicate_clip(c))
            actions.addWidget(dup_btn)

            del_btn = QToolButton()
            del_btn.setText("Delete")
            del_btn.setObjectName("painterToggle")
            del_btn.clicked.connect(lambda _=False, cid=clip.id: self._delete_clip(cid))
            actions.addWidget(del_btn)
            actions.addStretch(1)
            row.addLayout(actions)

            self.clips_layout.addWidget(card_frame)

        self.clips_layout.addStretch(1)

    def _refresh_outfits(self) -> None:
        self._clear(self.outfits_layout)
        self.tabs.setTabText(1, f"Festival Costumes ({len(self._assets.outfits)})")
        if not self._assets.outfits:
            self.outfits_layout.addWidget(
                label("No special festival/event costumes registered yet. Register one to switch outfits via changeSprite.", "muted", True)
            )
            self.outfits_layout.addStretch(1)
            return

        for outfit in self._assets.outfits:
            f = QFrame()
            f.setObjectName("card")
            rl = QHBoxLayout(f)
            rl.setContentsMargins(10, 8, 10, 8)
            rl.setSpacing(8)
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(label(outfit.name or outfit.suffix or outfit.id, "fieldLabel"))
            col.addWidget(label(f"Asset token: Characters/<NPC>_{outfit.suffix or 'Custom'}", "hint"))
            rl.addLayout(col, 1)
            rm = QToolButton()
            rm.setText("Remove")
            rm.setObjectName("painterToggle")
            rm.clicked.connect(lambda _=False, oid=outfit.id: self._delete_outfit(oid))
            rl.addWidget(rm)
            self.outfits_layout.addWidget(f)
        self.outfits_layout.addStretch(1)

    def _refresh_temp_actors(self) -> None:
        self._clear(self.temps_layout)
        self.tabs.setTabText(2, f"Festival Props && Creatures ({len(self._assets.temp_actors)})")
        if not self._assets.temp_actors:
            self.temps_layout.addWidget(
                label("No festival props or temporary creatures registered yet. Register one (e.g. BabyPig, LanternCart, Cat) to place via addTemporaryActor.", "muted", True)
            )
            self.temps_layout.addStretch(1)
            return

        for ta in self._assets.temp_actors:
            f = QFrame()
            f.setObjectName("card")
            rl = QHBoxLayout(f)
            rl.setContentsMargins(10, 8, 10, 8)
            rl.setSpacing(8)
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(label(ta.name or ta.slug, "fieldLabel"))
            col.addWidget(
                label(
                    f"Slug: {ta.slug} · {ta.frame_width}×{ta.frame_height} px · Subtype: {ta.actor_subtype.title()}",
                    "hint",
                )
            )
            rl.addLayout(col, 1)
            rm = QToolButton()
            rm.setText("Remove")
            rm.setObjectName("painterToggle")
            rm.clicked.connect(lambda _=False, tid=ta.id: self._delete_temp_actor(tid))
            rl.addWidget(rm)
            self.temps_layout.addWidget(f)
        self.temps_layout.addStretch(1)

    def _commit(self, new_assets: EventAssetPack) -> None:
        self._assets = new_assets
        self.assetsUpdated.emit(new_assets)
        self._refresh_all()

    def _create_new_clip(self) -> None:
        if self._edit_clip_callback is not None:
            built = self._edit_clip_callback(None)
            if built is not None:
                self._commit(replace(self._assets, clips=(*self._assets.clips, built)))
            return
        name, ok = QInputDialog.getText(self, "New Animation", "Animation name (e.g. Reading Book):")
        if not ok or not name.strip():
            return
        key = f"{self._npc_slug}_{_slug(name.lower(), 'pose')}"[:64]
        clip = AnimationClip(
            id=f"anim_{uuid.uuid4().hex[:8]}",
            name=name.strip()[:120],
            steps=(FrameStep(16, 1),),
            intro_steps=(FrameStep(16, 1),),
            outro_steps=(FrameStep(16, 1),),
            schedule_animation_key=key,
        )
        self._commit(replace(self._assets, clips=(*self._assets.clips, clip)))

    def _edit_clip(self, clip: AnimationClip) -> None:
        if self._edit_clip_callback is None:
            return
        built = self._edit_clip_callback(clip)
        if built is None:
            return
        clips = tuple(built if c.id == clip.id else c for c in self._assets.clips)
        self._commit(replace(self._assets, clips=clips))

    def _duplicate_clip(self, clip: AnimationClip) -> None:
        new_key = (f"{clip.schedule_animation_key}_copy" if clip.schedule_animation_key else f"{self._npc_slug}_copy")[:64]
        dup = replace(
            clip,
            id=f"anim_{uuid.uuid4().hex[:8]}",
            name=f"{clip.name or clip.id} (Copy)"[:120],
            schedule_animation_key=new_key,
        )
        self._commit(replace(self._assets, clips=(*self._assets.clips, dup)))

    def _delete_clip(self, clip_id: str) -> None:
        clips = tuple(c for c in self._assets.clips if c.id != clip_id)
        self._commit(replace(self._assets, clips=clips))

    def _create_outfit(self) -> None:
        name, ok = QInputDialog.getText(self, "Register Festival Costume", "Costume name (e.g. Flower Dance Dress, Halloween Cloak):")
        if not ok or not name.strip():
            return
        suffix = _slug(name.title().replace(" ", ""), "Festival")
        outfit = EventOutfit(
            id=f"outfit_{uuid.uuid4().hex[:8]}",
            name=name.strip()[:120],
            actor_id="$npc",
            suffix=suffix,
            placeholder=True,
            placeholder_description=f"Festival costume: {name.strip()}",
        )
        self._commit(replace(self._assets, outfits=(*self._assets.outfits, outfit)))

    def _delete_outfit(self, oid: str) -> None:
        self._commit(replace(self._assets, outfits=tuple(o for o in self._assets.outfits if o.id != oid)))

    def _create_temp_actor(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Register Festival Prop / Creature")
        lay = QVBoxLayout(dlg)
        lay.setSpacing(8)
        lay.addWidget(label("Prop / Creature Name (e.g. BabyPig, TeaCart, Owl):", "fieldLabel"))
        name_edit = QLineEdit()
        lay.addWidget(name_edit)
        row = QHBoxLayout()
        row.addWidget(label("Frame W:", "muted"))
        w_sp = QSpinBox()
        w_sp.setRange(8, 256)
        w_sp.setValue(16)
        install_wheel_guard(w_sp)
        row.addWidget(w_sp)
        row.addWidget(label("H:", "muted"))
        h_sp = QSpinBox()
        h_sp.setRange(8, 256)
        h_sp.setValue(32)
        install_wheel_guard(h_sp)
        row.addWidget(h_sp)
        row.addWidget(label("Type:", "muted"))
        sub_cb = QComboBox()
        for t in ("character", "animal", "monster"):
            sub_cb.addItem(t.title(), t)
        install_wheel_guard(sub_cb)
        row.addWidget(sub_cb)
        lay.addLayout(row)
        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(button("Cancel", dlg.reject, "quiet"))
        ok_b = button("Add", dlg.accept, "primary")
        ok_b.setDefault(True)
        foot.addWidget(ok_b)
        lay.addLayout(foot)
        if dlg.exec() != QDialog.DialogCode.Accepted or not name_edit.text().strip():
            return
        nm = name_edit.text().strip()
        slug = _slug(nm, "FestivalProp")
        ta = TempActorSheet(
            id=f"temp_{uuid.uuid4().hex[:8]}",
            slug=slug,
            name=nm[:120],
            display_name=nm[:120],
            actor_subtype=str(sub_cb.currentData() or "character"),  # type: ignore[arg-type]
            frame_width=w_sp.value(),
            frame_height=h_sp.value(),
            placeholder=True,
            placeholder_description=f"Festival prop/creature: {nm}",
        )
        self._commit(replace(self._assets, temp_actors=(*self._assets.temp_actors, ta)))

    def _delete_temp_actor(self, tid: str) -> None:
        self._commit(replace(self._assets, temp_actors=tuple(t for t in self._assets.temp_actors if t.id != tid)))
