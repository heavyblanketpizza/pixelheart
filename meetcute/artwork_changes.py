"""Preview artwork changes before creating, assigning or replacing any project file."""
from copy import deepcopy
from dataclasses import dataclass, replace
import hashlib
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QSpinBox,
    QTabWidget, QVBoxLayout, QWidget,
)

from meetcute_core.artwork import MAX_ARTWORK_BYTES, MAX_ARTWORK_PIXELS, inspect_artwork
from meetcute_core.artwork_context import build_artwork_context, frame_digests
from meetcute_core.artwork_review import load_review_sheet
from .artwork_library import (LOOKS, KINDS, VERSIONS, affected, caption, records, review_marks,
                              sheet_issue, record_performance)
from .artwork_studio import ArtworkStudio
from .widgets import button, label


MAX_SPRITE_INDEX = MAX_ARTWORK_PIXELS // (16 * 32) - 1


@dataclass(frozen=True)
class Difference:
    changed: tuple
    added: tuple
    removed: tuple
    unchanged: int


def difference(before, after):
    a = frame_digests(before) if before else ()
    b = frame_digests(after) if after else ()
    changed = tuple(i for i, pair in enumerate(zip(a, b)) if pair[0] != pair[1])
    return Difference(changed, tuple(range(len(a), len(b))), tuple(range(len(b), len(a))),
                      min(len(a), len(b)) - len(changed))


def _actions(layout, dialog, accept, cancel="Cancel"):
    row = QHBoxLayout()
    row.addStretch()
    back = button(cancel, dialog.reject)
    back.setDefault(True)
    row.addWidget(back)
    ok = button(accept, dialog.accept, "primary")
    ok.setAutoDefault(False)
    row.addWidget(ok)
    layout.addLayout(row)
    return ok


def _studio(kind):
    studio = ArtworkStudio(kind)
    studio.set_read_only(True)
    studio.compare_button.hide()
    return studio


class Candidate(QWidget):
    def __init__(self, page, variant, kind, path):
        super().__init__()
        layout = QVBoxLayout(self)
        self.old = page.library.get(variant, kind)
        before = self.old.sheet
        self.after = None
        explanation = ""
        if path:
            inspect_artwork(path)
            try:
                self.after = load_review_sheet(path, kind, "Proposed")
            except ValueError as exc:
                explanation = str(exc) if "at most" in str(exc) else f"Draft only. {exc} Check dimensions before export."
        after = self.after
        self.diff = d = difference(before, after)
        scope = ", ".join(affected(page.window.document, variant, kind))
        text = (caption(before) if before else "No current sheet") + "   →   "
        text += caption(after) if after else "Unmapped PNG" if path else "No sheet"
        layout.addWidget(label(f"{text}     ·     Affects {scope}", "hint", True))
        summary = f"{len(d.changed)} changed    {len(d.added)} added    {len(d.removed)} removed    {d.unchanged} unchanged"
        layout.addWidget(label(summary, "sectionTitle", True))
        previous = page.library.context(self.old) if before else None
        invalidated = set(d.removed)
        if before and after:
            invalidated.update(set(after.blank_frames) - set(before.blank_frames))
        lost = []
        if previous:
            lost = list(dict.fromkeys(a.name for a in previous.actions
                                      if a.phases and invalidated.intersection(a.cells)))
            lost.extend(dict.fromkeys(u.label for i in invalidated for u in previous.uses.get(i, ())))
        if invalidated and not d.removed:
            prefix = "$" if kind == "portrait" else "#"
            cleared = ", ".join(prefix + str(i) for i in sorted(invalidated)[:8])
            explanation += f"  Newly transparent slots include {cleared}."
        if d.removed:
            prefix = "$" if kind == "portrait" else "#"
            explanation += f"  The export will lose {prefix}{d.removed[0]}–{prefix}{d.removed[-1]}. The source file stays in your project."
        if lost:
            explanation += "  Check " + ", ".join(lost[:6]) + (" and more." if len(lost) > 6 else ".")
        if after:
            issue = sheet_issue(after, page.window.document["character"], variant)
            if issue:
                explanation += "  Draft only. " + issue
            elif after.warnings:
                explanation += "  " + " ".join(after.warnings[:2])
            if variant == "beach" and not any(records(page.window.document, variant).get(k) for k in KINDS):
                if page.window.document["character"].get("island_visits", True):
                    explanation += "  This enables resort visits once unlocked. You can turn visits off in Beach."
        if explanation:
            note = label(explanation.strip(), "hint", True)
            note.setStyleSheet("color:#873b17")
            layout.addWidget(note)
        self.needs_ack = bool(invalidated or path and not after)
        self.studio = studio = _studio(kind)
        self.views = QComboBox()
        self.views.setAccessibleName("Frames to compare")
        for text, ids in (("Changes", d.changed + d.added), ("Removed", d.removed), ("All proposed", None)):
            if ids or (ids is None and after):
                self.views.addItem(text, ids)
        if self.views.count():
            row = QHBoxLayout()
            row.addWidget(self.views)
            row.addWidget(button("Next ›", self.advance))
            row.addStretch()
            if after and before:
                row.addWidget(label("Select a frame to compare versions.", "hint", True))
            layout.addLayout(row)
            self.current = replace(before, label="Current") if before else None
            self.context = previous
            self.proposed_context = None
            if after:
                selected = None
                if page.window.project_file and isinstance(self.old.record, dict):
                    for key in VERSIONS:
                        name = self.old.record.get(key)
                        if name and page.window.project_file.parent / name == Path(path):
                            selected = page.library.get(variant, kind, selected=key)
                            break
                if selected:
                    self.proposed_context = page.library.context(selected)
                else:
                    self.proposed_context = build_artwork_context(
                        after, page.window.document, page.window.project_file, variant=variant)
            self.views.currentIndexChanged.connect(self.update_view)
            self.update_view()
            layout.addWidget(studio, 1)
        else:
            layout.addStretch()

    def update_view(self):
        ids = self.views.currentData()
        removed = self.views.currentText() == "Removed"
        target = self.current if removed else self.after
        self.studio.set_sheet(target, self.context if removed else self.proposed_context, ids[0] if ids else 0)
        self.studio.set_reference(self.after if removed else self.current)
        self.studio.set_filter(ids, self.views.currentText())

    def advance(self):
        ids = self.views.currentData() or tuple(range(self.studio.frame_count))
        if ids:
            index = self.studio.current_frame
            self.studio.select_frame(ids[(ids.index(index) + 1) % len(ids)] if index in ids else ids[0])


