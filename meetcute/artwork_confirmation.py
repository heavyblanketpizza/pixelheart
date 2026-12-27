"""Read-only outfit comparison, checks and optional artist review."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QScrollArea, QTabWidget,
    QListWidget, QListWidgetItem, QVBoxLayout, QWidget,
)

from meetcute_core.artwork import portrait_scale
from meetcute_core.exporting import validate_character
from meetcute_core.hd_portraits import SCALE_UP_MIN_VERSION
from meetcute_core.playtesting import playtest_cases

from .artwork_library import KINDS, LOOKS, VERSIONS, caption, checked_actions, owner, review_marks, version
from .widgets import button, label


@dataclass(frozen=True)
class _Check:
    priority: str
    message: str
    action: tuple
    link: str
    comparison: tuple = ()
    slots: tuple = ()


def _badge(text, tone):
    result = label(text, "badge")
    result.setProperty("tone", tone)
    return result


def _art_issues(doc, assets):
    """Use the exporter's checks on a snapshot. Opening review must never flush an editor."""
    appearances = {}
    for (variant, kind), asset in assets.items():
        if variant:
            appearances.setdefault(variant, {})[kind] = asset.path
    issues = validate_character(
        doc["character"], assets[None, "portrait"].path, assets[None, "sprite"].path,
        # Home maps and furniture do not affect artwork checks. The Play page
        # validates those and all other project files before export.
        appearances=appearances, event_assets=doc.get("event_assets"),
    )
    # Consolidate failures to resolve or read the selected version. Keep separate
    # errors about dialogue, events, kiss settings and the resort navigable.
    unavailable = set()
    for (variant, kind), asset in assets.items():
        if asset.sheet or not asset.record:
            continue
        field = f"appearances.{variant}.{kind}" if variant else kind
        # A valid export larger than the previewer's limit still exports.
        priority = "Fix" if not asset.path or any(
            i["field"] == field and i["level"] == "error" for i in issues) else "Check"
        unavailable.add(field)
        yield _Check(priority, f"{LOOKS[variant]} {KINDS[kind].lower()} · {asset.error or 'File unavailable.'}",
                     ("go", variant, kind, 0), "Open sheet")
    for issue in issues:
        field, message = issue["field"], issue["message"]
        if field in unavailable or issue["level"] == "success":
            continue
        parts = field.split(".")
        priority = "Fix" if issue["level"] == "error" else "Info"
        if "portrait $" in message.lower() and "outside" in message and parts[0] != "appearances":
            yield _Check(priority, message, ("issue", issue), "Open line")
        elif parts[0] == "events" and parts[-1] in {"outfit_id", "initial_clip_id", "clip_id",
                                                    "initial_pose_frame", "frame", "end_frame"}:
            yield _Check(priority, message, ("issue", issue), "Open event")
        elif parts[0] in (*KINDS, "appearances", "artwork"):
            variant = parts[1] if len(parts) > 1 and parts[1] in LOOKS else None
            kind = parts[-1] if parts[-1] in KINDS else "sprite"
            if message.lower().startswith(("kiss frame", "choose a nonnegative kiss", "choose a left or right")):
                yield _Check(priority, message, ("kiss",), "Kiss settings")
            else:
                yield _Check(priority, message, ("go", variant, kind, 0),
                             "Beach" if field == "appearances.beach" else "Open sheet")


def _slot(i, kind):
    return ("#" if kind == "sprite" else "$") + str(i)


def _summary(indices, kind):
    shown = ", ".join(_slot(i, kind) for i in indices[:6])
    return shown + (f" + {len(indices) - 6} more" if len(indices) > 6 else "")


