"""Name-first actor selection with an explicit custom-ID option."""
from PySide6.QtWidgets import QSizePolicy

from meetcute_core.birthdays import birthdays_on
from .location_picker import MapSelector


def vanilla_actors():
    return sorted({name for season in ("spring", "summer", "fall", "winter") for day in range(1, 29) for name in birthdays_on(season, day)})


class ActorSelector(MapSelector):
    def __init__(self, default="$npc", *, cast_only=False, parent=None):
        self.cast_only = cast_only
        super().__init__(default, compact=True, parent=parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.setAccessibleName("Scene character")
        self.combo.setAccessibleName("Choose a scene character")
        self.combo.lineEdit().setPlaceholderText("Search character names")
        self.custom.setAccessibleName("Custom character internal name")
        self.custom.setPlaceholderText("Exact internal name from another mod")
        self.custom.setMaxLength(192)
        self.set_options([("Your character", "$npc"), ("Farmer", "farmer"), *[(name, name) for name in vanilla_actors()]])

    def maxLength(self):
        return self.custom.maxLength()

    def set_options(self, options):
        options = list(options)
        if options == getattr(self, "_options", None):
            return
        self._options = options
        before = self._value
        self._loading = True
        self.combo.blockSignals(True)
        self.combo.clear()
        seen = set()
        for caption, identity in options:
            if identity not in seen:
                self.combo.addItem(caption, identity)
                seen.add(identity)
        if self.cast_only:
            self.custom_index = -1
        else:
            self.combo.addItem("Other mod character…", None)
            self.custom_index = self.combo.count() - 1
        self.combo.blockSignals(False)
        self._loading = False
        self.set_value(before)

    def set_value(self, identity):
        self._loading = True
        self._value = str(identity)
        if self.cast_only and hasattr(self, "_options"):


            blocked = self.combo.blockSignals(True)
            while self.combo.count() > len({identity for _, identity in self._options}):
                self.combo.removeItem(self.combo.count() - 1)
            if self.combo.findData(identity) < 0:
                self.combo.addItem(f"{identity or 'No character'} · missing from cast", identity)
            self.combo.blockSignals(blocked)
        index = self.combo.findData(identity)
        if index < 0 and not self.cast_only:
            self.custom.setText(str(identity))
        target = index if index >= 0 else self.custom_index
        self.combo.setCurrentIndex(target)
        self._restore_label()
        self._render()
        self._loading = False

    def _render(self):
        self.custom.setVisible(not self.cast_only and self.custom_index >= 0 and self.combo.currentIndex() == self.custom_index)
        self.hint.hide()
        self.combo.setToolTip("Choose someone in this scene. Add other characters in the Cast tab first." if self.cast_only else "Choose the farmer, a villager, or a character supplied by another mod.")
        self.custom.setToolTip("Use the exact internal character name supplied by the other mod, and declare that mod as a dependency.")