class ChangeDialog(QDialog):
    def __init__(self, page, variant, paths, action):
        super().__init__(QApplication.activeModalWidget() or page)
        self.setWindowTitle("Review artwork changes")
        self.resize(1070, 810)
        root = QVBoxLayout(self)
        root.addWidget(label(f"{LOOKS[variant]}  ·  {action}", "title"))
        self.candidates = {kind: Candidate(page, variant, kind, path) for kind, path in paths.items()}
        if len(paths) > 1:
            tabs = QTabWidget()
            for kind, candidate in self.candidates.items():
                tabs.addTab(candidate, KINDS[kind])
            root.addWidget(tabs, 1)
        else:
            root.addWidget(next(iter(self.candidates.values())), 1)
        self.ack = QCheckBox("I have checked the removed, cleared or unreadable frames.")
        risky = action != "Done" and any(c.needs_ack for c in self.candidates.values())
        self.ack.setVisible(risky)
        root.addWidget(self.ack)
        if action == "Done":
            self.apply_button = button("Done", self.accept, "primary")
            root.addWidget(self.apply_button, 0, Qt.AlignmentFlag.AlignRight)
        else:
            self.apply_button = _actions(root, self, action, "Back to painting" if action == "Use painted sheet" else "Keep current")
        if risky:
            self.apply_button.setEnabled(False)
            self.ack.toggled.connect(self.apply_button.setEnabled)

    def accept(self):
        if self.apply_button.isEnabled():
            super().accept()


def _snapshot(page, variant, paths):
    def digest(path):
        if not path or not Path(path).is_file():
            return None
        with Path(path).open("rb") as f:
            return hashlib.sha256(f.read(MAX_ARTWORK_BYTES + 1)).digest()
    document = page.window.document
    return (id(document), page.window.project_file, deepcopy(document["artwork"]),
            [(digest(page.library.get(variant, k).path), digest(path)) for k, path in paths.items()])


