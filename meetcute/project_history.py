"""Route the main workspace's editing controls through one project history."""

from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QDialog, QLineEdit, QPlainTextEdit, QTextEdit, QWidget,
)
from shiboken6 import isValid

from meetcute_core.project_history import ProjectHistory
from .dialogue_tools import TriggerPicker
from .location_picker import MapSelector


_AUTO_MERGE = object()
_TEXT_EDITORS = (QLineEdit, QPlainTextEdit, QTextEdit)


class ProjectHistoryController(QObject):
    """Own project actions while leaving independent modal draft editors alone.

    The window supplies project_snapshot(), restore_project_snapshot(snapshot),
    and project_history_context(). Live project dialogs may opt in with the
    ``projectHistoryLive`` property; Home settings are recognized directly.
    """

    TYPING_GROUP_SECONDS = 1.0

    def __init__(self, window, *, defer_hooks=False):
        super().__init__(window)
        self.window = window
        self.history = ProjectHistory({})
        self.undo_action = self.redo_action = None
        self._ready = self._restoring = False
        self._typing_editor = None
        self._gesture_key = None
        self._last_recorded_at = None
        self._typing_timer = QTimer(self)
        self._typing_timer.setSingleShot(True)
        self._typing_timer.timeout.connect(self._finish_typing_event)
        self._attached = False
        self._detached = False
        self._focus_connection = None
        if not defer_hooks:
            self.attach()

    def attach(self):
        """Install application-level undo/typing hooks idempotently."""
        if self._attached or self._detached:
            return
        application = QApplication.instance()
        if application is not None:
            application.installEventFilter(self)
            self._focus_connection = application.focusChanged.connect(self._focus_changed)
            self._attached = True

    def detach(self):
        """Remove application-level hooks and stop timers when the owning window closes."""
        if self._detached:
            return
        self._detached = True
        self._typing_timer.stop()
        self._typing_editor = None
        self._gesture_key = None
        if self._focus_connection:
            QObject.disconnect(self._focus_connection)
        self._focus_connection = None
        if self._attached:
            application = QApplication.instance()
            if application is not None:
                application.removeEventFilter(self)
            self._attached = False

    def install_actions(self, edit_menu):
        for name, standard, callback in (
            ("undo", QKeySequence.StandardKey.Undo, self.undo),
            ("redo", QKeySequence.StandardKey.Redo, self.redo),
        ):
            action = QAction("&" + name.title(), self.window)
            action.setObjectName("project" + name.title())
            action.setShortcuts(QKeySequence.keyBindings(standard))
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            action.triggered.connect(callback)
            edit_menu.addAction(action)
            setattr(self, name + "_action", action)
        self.sync()

    def reset(self, snapshot):
        self.history.reset(snapshot)
        self._ready = True
        self.close_group()
        self.sync()

    def record(self, snapshot, merge_key=_AUTO_MERGE):
        if self._restoring or getattr(self.window, "loading", False):
            return False
        if not self._ready:
            self.reset(snapshot)
            return False
        if merge_key is _AUTO_MERGE:
            merge_key = self._typing_merge_key()
        now = time.monotonic()
        if (self._gesture_key is None and self._last_recorded_at is not None
                and now - self._last_recorded_at > self.TYPING_GROUP_SECONDS):
            self.history.close_group()
        changed = self.history.record(snapshot, merge_key=merge_key)
        if changed:
            self._last_recorded_at = now if merge_key is not None else None
        self.sync()
        if changed:
            self._notify_edit()
        return changed

    def record_current(self, merge_key=_AUTO_MERGE):
        return self.record(self.window.project_snapshot(), merge_key=merge_key)

    def close_group(self, *_):
        self.history.close_group()
        self._gesture_key = None
        self._last_recorded_at = None
        self._typing_timer.stop()
        self._finish_typing_event()

    @property
    def gesture_open(self):
        """Whether a pointer gesture is still adding to one undo step."""
        return self._gesture_key is not None and self._gesture_key[0] == "gesture"

    def mark_clean(self, snapshot):
        """Record an automatic save without starting a fresh history."""
        self.history.mark_clean(snapshot)
        self.sync()

    def _notify_edit(self):
        edited = getattr(self.window, "project_edited", None)
        if edited is not None:
            edited()

    def begin_gesture(self, key):
        """Group live updates until a pointer gesture finishes or loses focus."""
        self.close_group()
        self._gesture_key = ("gesture", key)

    def end_gesture(self, *_):
        self.close_group()

    def _restore(self, direction):
        self.close_group()
        if self._restoring or getattr(self.window, "loading", False):
            return False
        snapshot = getattr(self.history, direction)()
        if snapshot is None:
            self.sync()
            return False
        self._restoring = True
        reverse = "redo" if direction == "undo" else "undo"
        try:
            restored = self.window.restore_project_snapshot(snapshot)
            if restored is False:
                getattr(self.history, reverse)()
                return False
        except Exception:
            getattr(self.history, reverse)()
            raise
        finally:
            self._restoring = False
            self.sync()
        self._notify_edit()
        return True

    def undo(self):
        return self._restore("undo")

    def redo(self):
        return self._restore("redo")

    def _workspace_active(self):
        check = getattr(self.window, "workspace_active", None)
        return bool(check()) if callable(check) else True

    def sync(self):
        active = self._workspace_active()
        if self.undo_action is not None:
            self.undo_action.setEnabled(active and self._ready and self.history.can_undo)
            self.redo_action.setEnabled(active and self._ready and self.history.can_redo)
        self._hide_local_controls()
        if self._ready:
            self.window.dirty = self.history.is_dirty or getattr(self.window, "_external_dirty", False)
            self.window.update_title()

    def _hide_local_controls(self):
        window = self.window
        owners = [(getattr(window, "gifts", None), "undo_preset_button"),
                  (getattr(window, "world", None), "undo_remove_button")]
        life = getattr(window, "life", None)
        owners.extend((editor, "undo") for editor in getattr(life, "editors", {}).values())
        for owner, name in owners:
            button = getattr(owner, name, None)
            if isinstance(button, QWidget) and isValid(button):
                button.hide()

    def _focus_changed(self, before, after):
        if self._belongs_to_project(before) or self._belongs_to_project(after):
            self.close_group()

    def _belongs_to_project(self, widget):
        if not isValid(self.window) or not isinstance(widget, QWidget) or not isValid(widget):
            return False

        top = QWidget.window(widget)
        if top is self.window:
            return True
        owner = top.parentWidget()
        while owner is not None and owner is not self.window:
            owner = owner.parentWidget()
        if owner is not self.window:
            return False
        if isinstance(top, QDialog):
            settings = getattr(getattr(self.window, "world", None), "settings_dialog", None)
            return top is settings or bool(top.property("projectHistoryLive"))
        return False

    def _text_editor(self, widget):
        while isinstance(widget, QWidget):
            if isinstance(widget, _TEXT_EDITORS):
                return widget
            if widget is self.window or isinstance(widget, QDialog):
                break
            widget = widget.parentWidget()
        return None

    def _transient_text(self, editor):
        ancestor = editor
        while isinstance(ancestor, QWidget):
            if ancestor.property("projectHistoryTransient"):
                return True
            if getattr(ancestor, "search", None) is editor:
                return True
            if isinstance(ancestor, MapSelector) and ancestor.combo.lineEdit() is editor:
                return True
            if isinstance(ancestor, TriggerPicker) and ancestor.gift.lineEdit() is editor:
                return True
            if isinstance(ancestor, QAbstractSpinBox) and ancestor.lineEdit() is editor:
                if editor.isModified():
                    clean = ancestor.cleanText() if hasattr(ancestor, "cleanText") else editor.text().strip()
                    committed = ancestor.textFromValue(ancestor.value()) if hasattr(ancestor, "textFromValue") else ancestor.text()
                    if clean != committed:
                        return True
            if ancestor is self.window:
                break
            ancestor = ancestor.parentWidget()
        return False

    def _routes_undo(self, widget):
        if not self._workspace_active() or not self._belongs_to_project(widget):
            return False
        editor = self._text_editor(widget)
        return editor is None or not self._transient_text(editor)

    def _finish_typing_event(self):
        self._typing_editor = None

    def _begin_typing_event(self, editor):
        self._typing_editor = editor
        self._typing_timer.start(0)

    def _typing_merge_key(self):
        if self._gesture_key is not None:
            return self._gesture_key
        editor = self._typing_editor
        if editor is None or not isValid(editor) or not self._routes_undo(editor):
            return None
        if self._text_editor(QApplication.focusWidget()) is not editor:
            return None
        context = self.window.project_history_context()
        return ("typing", id(editor), context)

    @staticmethod
    def _undo_direction(event):
        if event.matches(QKeySequence.StandardKey.Undo):
            return "undo"
        if event.matches(QKeySequence.StandardKey.Redo):
            return "redo"
        return None

    @staticmethod
    def _find_standard_action(actions, name, standard):
        bindings = set(QKeySequence.keyBindings(standard))
        for action in actions:
            if action.isSeparator():
                continue
            shortcut = action.shortcut()
            if not shortcut.isEmpty() and shortcut in bindings:
                return action
            label = action.text().replace("&", "").split("\t")[0].strip().casefold()
            if label == name:
                return action
        return None

    def _text_context_menu(self, editor, event):
        menu = editor.createStandardContextMenu()
        actions = menu.actions()
        for direction, standard in (
            ("undo", QKeySequence.StandardKey.Undo),
            ("redo", QKeySequence.StandardKey.Redo),
        ):
            native = self._find_standard_action(actions, direction, standard)
            if native is None:
                continue
            shortcut = QKeySequence(standard).toString(QKeySequence.SequenceFormat.NativeText)
            action = QAction(direction.title() + "\t" + shortcut, menu)
            action.setEnabled(getattr(self.history, "can_" + direction))
            action.triggered.connect(getattr(self, direction))
            menu.insertAction(native, action)
            menu.removeAction(native)
        try:
            menu.exec(event.globalPos())
        finally:
            if isValid(menu):
                menu.deleteLater()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.ShortcutOverride,
                        QEvent.Type.KeyPress, QEvent.Type.InputMethod, QEvent.Type.ContextMenu):
            return super().eventFilter(watched, event)
        if not isinstance(watched, QWidget) or not self._belongs_to_project(watched):
            return super().eventFilter(watched, event)
        if kind == QEvent.Type.MouseButtonPress:
            self.close_group()
        if kind in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            direction = self._undo_direction(event)
            if direction and self._routes_undo(watched):
                if kind == QEvent.Type.KeyPress:
                    getattr(self, direction)()
                event.accept()
                return True
            if kind == QEvent.Type.KeyPress:
                editor = self._text_editor(watched)
                typing = (editor is not None and not editor.isReadOnly() and not self._transient_text(editor)
                          and not event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)
                          and (bool(event.text()) or event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete))
                          and event.key() not in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab, Qt.Key.Key_Return, Qt.Key.Key_Enter))
                if typing:
                    self._begin_typing_event(editor)
                else:
                    self.close_group()
        elif kind == QEvent.Type.InputMethod:
            editor = self._text_editor(watched)
            if editor is not None and not editor.isReadOnly() and not self._transient_text(editor):
                self._begin_typing_event(editor)
        elif kind == QEvent.Type.ContextMenu:
            editor = self._text_editor(watched)
            if self._workspace_active() and editor is not None and not editor.isReadOnly() and not self._transient_text(editor):
                self.close_group()
                self._text_context_menu(editor, event)
                event.accept()
                return True
        return super().eventFilter(watched, event)
