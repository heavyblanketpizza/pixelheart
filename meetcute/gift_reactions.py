"""Write gift replies alongside the other conversations, with one entry per occasion."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import uuid

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from meetcute_core.anchors import parse_studio_anchor
from meetcute_core.dialogue_codec import clean_story_snippet
from meetcute_core.dialogue_keys import build_trigger
from meetcute_core.dialogue_templates import MAX_DIALOGUES
from meetcute_core.exporting import DEFAULT_GIFT_REACTIONS, DIALOGUE_KEY
from meetcute_core.gift_defaults import SPECIAL_GIFT_IDS
from meetcute_core.gift_reactions import dialogue_lines, is_gift_dialogue, reaction_lines
from .craft_icons import taste_icon
from .dialogue_tools import CodecDialogueBridge, DialogueBoxPreview, EmotionBar, portrait_frames
from .widgets import button, card, label


_TASTES = ("love", "like", "neutral", "dislike", "hate")
_TASTE_TRIGGERS = dict(zip(_TASTES, ("AcceptGift_Loved", "AcceptGift_Liked", "AcceptGift_Neutral",
                                    "AcceptGift_Disliked", "AcceptGift_Hated")))
_BIRTHDAYS = {
    build_trigger({"occasion": "birthday_gift", "liked": True}): "Positive",
    build_trigger({"occasion": "birthday_gift", "liked": False}): "Negative",
}


class GiftReactionsPage(QWidget):
    """Taste replies live in gifts. Item and birthday replies keep their dialogue IDs."""
    changed = Signal()
    contextChanged = Signal()

    def __init__(self, project_window=None):
        super().__init__()
        self.project_window = project_window
        self._reactions = {}
        self._records = {}
        self._other_count = 0
        self._names = {}
        self._target = ("love", 0)
        self._lines = []
        self._loading = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 6, 0, 0)
        root.setSpacing(6)
        root.addWidget(label("Alternative replies rotate weekly, or yearly for birthdays. New box continues the same reply.",
                             "muted", True))
        self.split = split = QSplitter()
        split.setChildrenCollapsible(False)
        root.addWidget(split, 1)
        choices = QWidget()
        self._full_height = choices.maximumHeight()
        sidebar = QVBoxLayout(choices)
        sidebar.setContentsMargins(0, 0, 0, 0)
        sidebar.setSpacing(5)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a gift by name or ID…")
        self.search.setAccessibleName("Find a gift reaction")
        self.search.setToolTip("Search by name or item ID. You can also enter a game key such as AcceptGift_category_fruit.")
        self.search.setClearButtonEnabled(True)
        sidebar.addWidget(self.search)
        self.subjects = QListWidget()
        self.subjects.setAccessibleName("Gift tastes, birthdays and specific gifts")
        self.subjects.setMinimumWidth(168)
        self.subjects.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sidebar.addWidget(self.subjects, 1)
        split.addWidget(choices)

        self.editor, detail = card()
        detail.setContentsMargins(14, 10, 14, 10)
        detail.setSpacing(6)
        self.title = label("", "sectionTitle", True)
        detail.addWidget(self.title)
        self.status = label("", "hint", True)
        detail.addWidget(self.status)
        self.override_button = button("", self._open_override)
        self.override_button.hide()
        detail.addWidget(self.override_button)
        self.replies = QListWidget()
        self.replies.setObjectName("painterLayers")
        self.replies.setAccessibleName("Alternative replies")
        self.replies.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        detail.addWidget(self.replies)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.add_button = button("+ Add alternative", self.add, "primary")
        self.add_button.setAccessibleName("Add alternative reply")
        self.add_button.setToolTip("Add another possible reply to this gift")
        self.up_button = button("↑", lambda: self.move_reply(-1))
        self.down_button = button("↓", lambda: self.move_reply(1))
        for control, caption in ((self.up_button, "Move reply up"), (self.down_button, "Move reply down")):
            control.setAccessibleName(caption)
            control.setToolTip(caption)
        self.remove_button = button("Remove", self.remove, "danger")
        self.remove_button.setAccessibleName("Remove selected reply")
        actions.addWidget(self.add_button)
        actions.addWidget(self.up_button)
        actions.addWidget(self.down_button)
        actions.addStretch()
        actions.addWidget(self.remove_button)
        detail.addLayout(actions)
        self.text = QPlainTextEdit()
        self.text.setAccessibleName("Gift reply")
        self.text.setFixedHeight(88)
        self.text.setMinimumWidth(0)
        self.emotion_bar = EmotionBar(self.text, human_mode=True, allow_next_talk=False)
        self.emotion_bar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.emotion_bar.next_talk.hide()
        self.box = DialogueBoxPreview()
        self.dialogue_codec = CodecDialogueBridge(
            self.text,
            self.emotion_bar,
            self.box,
            allow_next_talk=False,
            on_canonical_changed=self._edit,
            parent=self,
        )
        self.raw_code_toggle = self.dialogue_codec.raw_toggle
        detail.addWidget(self.emotion_bar)
        detail.addWidget(self.dialogue_codec.raw_banner)
        detail.addWidget(self.text)
        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(6)
        meta_row.addWidget(self.dialogue_codec.box_mood_summary, 1)
        meta_row.addWidget(self.raw_code_toggle, 0, Qt.AlignmentFlag.AlignRight)
        detail.addLayout(meta_row)
        self.problem = label("", "badge", True)
        self.problem.setProperty("tone", "error")
        detail.addWidget(self.problem)
        detail.addWidget(self.box)
        detail.addStretch()
        split.addWidget(self.editor)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        split.setSizes([214, 630])

        self.subjects.currentRowChanged.connect(self._choose_subject)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self.text.setFocus)
        self.replies.currentRowChanged.connect(self._choose_reply)
        self.text.textChanged.connect(self._edit)
        self.text.cursorPositionChanged.connect(self._cursor_moved)
        self.refresh_catalog()

    def minimumSizeHint(self):
        # Allow the scroll area to shrink before the two columns stack.
        hint = super().minimumSizeHint()
        hint.setWidth(min(320, hint.width()))
        return hint

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_editor()

    def _fit_editor(self):
        stacked = self.width() < 502
        orientation = Qt.Orientation.Vertical if stacked else Qt.Orientation.Horizontal
        if self.split.orientation() != orientation:
            self.split.setOrientation(orientation)
            self.split.widget(0).setMaximumHeight(168 if stacked else self._full_height)
            self.split.setSizes([168, 550] if stacked else [214, 630])
        compact = self.width() < 594
        self.add_button.setText("+ Reply" if compact else "+ Add alternative")
        self.search.setPlaceholderText("Find a gift…" if compact else "Find a gift by name or ID…")

    def load(self, gifts, dialogues):
        self._reactions = deepcopy(gifts.get("reactions") or {})
        self._records = {}
        self._other_count = 0
        # A project may contain duplicate game keys. Keep them individually
        # editable until the author has resolved the conflict.
        seen = Counter()
        for row in dialogues:
            if is_gift_dialogue(row):
                key = row["trigger"].strip()
                self._records[key, seen[key]] = deepcopy(row)
                seen[key] += 1
            else:
                self._other_count += 1
        self.refresh_catalog()

    def dump_reactions(self):
        return deepcopy(self._reactions)

    def dump_dialogues(self):
        return deepcopy(list(self._records.values()))

    @property
    def dialogue_count(self):
        return len(self._records)

    def refresh_catalog(self):
        window = self.project_window
        if hasattr(getattr(window, "gifts", None), "item_names"):
            self._names = {key if key.startswith("(") else "(O)" + key: name
                           for key, name in window.gifts.item_names().items()}
        elif hasattr(getattr(window, "dialogue", None), "gift_items"):
            self._names = dict(window.dialogue.gift_items())
        self._filter()

    def select_taste(self, taste):
        return self._select((taste, 0))

    def select_gift(self, item_id):
        if item_id not in self._names and "(O)" + item_id in self._names:
            item_id = "(O)" + item_id
        return self._select((build_trigger({"occasion": "gift", "item": item_id}), 0))

    def select_dialogue(self, record_id):
        for target, row in self._records.items():
            if row["id"] == record_id:
                return self._select(target)
        return False

    def _select(self, target):
        self.search.clear()
        if target not in self._indices:
            return False
        self.subjects.setCurrentRow(self._indices[target])
        if self.isVisible():
            self.text.setFocus()
        return True

    def _values(self, target):
        key, _ = target
        if key in _TASTES:
            lines = reaction_lines(self._reactions.get(key, []))
            return [] if len(lines) == 1 and not lines[0].strip() else list(lines)
        record = self._records.get(target)
        return dialogue_lines(record) if record else []

    def _name(self, key):
        if key in _TASTES:
            return key.title()
        if key in _BIRTHDAYS:
            return _BIRTHDAYS[key]
        return self._names.get(key.removeprefix("AcceptGift_"), key)

    def _caption(self, target):
        key, number = target
        text = self._name(key)
        if self._counts[key] > 1:
            text += f" ({number + 1})"
        count = len(self._values(target))
        if count:
            return text + f" · {count} " + ("reply" if count == 1 else "replies")
        return text + " · Default" if key in _TASTES else text

    def _filter(self, *_):
        query = self.search.text().strip().casefold()
        item_tooltip = getattr(getattr(self.project_window, "gifts", None), "item_tooltip", None)
        self._counts = Counter(key for key, _ in self._records)
        specific = dict.fromkeys(key for key, _ in self._records if key.startswith("AcceptGift_("))
        custom = dict.fromkeys(key for key, _ in self._records if key not in _BIRTHDAYS and key not in specific)
        for item_id in self._names:
            specific.setdefault("AcceptGift_" + item_id)
        # Projects can refer to custom items outside the currently loaded catalogue.
        raw = self.search.text().strip()
        if raw.startswith("(O)") and len(raw) > 3:
            trigger = "AcceptGift_" + raw
            if (len(trigger) <= 120 and DIALOGUE_KEY.fullmatch(trigger)
                    and not any(k.casefold() == trigger.casefold() for k in specific)):
                specific[trigger] = None
        elif (is_gift_dialogue({"trigger": raw}) and len(raw) <= 120 and DIALOGUE_KEY.fullmatch(raw)
              and raw not in specific and raw not in _BIRTHDAYS):
            custom.setdefault(raw)
        groups = (("By taste", _TASTES), ("Birthday", _BIRTHDAYS), ("Game keys", custom), ("Specific gifts", specific))
        self._indices = {}
        with QSignalBlocker(self.subjects):
            self.subjects.clear()
            for heading, keys in groups:
                first = True
                for key in keys:
                    if query and query not in (self._name(key) + " " + key + " " + heading).casefold():
                        continue
                    if first:
                        header = QListWidgetItem(heading, self.subjects)
                        header.setFlags(Qt.ItemFlag.NoItemFlags)
                        font = header.font()
                        font.setBold(True)
                        header.setFont(font)
                        first = False
                    for number in range(max(1, self._counts[key])):
                        target = key, number
                        self._indices[target] = self.subjects.count()
                        item = QListWidgetItem(self._caption(target), self.subjects)
                        item.setData(Qt.ItemDataRole.UserRole, target)
                        if key in _TASTES:
                            item.setIcon(taste_icon(key))
                        if item_tooltip and key.startswith("AcceptGift_(O)"):
                            item.setToolTip(item_tooltip(key.removeprefix("AcceptGift_(O)")))
                        else:
                            item.setToolTip(self._name(key) if key in _TASTES else f"{self._name(key)} · {key}")
            index = self._indices.get(self._target, next(iter(self._indices.values()), -1))
            self.subjects.setCurrentRow(index)
        self._choose_subject(index)

    def _choose_subject(self, index):
        item = self.subjects.item(index)
        target = item.data(Qt.ItemDataRole.UserRole) if item else None
        self.editor.setEnabled(bool(target))
        if not target:
            self.title.setText("No matching gifts")
            self.status.setText("Try a different name or an item ID like (O)309.")
            self._target = None
            self._lines = []
            self._show_replies()
            return
        target = tuple(target)
        position = self.replies.currentRow() if self._target == target else 0
        self._target = target
        key, _ = target
        title = self._name(key)
        if key in _TASTES:
            title = f"By taste · {title}"
        elif key in _BIRTHDAYS:
            title = f"Birthday · {title}"
        elif key.removeprefix("AcceptGift_") in self._names:
            title = f"When given {title}"
        self.title.setText(title)
        self._lines = self._values(target) or [""]
        self._show_replies(position)

    def _override(self, taste):
        # Stardew checks imported dialogue before the NPCGiftTastes fallback.
        for trigger in (_TASTE_TRIGGERS.get(taste), "AcceptGift"):
            if (trigger, 0) in self._records:
                return trigger
        return None

    def _open_override(self):
        if self._target and (trigger := self._override(self._target[0])):
            self._select((trigger, 0))

    def _fallback(self):
        if not self._target:
            return ""
        key, _ = self._target
        if key in _TASTES:
            return DEFAULT_GIFT_REACTIONS[key]
        gifts = getattr(self.project_window, "gifts", None)
        if key.startswith("AcceptGift_(O)") and hasattr(gifts, "effective_memberships"):
            item_id = key.removeprefix("AcceptGift_(O)")
            taste = "love" if item_id in SPECIAL_GIFT_IDS else gifts.effective_memberships().get(item_id)
            if override := self._override(taste):
                return self._values((override, 0))[0]
            if taste in _TASTES:
                values = self._values((taste, 0))
                return next((line for line in values if line.strip()), DEFAULT_GIFT_REACTIONS[taste])
        return ""

    def _snippet(self, index):
        text = clean_story_snippet(self._lines[index], max_len=64)
        return f"{index + 1}.  {text or 'New reply'}"

    def _show_replies(self, position=0):
        with QSignalBlocker(self.replies):
            self.replies.clear()
            self.replies.addItems([self._snippet(i) for i in range(len(self._lines))])
            self.replies.setCurrentRow(max(0, min(position, len(self._lines) - 1)) if self._lines else -1)
        self._choose_reply(self.replies.currentRow())

    def _choose_reply(self, index):
        if (0 <= index < len(self._lines) - 1 and not self._lines[-1]
                and len(self._lines) > len(self._values(self._target))):
            # Leaving an unwritten alternative cancels just that draft.
            self._lines.pop()
            with QSignalBlocker(self.replies):
                self.replies.takeItem(len(self._lines))
        self.dialogue_codec.load_canonical(self._lines[index] if index >= 0 else "")
        self.emotion_bar.sync_active()
        self._update_controls()
        self.update_preview(reset_page=True)
        if not self._loading:
            self.contextChanged.emit()

    def _update_controls(self):
        index = self.replies.currentRow()
        self.problem.hide()
        self.override_button.hide()
        self.replies.setVisible(len(self._lines) > 1)
        if not self._target or index < 0:
            self.text.setPlaceholderText("")
            return
        key, _ = self._target
        stored = self._values(self._target)
        empty = not stored
        everyday = getattr(getattr(self.project_window, "dialogue", None), "records", None)
        other_count = len(everyday) if everyday is not None else self._other_count
        at_limit = key not in _TASTES and empty and len(self._records) + other_count >= MAX_DIALOGUES
        complete = all(line.strip() for line in self._lines)
        self.add_button.setEnabled(complete)
        self.remove_button.setEnabled(not empty)
        self.up_button.setEnabled(index > 0 and complete)
        self.down_button.setEnabled(index + 1 < len(self._lines) and complete)
        self.dialogue_codec.set_enabled(not at_limit)
        if len(self._lines) > 1:
            rows = min(3, len(self._lines))
            self.replies.setFixedHeight(rows * self.replies.sizeHintForRow(0) + 2 * self.replies.frameWidth())
        self.text.setPlaceholderText("Write their reply…" if empty else "Write another reply…")
        if empty:
            if key in _TASTES:
                self.status.setText("Previewing the default reply. Write your own to replace it.")
            elif key in _BIRTHDAYS:
                self.status.setText("Leave blank to use the game's birthday dialogue.")
            else:
                self.status.setText("Uses their usual gift reaction until you write a reply for this item.")
        else:
            self.status.setText(f"Reply {index + 1} of {len(self._lines)}" if len(self._lines) > 1
                                else "Add an alternative to vary their reply.")
        text = self._lines[index]
        maximum = 2000 if key in _TASTES else 8000
        errors = []
        if at_limit:
            errors.append(f"The project already has {MAX_DIALOGUES} dialogue entries.")
        if self._counts[key] > 1:
            errors.append("Duplicate gift reaction. Keep one entry and move extra replies into its alternatives.")
        if key in _TASTES and (override := self._override(key)):
            self.status.setText(f"Stardew uses {override} before this fallback reply.")
            self.override_button.setText(f"Edit {override}")
            self.override_button.show()
        if key in _TASTES and "/" in text:
            errors.append("Remove '/' from this reply. The game uses it to separate tastes.")
        if "{{" in text:
            errors.append("Content Patcher tokens are unavailable in dialogue.")
        if len(text) > maximum:
            errors.append(f"Shorten this reply to {maximum} characters.")
        if not text.strip() and index < len(stored):
            errors.append("Write a reply or remove it to avoid an empty line.")
        self.problem.setText(" ".join(errors))
        self.problem.setVisible(bool(errors))

    def add(self):
        if not self._target:
            return
        # An untouched alternative is only a draft. Browsing or opening the
        # editor must never add empty replies to the project.
        if all(line.strip() for line in self._lines):
            self._lines.append("")
            self._show_replies(len(self._lines) - 1)
        self.text.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_editor()
        self._update_controls()
        self.update_preview()

    def move_reply(self, offset):
        index = self.replies.currentRow()
        new = index + offset
        if index < 0 or not 0 <= new < len(self._lines) or not all(line.strip() for line in self._lines):
            return
        self._lines.insert(new, self._lines.pop(index))
        self._store()
        self._show_replies(new)
        self.changed.emit()

    def remove(self):
        index = self.replies.currentRow()
        if index < 0 or not self._target:
            return
        self._lines.pop(index)
        if index >= len(self._values(self._target)):
            self._show_replies(index - 1)
            return
        self._store()
        if not self._lines:
            self._filter()
        else:
            self._show_replies(index)
        self.changed.emit()

    def _edit(self):
        index = self.replies.currentRow()
        if self._loading or not self._target or index < 0:
            return
        self._lines[index] = self.dialogue_codec.sync_from_editor()
        self._store()
        self.replies.item(index).setText(self._snippet(index))
        self._update_controls()
        self.update_preview(cursor=self.text.textCursor().position())
        self.changed.emit()
        self.contextChanged.emit()

    def _store(self):
        key, _ = self._target
        lines = self._lines
        if key in _TASTES:
            if not lines or (len(lines) == 1 and not lines[0].strip()):
                self._reactions.pop(key, None)
            else:
                self._reactions[key] = lines[0] if len(lines) == 1 else list(lines)
        elif not lines:
            del self._records[self._target]
            self._records = {(trigger, i - 1 if trigger == key and i > self._target[1] else i): row
                             for (trigger, i), row in self._records.items()}
        else:
            if self._target not in self._records:
                self._records[self._target] = {"id": str(uuid.uuid4()), "trigger": key}
            row = self._records[self._target]
            row["text"] = lines[0]
            if len(lines) > 1:
                row["alternatives"] = lines[1:]
            else:
                row.pop("alternatives", None)
        self.subjects.currentItem().setText(self._caption(self._target))

    def set_portrait(self, path):
        frames = portrait_frames(path)
        self.emotion_bar.set_portraits(frames)
        self.box.set_portraits(frames)

    def canonical_text(self) -> str:
        return self.dialogue_codec.canonical_text()

    def update_preview(self, *, reset_page=False, cursor=None):
        document = getattr(self.project_window, "document", {})
        name = document.get("character", {}).get("name", "")
        fallback = ""
        if self._target and not self._values(self._target):
            fallback = self._fallback()
        self.dialogue_codec.update_preview(
            name=name,
            reset_page=reset_page,
            cursor_pos=cursor,
            fallback_text=fallback,
            newline_as_box=True,
        )

    def _cursor_moved(self):
        self.dialogue_codec.follow_cursor(newline_as_box=True)

    def workspace_context_fragment(self) -> dict:
        key = self._target[0] if self._target else ""
        label_text = self.title.text() if self._target else ""
        authored_tastes = sum(1 for taste in _TASTES if self._values((taste, 0)))
        return {
            "selected_dialogue_key": key,
            "selected_dialogue_label": label_text,
            "dialogue_coverage": f"{authored_tastes}/5 tastes · {len(self._records)} specific",
        }

    def focus_anchor(self, anchor) -> bool:
        parsed = parse_studio_anchor(anchor) if isinstance(anchor, str) else anchor
        if parsed is None:
            return False
        valid = (
            (parsed.scheme == "dialogue" and parsed.subtab == "gift_reactions")
            or (parsed.scheme == "gifts" and parsed.action == "reaction")
        )
        if not valid:
            return False
        target = (parsed.target_id or "").strip()
        matched = True
        if target:
            folded = target.casefold()
            if folded in _TASTES:
                matched = self.select_taste(folded)
            elif self.select_dialogue(target):
                matched = True
            elif (target, 0) in self._indices:
                matched = self._select((target, 0))
            elif target.startswith("AcceptGift_"):
                if not self._select((target, 0)):
                    matched = self.select_gift(target.removeprefix("AcceptGift_"))
                else:
                    matched = True
            else:
                matched = self.select_gift(target)
        reply_param = parsed.param("reply")
        if matched and reply_param.isdigit():
            reply_idx = int(reply_param)
            if 0 <= reply_idx < self.replies.count():
                self.replies.setCurrentRow(reply_idx)
        return matched

    def refresh_from_external_edit(self, document, *, project_file=None, game_root=None, receipt=None) -> None:
        del project_file, game_root
        prev_target = self._target
        prev_reply = self.replies.currentRow()
        prev_scroll = self.subjects.verticalScrollBar().value()

        character = document.get("character", {}) if isinstance(document, dict) and isinstance(document.get("character"), dict) else (document if isinstance(document, dict) else {})
        gifts = character.get("gifts", {}) if isinstance(character, dict) else {}
        dialogues = character.get("dialogues", []) if isinstance(character, dict) else []
        if not isinstance(gifts, dict):
            gifts = {}
        if not isinstance(dialogues, list):
            dialogues = []

        self._loading = True
        try:
            self.load(gifts, dialogues)
            if prev_target in self._indices:
                self.subjects.setCurrentRow(self._indices[prev_target])
                if 0 <= prev_reply < self.replies.count():
                    self.replies.setCurrentRow(prev_reply)
            self.subjects.verticalScrollBar().setValue(prev_scroll)
            if isinstance(receipt, dict) and receipt.get("anchor"):
                self.focus_anchor(str(receipt["anchor"]))
        finally:
            self._loading = False
        self.contextChanged.emit()