def confirm_changes(page, variant, paths, action):
    page.studio.stop_playback()
    try:
        before = _snapshot(page, variant, paths)
        dialog = ChangeDialog(page, variant, paths, action)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            if before != _snapshot(page, variant, paths):
                raise ValueError("The artwork changed during review. Open the preview again.")
            return True
        finally:
            dialog.deleteLater()
    except (ValueError, OSError) as exc:
        page.window.show_error("Could not compare artwork", str(exc))
        return False


def choose_outfit(page):
    dialog = QDialog(page)
    dialog.setWindowTitle("Create outfit")
    layout = QVBoxLayout(dialog)
    layout.addWidget(label(f"Create {LOOKS[page.variant]} outfit", "title"))
    layout.addWidget(label("Choose an existing look to paint independently. Unchecked sheets keep using Default.", "hint", True))
    sources = QComboBox()
    sources.setAccessibleName("Copy artwork from")
    for v, name in LOOKS.items():
        if v != page.variant and (not v or any(records(page.window.document, v).get(k) for k in KINDS)):
            sources.addItem(name, v)
    layout.addWidget(sources)
    options = {}
    for k, name in KINDS.items():
        if not page.artwork_set().get(k):
            options[k] = QCheckBox(name)
            options[k].setChecked(k == page.kind or page.artwork_set().get(page.kind) is not None)
            layout.addWidget(options[k])
    ok = _actions(layout, dialog, "Review copies…")
    chosen = {}

    def sync():
        chosen.clear()
        for kind, check in options.items():
            asset = page.library.get(sources.currentData(), kind)
            check.setText(KINDS[kind] + (f"  ·  {LOOKS[asset.variant]}  ·  {caption(asset.sheet)}" if asset.sheet else " unavailable"))
            check.setEnabled(bool(asset.sheet))
            if check.isChecked() and asset.sheet:
                chosen[kind] = asset
        ok.setEnabled(bool(chosen))

    for check in options.values():
        check.toggled.connect(sync)
    sources.currentIndexChanged.connect(sync)
    sync()
    try:
        return chosen if dialog.exec() == QDialog.DialogCode.Accepted else {}
    finally:
        dialog.deleteLater()


def choose_kiss(page):
    page.studio.stop_playback()
    dialog = QDialog(page)
    dialog.setWindowTitle("Kiss pose and direction")
    root = QVBoxLayout(dialog)
    root.addWidget(label("Kiss pose", "title"))
    root.addWidget(label("One frame and facing direction apply across romance outfits. Beach attire is separate.", "hint", True))
    character = page.window.document["character"]
    fields = QFormLayout()
    index = QSpinBox()
    index.setRange(0, MAX_SPRITE_INDEX)
    index.setPrefix("#")
    current = character.get("kiss_sprite_index", 28)
    index.setValue(current if type(current) is int else 28)
    direction = QComboBox()
    direction.addItems(["Right", "Left"])
    direction.setCurrentIndex(0 if character.get("kiss_sprite_facing_right", True) else 1)
    fields.addRow("Frame", index)
    fields.addRow("Drawn facing", direction)
    root.addLayout(fields)
    row = QHBoxLayout()
    previews = []
    suggested = set()
    for v, name in LOOKS.items():
        if v == "beach" or (v and not records(page.window.document, v).get("sprite")):
            continue
        a = page.library.get(v, "sprite")
        tile = QVBoxLayout()
        title = label(name)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.addWidget(title)
        image = QLabel()
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image.setMinimumSize(90, 164)
        image.setStyleSheet("background:#efdfc2; border:1px solid #ceb78d")
        tile.addWidget(image)
        row.addLayout(tile)
        pixmap = QPixmap()
        if a.sheet:
            pixmap.loadFromData(a.sheet.png)
            ctx = page.library.context(a)
            if ctx.artist_kiss_index is not None:
                suggested.add((ctx.artist_kiss_index, ctx.artist_kiss_facing_right))
        previews.append((image, a.sheet, pixmap))
    root.addLayout(row)

    def use(n, right):
        index.setValue(n)
        if right is not None:
            direction.setCurrentIndex(0 if right else 1)

    shortcuts = QHBoxLayout()
    shortcuts.addWidget(button("Game default  #28 · right", lambda: use(28, True)))
    for n, right in sorted(suggested, key=str):
        title = "" if right is None else " · right" if right else " · left"
        shortcuts.addWidget(button(f"Artist suggestion  #{n}{title}", lambda checked=False, i=n, r=right: use(i, r)))
    root.addLayout(shortcuts)
    hint = label("", "hint", True)
    root.addWidget(hint)
    save = _actions(root, dialog, "Use for romance")

    def sync():
        valid = True
        for image, sheet, pixmap in previews:
            if not sheet or index.value() >= sheet.frame_count or index.value() in sheet.blank_frames:
                image.setText("Blank" if sheet and index.value() in sheet.blank_frames else "Missing")
                valid = False
            else:
                image.setPixmap(pixmap.copy(*sheet.frame_rect(index.value())).scaledToHeight(160))
        save.setEnabled(valid)
        hint.setText(("Only exported for romanceable characters." if valid else
                      "Choose a painted frame available in every romance outfit."))

    index.valueChanged.connect(sync)
    sync()
    try:
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return {"kiss_sprite_index": index.value(), "kiss_sprite_facing_right": direction.currentIndex() == 0}
    finally:
        dialog.deleteLater()