def _visual_checks(assets, contexts, marks, romance):
    hd = []
    unused = []
    for key, context in contexts.items():
        variant, kind = key
        sheet = assets[key].sheet
        name = f"{LOOKS[variant]} {KINDS[kind].lower()}"
        if kind == "portrait" and portrait_scale(sheet.width, sheet.height) > 1:
            hd.append(f"{LOOKS[variant]} {caption(sheet)}")
        flags = sorted(i for i, state in marks[key].items() if state == "flag")
        if flags:
            yield _Check("Flagged", f"{name} · {_summary(flags, kind)}",
                         ("go", *key, flags[0]), "Open flag", slots=tuple(flags))
        referenced = set(context.uses)
        for action in context.actions:
            if action.phases or action.uses:
                referenced.update(action.cells)
        for clip in context.clips:
            for i in set(clip.frames):
                referenced.update(range(i, i + clip.span))
        blank = [i for i in sheet.blank_frames if i < (16 if kind == "sprite" else 6) or i in referenced]
        unreviewed = [i for i in blank if i not in marks[key]]
        if unreviewed:
            yield _Check("Check", f"{name} · Transparent slots in a standard or referenced position "
                         f"· {_summary(unreviewed, kind)}", ("go", *key, unreviewed[0]), "Inspect",
                         slots=tuple(unreviewed))
        for note in context.notes:
            yield _Check("Check", f"{name} · {note}", ("go", *key, 0), "Inspect")
        if romance and kind == "sprite" and variant != "beach" and context.artist_kiss_index is not None:
            expected = context.kiss_index, context.kiss_facing_right
            marked = context.artist_kiss_index, context.artist_kiss_facing_right
            if expected[0] != marked[0] or (marked[1] is not None and expected[1] != marked[1]):
                reviewed = all(marks[key].get(i) == "good" for i in (expected[0], marked[0]))
                yield _Check("Info" if reviewed else "Check",
                             f"{LOOKS[variant]} · Kiss pose differs from the artist’s mapping. "
                             "Check both directions in game.", ("kiss",), "Review mapping",
                             (key, expected, marked))
        optional = [i for i in sheet.blank_frames if i not in blank]
        if optional:
            unused.append(_Check("Info", f"{name} · No known use for {_summary(optional, kind)}. "
                                 "Keep these transparent slots in place.",
                                 ("go", *key, optional[0]), "View", slots=tuple(optional)))
    if hd:
        yield _Check("Info", "Full-resolution portraits require Scale Up Unofficial "
                     f"{SCALE_UP_MIN_VERSION}+. " + " · ".join(hd), ("export",), "Requirements")
    yield from unused


