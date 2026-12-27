"""Limited repair and removal for characters retained from older projects."""

from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QListWidget, QFileDialog, QMessageBox

from meetcute_core.artwork import inspect_artwork, ArtworkValidationError, PORTRAIT_REQUIREMENTS, portrait_scale
from meetcute_core.projects import import_artwork, ProjectError
from meetcute_core.world import WorldError, cast_actor_id
from .widgets import label, button


def _validate_sheet_dimensions(info, kind, romanceable):
    width, height = info["width"], info["height"]
    if kind == "portrait":
        valid = portrait_scale(width, height)
        expected = PORTRAIT_REQUIREMENTS
    else:
        minimum = 416 if romanceable else 128
        valid = width == 64 and height >= minimum and height % 32 == 0
        expected = f"64 px wide and at least {minimum} px high, in rows of 32 px"
        if romanceable:
            expected += "; romance needs the kiss and wedding frames through frame 50"
    if not valid:
        raise ArtworkValidationError(f"The {kind} sheet is {width}×{height}. It must be {expected}.")


def _actor_tokens(record):
    tokens = set()
    identity = record.get("id")
    if isinstance(identity, str) and identity:
        tokens.add(cast_actor_id(record))
        tokens.add(f"cast:{identity}")
    internal = record.get("character", {}).get("internal_name")
    if isinstance(internal, str) and internal.strip():
        tokens.add(internal.strip())
    return tokens


def _referencing_events(events, record):
    tokens = _actor_tokens(record)
    if not tokens:
        return []
    referenced = []
    seen = set()
    for event in events:
        if not isinstance(event, dict):
            continue
        refs = []
        if event.get("schema_version") == 2:
            for cut in event.get("scenes", []) if isinstance(event.get("scenes"), list) else []:
                if not isinstance(cut, dict):
                    continue
                for actor in cut.get("actors", []) if isinstance(cut.get("actors"), list) else []:
                    if isinstance(actor, dict):
                        refs.append(actor.get("actor_id"))
                for beat in cut.get("beats", []) if isinstance(cut.get("beats"), list) else []:
                    if not isinstance(beat, dict):
                        continue
                    anchor = beat.get("anchor")
                    if isinstance(anchor, dict):
                        refs.append(anchor.get("actor"))
                    for cue in beat.get("cues", []) if isinstance(beat.get("cues"), list) else []:
                        if isinstance(cue, dict):
                            refs.append(cue.get("actor"))
        else:
            story = event.get("story", {})
            if isinstance(story, dict):
                refs.extend(entry.get("name") for entry in story.get("actors", []) if isinstance(entry, dict))
                refs.extend(entry.get("actor") for entry in story.get("beats", []) if isinstance(entry, dict))
        if any(isinstance(ref, str) and ref.strip() in tokens for ref in refs):
            title = event.get("name") or "Untitled event"
            key = (event.get("id"), title)
            if key not in seen:
                seen.add(key)
                referenced.append(title)
    return referenced


def _project_events(window, page, *, excluding_id=None):
    character = window.document.get("character", {})
    if hasattr(window, "story") and hasattr(window.story, "dump"):
        events = list(window.story.dump().get("events", []))
    else:
        events = list(character.get("events", []))
    for other in page.world.get("characters", []):
        if other.get("id") != excluding_id and isinstance(other.get("character"), dict):
            events.extend(other["character"].get("events", []))
    return events


