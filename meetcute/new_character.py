"""A tiny, friendly first step: what should the valley call them, and how would you like to start?"""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QVBoxLayout, QWidget,
)

from meetcute_core.starters import STARTERS, starter_by_id
from .craft_icons import season_emblem_pixmap
from .pixel_widgets import StepMedallion
from .widgets import button, label


def _starter_highlights(starter):
    if starter.id == "blank":
        return "Tip: Pick an archetype above to prefill an open birthday, gift tastes, and 8 voice lines."
    parts = []
    if starter.occupation:
        parts.append(starter.occupation)
    if starter.dialogues:
        parts.append(f"{len(starter.dialogues)} voice lines")
    if starter.schedule:
        parts.append(f"{len(starter.schedule)} daily stops")
    if starter.gifts.get("love"):
        parts.append("Loved & liked gifts")
    return " · ".join(parts)


class NewCharacterDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New character")
        self.setMinimumWidth(480)
        self.resize(540, 510)
        self._season = "spring"
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 24, 26, 22)
        root.setSpacing(14)
        header = QVBoxLayout()
        header.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(10)
        self.header_medallion = StepMedallion("identity", size=32)
        self.header_medallion.set_state("next")
        title_row.addWidget(self.header_medallion, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(label("A new face in the valley", "title", True), 1, Qt.AlignmentFlag.AlignVCenter)
        header.addLayout(title_row)
        header.addWidget(label("Give them a name and pick a starting point. You can change everything later.", "muted", True))
        root.addLayout(header)
        self.name_field = QLineEdit()
        self.name_field.setMaxLength(64)
        self.name_field.setPlaceholderText("What should the valley call them?")
        self.name_field.setAccessibleName("Character name")
        root.addWidget(self.name_field)

        starter_section = QVBoxLayout()
        starter_section.setSpacing(6)
        starter_section.addWidget(label("STARTING POINT", "eyebrow"))
        self.starter_combo = QComboBox()
        self.starter_combo.setAccessibleName("Starting point")
        for starter in STARTERS:
            self.starter_combo.addItem(starter.name, starter.id)
        blank_index = self.starter_combo.findData("blank")
        if blank_index >= 0:
            self.starter_combo.setCurrentIndex(blank_index)
        starter_section.addWidget(self.starter_combo)
        starter_section.addSpacing(2)

        preview = QFrame()
        preview.setObjectName("panel")
        preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        preview.setMinimumHeight(138)
        self.starter_preview = preview
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(14, 12, 14, 12)
        preview_layout.setSpacing(6)
        self.starter_summary = label("", "muted", True)
        self.starter_summary.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.starter_birthday_row = QWidget()
        birthday_layout = QHBoxLayout(self.starter_birthday_row)
        birthday_layout.setContentsMargins(0, 0, 0, 0)
        birthday_layout.setSpacing(6)
        self.season_icon = QLabel()
        self.season_icon.setFixedSize(16, 16)
        self.season_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        birthday_layout.addWidget(self.season_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.starter_birthday = label("", "hint", True)
        birthday_layout.addWidget(self.starter_birthday, 1, Qt.AlignmentFlag.AlignVCenter)
        self.starter_highlights = label("", "hint", True)
        self.starter_highlights.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        preview_layout.addWidget(self.starter_summary)
        preview_layout.addWidget(self.starter_birthday_row)
        preview_layout.addWidget(self.starter_highlights)
        preview_layout.addStretch(1)
        starter_section.addWidget(preview)
        root.addLayout(starter_section)

        options = QVBoxLayout()
        options.setSpacing(6)
        self.romance = QCheckBox("Open to romance")
        self.romance.setChecked(True)
        options.addWidget(self.romance)
        self.open_designer_checkbox = QCheckBox("Open AI designer right away")
        self.open_designer_checkbox.setChecked(False)
        self.open_designer_checkbox.setToolTip("Open the AI designer dock beside your new character to co-write right away.")
        options.addWidget(self.open_designer_checkbox)
        root.addLayout(options)

        root.addStretch()
        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addStretch()
        actions.addWidget(button("Cancel", self.reject))
        self.create_button = button("Create", self.accept, "primary")
        self.create_button.setDefault(True)
        actions.addWidget(self.create_button)
        root.addLayout(actions)
        self.name_field.textChanged.connect(self._validate)
        self.starter_combo.currentIndexChanged.connect(self._update_starter_preview)
        self._update_starter_preview()
        self._validate()
        self.name_field.setFocus()

    def _validate(self):
        self.create_button.setEnabled(bool(self.name_field.text().strip()))

    def _sync_season_icon(self, season):
        normalized = str(season or "spring").strip().lower()
        if normalized not in ("spring", "summer", "fall", "winter"):
            normalized = "spring"
        self._season = normalized
        dpr = max(1.0, float(self.season_icon.devicePixelRatioF()))
        self.season_icon.setPixmap(season_emblem_pixmap(normalized, 16, dpr))
        self.season_icon.setProperty("season", normalized)
        self.season_icon.setAccessibleName(f"{normalized.title()} season")
        self.season_icon.setToolTip(normalized.title())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            self._sync_season_icon(self._season)

    def _update_starter_preview(self):
        starter = starter_by_id(self.starter_id())
        self.starter_summary.setText(starter.summary)
        is_archetype = starter.id != "blank"
        self.starter_birthday_row.setVisible(is_archetype)
        if is_archetype:
            self._sync_season_icon(starter.season)
            self.starter_birthday.setText(f"Open birthday · {starter.season.title()} {starter.day}")
        else:
            self.starter_birthday.setText("")
        self.starter_highlights.setText(_starter_highlights(starter))

    def values(self):
        return self.name_field.text().strip(), self.romance.isChecked()

    def starter_id(self):
        return str(self.starter_combo.currentData() or "blank")

    def select_starter(self, starter_id):
        index = self.starter_combo.findData(starter_id)
        if index >= 0:
            self.starter_combo.setCurrentIndex(index)

    def open_designer_after(self):
        return self.open_designer_checkbox.isChecked()

    def accept(self):
        if self.create_button.isEnabled():
            super().accept()