def review_group(page, entire, action_id=None):
    page.studio.stop_playback()
    a, studio = page._asset[page.kind], page.studio
    index, ctx = studio.current_frame, studio.context
    if not a.sheet or index >= a.sheet.frame_count:
        return []
    group = ctx.groups.get(index)
    action = None if entire else ctx.by_id.get(action_id or studio.grid.action_id)
    if entire:
        title, ids = KINDS[a.kind], list(range(a.sheet.frame_count))
    elif action:
        title, ids = ctx.action_titles[action.id], list(action.cells)
        if not ids:
            return []
        if index not in ids:
            index = ids[0]
    elif a.kind == "sprite":
        return []
    elif group:
        title = group
        ids = [n for n, g in ctx.groups.items() if g == group]
    else:
        row = index // a.sheet.columns
        title = f"Row {row + 1}"
        ids = list(range(row * a.sheet.columns, min(a.sheet.frame_count, (row+1) * a.sheet.columns)))
    marks = review_marks(page.window.document, a, ctx)
    pending = [n for n in ids if not marks.get(n)]
    dialog = QDialog(page)
    dialog.resize(960, 725)
    dialog.setWindowTitle("Review together")
    layout = QVBoxLayout(dialog)
    layout.addWidget(label(f"{LOOKS[a.variant]}  ·  {title}  ·  {len(ids)} slots", "title", True))
    layout.addWidget(label("Check the artwork before confirming. Flagged slots stay flagged.", "hint"))
    view = _studio(a.kind)
    if action:
        view.grid.action_scope = action.id
    view.set_sheet(a.sheet, ctx, index)
    view.set_marks(marks)
    view.set_filter(ids, title)
    if action:
        view.select_frame(index, action.id)
        view.jump.hide()
        view.filters.hide()
        view.show_all.hide()
        view.animations.hide()
        if action.playable:
            view.play_clip(action.preview, playing=False)
    layout.addWidget(view, 1)
    subset = [i for i in pending if studio._filter is not None and i in studio._filter]
    filtered = QCheckBox(f"Only mark matching slots · {len(subset)} of {len(pending)} unchecked")
    restrict = action and studio._filter is not None and len(subset) != len(pending)
    if restrict:
        filtered.setChecked(True)
        layout.addWidget(filtered)
    check = None
    if action and action.playable:
        check = QCheckBox(f"I checked the animation order, timing and transitions · {action.steps} steps")
        check.setChecked(action.id in studio.grid.checked_actions)
        layout.addWidget(check)
    ok = _actions(layout, dialog, "Confirm")
    def sync():
        n = len(subset) if filtered.isChecked() else len(pending)
        ok.setText(f"Confirm · {n} new" if n else "Save animation check" if check else "No unchecked slots")
        ok.setEnabled(bool(n or check))
    filtered.toggled.connect(sync)
    sync()
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return []
        if check and check.isChecked() != (action.id in studio.grid.checked_actions):
            record_performance(page.window.document, a, ctx, action, check.isChecked())
            page.window.content_changed()
            page._sync_marks()
        return subset if filtered.isChecked() else pending
    finally:
        dialog.deleteLater()