class LegacyCharactersDialog(QDialog):
    def __init__(self, page, *, index=0):
        super().__init__(page)
        self.page = page
        self.window = page.window
        self.setWindowTitle("Legacy bundled characters")
        self.resize(560, 440)
        layout = QVBoxLayout(self)
        layout.addWidget(label("Characters from an older project", "sectionTitle"))
        layout.addWidget(label("Each project now focuses on one custom NPC. These older bundled characters are preserved with their existing content. Repair missing artwork here, or remove a character from this pack. Other validation errors require removing the legacy character or repairing the project backup.", "muted", True))
        self.listing = QListWidget()
        self.listing.setAccessibleName("Legacy bundled characters")
        layout.addWidget(self.listing, 1)
        self.artwork_status = label("", "hint", True)
        layout.addWidget(self.artwork_status)
        row = QHBoxLayout()
        self.import_buttons = []
        for kind in ("portrait", "sprite"):
            control = button("Import " + kind + " sheet…", lambda checked=False, k=kind: self.import_artwork(k))
            self.import_buttons.append(control)
            row.addWidget(control)
        layout.addLayout(row)
        row = QHBoxLayout()
        self.remove_button = button("Remove from this pack…", self.remove_character)
        row.addWidget(self.remove_button)
        row.addStretch()
        row.addWidget(button("Done", self.accept, "primary"))
        layout.addLayout(row)
        self.listing.currentRowChanged.connect(self.refresh_selection)
        self.refresh_list(index)

    def refresh_list(self, index=0):
        self.listing.clear()
        self.listing.addItems([entry["character"].get("name") or "Unnamed legacy character"
                              for entry in self.page.world["characters"]])
        self.listing.setCurrentRow(min(index, self.listing.count() - 1))
        self.refresh_selection()

    def selected_record(self):
        index = self.listing.currentRow()
        records = self.page.world["characters"]
        return records[index] if 0 <= index < len(records) else None

    def refresh_selection(self):
        record = self.selected_record()
        self.remove_button.setEnabled(record is not None)
        for control in self.import_buttons:
            control.setEnabled(record is not None)
        artwork = record.get("artwork", {}) if record else {}
        self.artwork_status.setText("\n".join(kind.title() + ": " + (artwork.get(kind) or "No sheet selected")
                                              for kind in ("portrait", "sprite")) if record else "No legacy characters remain in this pack.")

    def import_artwork(self, kind):
        record = self.selected_record()
        if record is None:
            return
        identity = record["id"]
        romanceable = bool(record.get("character", {}).get("romanceable"))
        path, _ = QFileDialog.getOpenFileName(self, "Repair legacy character " + kind, "", "PNG artwork (*.png)")
        if not path:
            return
        try:
            info = inspect_artwork(path)
            _validate_sheet_dimensions(info, kind, romanceable)
            if not self.window.ensure_saved():
                return

            record = next((entry for entry in self.page.world["characters"] if entry["id"] == identity), None)
            if record is None:
                self.refresh_list()
                return
            record.setdefault("artwork", {})[kind] = import_artwork(path, self.window.project_file, kind)
            self.refresh_selection()
            self.page.changed.emit()
        except (ArtworkValidationError, ProjectError, WorldError, OSError) as exc:
            self.window.show_error("Legacy artwork needs attention", str(exc))

    def remove_character(self):
        record = self.selected_record()
        if record is None:
            return
        name = record["character"].get("name") or "this character"
        referenced = _referencing_events(
            _project_events(self.window, self.page, excluding_id=record.get("id")),
            record,
        )
        if referenced:
            preview = ", ".join(referenced[:5])
            if len(referenced) > 5:
                preview += f" (+{len(referenced) - 5} more)"
            noun = "heart event" if len(referenced) == 1 else "heart events"
            message = (
                f"{name} is still referenced in {len(referenced)} {noun}: {preview}.\n\n"
                f"Removing {name} leaves broken cast references that must be updated before exporting. "
                "Remove them from this pack anyway? Their bundled content will be removed when you save; artwork files remain."
            )
        else:
            message = (
                f"Remove {name} from this pack? Their bundled content will be removed from the project when you save. "
                "Artwork files remain."
            )
        answer = QMessageBox.question(self, "Remove legacy character",
                                      message,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        index = self.listing.currentRow()
        del self.page.world["characters"][index]
        self.page.load(self.page.world)
        self.refresh_list(index)
        self.page.changed.emit()