class ArtworkConfirmation(QDialog):
    """Return navigation only. Closing, scrolling and playing never approve slots."""
    def __init__(self, page):
        super().__init__(page)
        self.finish_action = None
        self.setWindowTitle("Review artwork")
        self.resize(1020, 740)
        self.setMinimumSize(710, 470)
        self.assets = {(a.variant, a.kind): a for a in page.library.unique()}
        self._images = {}
        self._walks = []
        self.contexts = {}
        doc = page.window.document
        self.marks = {}
        for key, asset in self.assets.items():
            if asset.sheet:
                pixmap = QPixmap()
                pixmap.loadFromData(asset.sheet.png, "PNG")
                self._images[key] = pixmap
                context = self.contexts[key] = page.library.context(asset)
                self.marks[key] = review_marks(doc, asset, context)
        romance = doc["character"].get("romanceable", False)
        self.checks = list(_art_issues(doc, self.assets))
        self.checks.extend(_visual_checks(self.assets, self.contexts, self.marks, romance))
        self.checks.sort(key=lambda row: ("Fix", "Flagged", "Check", "Info").index(row.priority))
        self.case = next((c for c in playtest_cases(doc) if c["id"] == "artwork"), {})
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(12)
        self._status(root)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        content = QVBoxLayout(body)
        content.setContentsMargins(0, 0, 6, 4)
        content.setSpacing(10)
        self._outfits(content, doc)
        self.tabs = QTabWidget()
        self.tabs.setAccessibleName("Artwork review")
        self.tabs.addTab(self._queue(), "Review queue")
        pending = sum(self.assets[k].sheet.frame_count - len(self.marks[k]) for k in self.contexts)
        self.tabs.addTab(self._pass(), "Review all slots" + (f" · {pending} unreviewed" if pending else ""))
        if any(a.playable for c in self.contexts.values() for a in c.actions):
            self._animations(doc)
        content.addWidget(self.tabs)
        content.addStretch()
        self.scroll.setWidget(body)
        root.addWidget(self.scroll, 1)
        footer = QHBoxLayout()
        footer.addWidget(button("Back to gallery", self.reject))
        if romance:
            footer.addWidget(self._link("Kiss settings", ("kiss",), "quiet"))
        footer.addStretch()
        test = self._link("Playtest", ("test",), "")
        test.setEnabled(bool(self.case))
        footer.addWidget(test)
        footer.addWidget(self._link("Continue to Play in Stardew", ("export",), "primary"))
        root.addLayout(footer)

    def _finish(self, action):
        self.finish_action = action
        self.accept()

    def _link(self, text, action, style="crumbJump"):
        item = button(text, lambda: self._finish(action), style)
        item.setAutoDefault(False)
        return item

    def _status(self, root):
        layout = QHBoxLayout()
        layout.addWidget(label("Review artwork", "sectionTitle"))
        layout.addStretch()
        errors = sum(check.priority == "Fix" for check in self.checks)
        layout.addWidget(_badge(f"Fix before export · {errors}" if errors else "Artwork checks passed",
                                "error" if errors else "success"))
        total = sum(self.assets[k].sheet.frame_count for k in self.contexts)
        good = sum(s == "good" for states in self.marks.values() for s in states.values())
        flags = sum(s == "flag" for states in self.marks.values() for s in states.values())
        progress = f"Reviewed by you · {good}/{total}" + (f" · {flags} flagged" if flags else "")
        meter = _badge(progress, "warning" if flags else "success" if total and good == total else "info")
        meter.setToolTip(f"{total - good - flags} unreviewed slots. Shared sheets count once.")
        layout.addWidget(meter)
        state, tone = ("In game · Retest", "warning") if self.case.get("stale") else {
            "passed": ("Tested in game", "success"), "failed": ("In game · Failed", "error"),
        }.get(self.case.get("status"), ("In game · Untested", "info"))
        test = _badge(state, tone)
        test.setToolTip("Based on your recorded outfit and animation playtest for this revision.")
        layout.addWidget(test)
        root.addLayout(layout)

    def _thumb(self, key, index, *, social=False):
        asset = self.assets[key]
        if not asset.sheet or not 0 <= index < asset.sheet.frame_count:
            return QPixmap()
        x, y, w, h = asset.sheet.frame_rect(index)
        if social:
            h = 3 * h // 4
        size = (32, 48) if social else (32, 64) if asset.kind == "sprite" else (64, 64)
        mode = Qt.TransformationMode.SmoothTransformation if w > size[0] else Qt.TransformationMode.FastTransformation
        return self._images[key].copy(x, y, w, h).scaled(*size, Qt.AspectRatioMode.KeepAspectRatio, mode)

    def _preview(self, key, index, *, social=False):
        item = label("—", "muted")
        item.setAlignment(Qt.AlignmentFlag.AlignCenter)
        variant, kind = key
        item.setFixedSize(32 if kind == "sprite" else 64, 48 if social else 64)
        name = f"{LOOKS[variant]} {kind} {_slot(index, kind)}"
        item.setAccessibleName("Default calendar and social crop" if social else name)
        if social:
            item.setToolTip("Preview of the top 16 × 24 pixels of Default #0. Check the final crop in game.")
        image = self._thumb(key, index, social=social)
        if not image.isNull():
            item.setPixmap(image)
        return item

    def _outfits(self, root, doc):
        tools = QHBoxLayout()
        tools.addWidget(self._preview((None, "sprite"), 0, social=True))
        tools.addWidget(label("Default #0\nCalendar and social preview", "muted"))
        tools.addStretch()
        self.direction = QComboBox()
        self.direction.setAccessibleName("Walk direction")
        self.direction.addItems(["Down", "Right", "Up", "Left"])
        self.direction.setMinimumWidth(94)
        tools.addWidget(self.direction)
        self.timer = QTimer(self)
        self.timer.setInterval(150)
        self.step = 0
        self.play = button("Play walks", self._toggle)
        self.play.setCheckable(True)
        self.play.setAutoDefault(False)
        self.play.setToolTip("Replay this direction across the six outfits at 150 ms per step.")
        tools.addWidget(self.play)
        root.addLayout(tools)
        self.grid = QGridLayout()
        root.addLayout(self.grid)
        self.cards = []
        for col, (variant, title) in enumerate(LOOKS.items()):
            card = QFrame()
            card.setObjectName("panel")
            card.setAccessibleName(title)
            layout = QVBoxLayout(card)
            layout.setContentsMargins(6, 7, 6, 7)
            layout.setSpacing(4)
            flags = sum(state == "flag" for kind in KINDS
                        for state in self.marks.get((owner(doc, variant, kind), kind), {}).values())
            heading = (_badge(f"{title} · {flags} flagged", "warning") if flags
                       else label(title.upper(), "eyebrow"))
            layout.addWidget(heading, 0, Qt.AlignmentFlag.AlignCenter)
            pair = QHBoxLayout()
            pair.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addLayout(pair)
            for kind in ("portrait", "sprite"):
                key = (owner(doc, variant, kind), kind)
                asset = self.assets[key]
                preview = self._preview(key, 0)
                if kind == "sprite" and asset.sheet and asset.sheet.frame_count >= 16:
                    self._walks.append((preview, key))
                pair.addWidget(preview)
                inherited = variant != key[0]
                source = "Default" if inherited else VERSIONS.get(version(asset.record), "Unavailable")
                state = f"{source} · {asset.sheet.frame_count}" if asset.sheet else "Unavailable" if asset.record else "Missing"
                info = label(f"{kind.title()} · {state}", "hint", True)
                info.setAlignment(Qt.AlignmentFlag.AlignCenter)
                if asset.sheet:
                    detail = f"{LOOKS[key[0]]} {kind} · {VERSIONS[version(asset.record)]} · {caption(asset.sheet)}"
                    info.setToolTip(detail)
                    info.setAccessibleName(detail + f" · {asset.sheet.frame_count} slots")
                layout.addWidget(info)
            self.grid.addWidget(card, 0, col)
            self.cards.append(card)
        self.play.setEnabled(bool(self._walks))
        self.direction.setEnabled(bool(self._walks))
        self.timer.timeout.connect(self._advance)
        self.direction.currentIndexChanged.connect(self._refresh_walks)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "cards"):
            cols = 6 if self.width() >= 940 else 3
            if getattr(self, "_columns", None) != cols:
                self._columns = cols
                for i, card in enumerate(self.cards):
                    self.grid.addWidget(card, *divmod(i, cols))

    def _toggle(self, playing):
        self.play.setText("Pause walks" if playing else "Play walks")
        if playing:
            self.timer.start()
        else:
            self.timer.stop()

    def _advance(self):
        self.step = (self.step + 1) % 4
        self._refresh_walks()

    def _refresh_walks(self):
        index = self.direction.currentIndex() * 4 + self.step
        for item, key in self._walks:
            item.setPixmap(self._thumb(key, index))
            item.setAccessibleName(f"{LOOKS[key[0]]} sprite #{index}")

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def _queue(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 3, 0, 0)
        layout.addWidget(label("Only fixes block artwork export. Review marks stay in this project.", "muted", True))
        if not self.checks:
            layout.addWidget(label("No artwork issues or flags. You can still review all slots or check the outfits in game.", wrap=True))
        self.rows = QVBoxLayout()
        layout.addLayout(self.rows)
        self.more = button("Show more", self._more_checks)
        layout.addWidget(self.more)
        self._more_checks()
        layout.addStretch()
        return page

    def _animations(self, document):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(label("Check motion separately from individual drawings. Shared outfits count once.",
                               "muted", True))
        self.performances = QListWidget()
        self.performances.setAccessibleName("Animation reviews across outfits")
        self.performances.setMinimumHeight(186)
        layout.addWidget(self.performances)
        select = button("Review animation…", self._review_performance)
        layout.addWidget(select, 0, Qt.AlignmentFlag.AlignRight)
        self.performances.itemActivated.connect(self._review_performance)
        pending = 0
        first = None
        for key, context in self.contexts.items():
            seen = checked_actions(document, self.assets[key], context)
            for a in context.actions:
                if not a.playable:
                    continue
                done = a.id in seen
                if not done:
                    pending += 1
                    if first is None:
                        first = self.performances.count()
                caption = "✓ Checked" if done else "Unchecked"
                title = (f"{caption}   ·   {LOOKS[key[0]]}   ·   {context.action_titles[a.id]}   ·   {a.steps} steps"
                         f"   ·   {'≈' if a.estimated else ''}{sum(a.preview.durations)/1000:g} s   ·   {a.source}")
                item = QListWidgetItem(title, self.performances)
                item.setToolTip(title)
                item.setData(Qt.ItemDataRole.UserRole, ("motion", key[0], a.id))
        self.performances.setCurrentRow(first or 0)
        self.tabs.addTab(page, f"Animations · {pending} left" if pending else "Animations ✓")

    def _review_performance(self):
        if item := self.performances.currentItem():
            self._finish(item.data(Qt.ItemDataRole.UserRole))

    def _more_checks(self):
        # One replacement can invalidate hundreds of individual lines.
        # Limit Qt widget construction without suppressing any links.
        start = self.rows.count()
        for check in self.checks[start:start+30]:
            frame = QFrame()
            frame.setObjectName("panel")
            row = QHBoxLayout(frame)
            row.setContentsMargins(10, 6, 10, 6)
            tone = {"Fix": "error", "Flagged": "warning", "Check": "warning", "Info": "info"}[check.priority]
            row.addWidget(_badge(check.priority, tone), 0, Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(label(check.message, wrap=True), 1)
            if check.comparison:
                key, expected, marked = check.comparison
                for caption_text, (i, facing) in (("Game", expected), ("Artist", marked)):
                    arrow = "" if facing is None else " →" if facing else " ←"
                    row.addWidget(self._preview(key, i))
                    row.addWidget(label(f"{caption_text}\n#{i}{arrow}", "hint"))
            if len(check.slots) > 1:
                targets = QComboBox()
                targets.setAccessibleName(f"Select a slot · {check.message}")
                for index in check.slots:
                    targets.addItem(_slot(index, check.action[2]), index)
                row.addWidget(targets)
                link = button(check.link, lambda _, a=check.action, t=targets:
                              self._finish((*a[:3], t.currentData())), "crumbJump")
                link.setAutoDefault(False)
            else:
                link = self._link(check.link, check.action)
            link.setAccessibleName(f"{check.link} · {check.message}")
            row.addWidget(link)
            self.rows.addWidget(frame)
        left = len(self.checks) - self.rows.count()
        self.more.setVisible(left > 0)
        self.more.setText(f"Show more · {left} remaining")

    def _pass(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 3, 0, 0)
        layout.addWidget(label("Shared sheets count once. Each group opens at the first unresolved slot.", "muted", True))
        for title, kind, start, stop in (("Walks", "sprite", 0, 16), ("Other poses and actions", "sprite", 16, None),
                                         ("Expressions in dialogue", "portrait", 0, None)):
            section = None
            for key in self.contexts:
                if key[1] != kind:
                    continue
                sheet = self.assets[key].sheet
                slots = range(start, min(stop or sheet.frame_count, sheet.frame_count))
                if not slots:
                    continue
                if section is None:
                    section = label(title.upper(), "eyebrow")
                    layout.addWidget(section)
                row = QHBoxLayout()
                remaining = [i for i in slots if self.marks[key].get(i) != "good"]
                row.addWidget(label(f"{LOOKS[key[0]]} · {_slot(start, kind)}–{_slot(slots[-1], kind)}"))
                row.addStretch()
                row.addWidget(label(f"{len(remaining)} left" if remaining else "Reviewed", "muted"))
                index = remaining[0] if remaining else start
                link = self._link(f"Open {_slot(index, kind)}", ("go", *key, index))
                link.setAccessibleName(f"Review {LOOKS[key[0]]} {title.lower()} from {_slot(index, kind)}")
                row.addWidget(link)
                layout.addLayout(row)
        if self.case:
            layout.addWidget(label("OUTFITS IN GAME", "eyebrow"))
            layout.addWidget(label(self.case["instructions"], wrap=True))
        else:
            layout.addWidget(label("Add Default artwork to start a review."))
        layout.addStretch()
        return page
