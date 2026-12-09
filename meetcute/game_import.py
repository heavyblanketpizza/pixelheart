"""Local Content Patcher setup for project dialogue and artwork references."""

import os

from PySide6.QtCore import QSettings, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from meetcute_core.local_templates import (
    LOCAL_TEMPLATES, LocalTemplateError, export_commands, project_dialogue_folder,
)
from .widgets import button, label


def game_import_settings():
    """Per-user MEETC#TE settings. Tests point MEETCUTE_SETTINGS_FILE at a temp INI."""
    override = os.environ.get("MEETCUTE_SETTINGS_FILE") or os.environ.get("PIXELHEART_SETTINGS_FILE")
    if override:
        return QSettings(override, QSettings.Format.IniFormat)
    settings = QSettings("MeetCute", "MeetCute")
    if not settings.contains("migration/settingsV1"):
        previous = QSettings("Pixelheart", "Pixelheart")
        for key in previous.allKeys():
            if not settings.contains(key):
                settings.setValue(key, previous.value(key))
        settings.setValue("migration/settingsV1", True)
        settings.sync()
    return settings


class ProjectDialogueSourceWidget(QWidget):
    """Dialogue references always belong to the opened NPC project."""

    def __init__(self, template_id, project_file, parent=None):
        super().__init__(parent)
        self.project_file = project_file
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        root.addWidget(label("1. With Content Patcher loaded, run this command in the SMAPI console.", "muted", True))
        command_row = QHBoxLayout()
        self.commands = QPlainTextEdit()
        self.commands.setReadOnly(True)
        self.commands.setAccessibleName("Content Patcher export commands")
        self.commands.setMaximumHeight(48)
        command_row.addWidget(self.commands, 1)
        command_row.addWidget(button("Copy command", self.copy_commands))
        root.addLayout(command_row)
        self.instructions = label("", "muted", True)
        root.addWidget(self.instructions)
        folder_row = QHBoxLayout()
        self.folder = label("", "hint", True)
        self.folder.setTextFormat(Qt.TextFormat.PlainText)
        self.folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.folder.setAccessibleName("Project dialogue folder")
        folder_row.addWidget(self.folder, 1)
        self.open_button = button("Open dialogue folder", self.open_folder)
        folder_row.addWidget(self.open_button)
        root.addLayout(folder_row)
        root.addWidget(label("Exports include active mods. For vanilla references, run only SMAPI and Content Patcher.", "hint", True))
        self.set_template(template_id)
        self.prepare_folder()

    def set_template(self, template_id):
        name = LOCAL_TEMPLATES[template_id]["name"]
        self.commands.setPlainText(export_commands(template_id, "dialogue"))
        self.instructions.setText(
            f"2. Copy Characters_Dialogue_{name}.json from the game’s patch export folder "
            "into this project’s dialogue folder, then load the dialogue."
        )

    def prepare_folder(self):
        if not self.project_file:
            self.folder.setText("Save your NPC project first to create its dialogue folder.")
            self.open_button.setEnabled(False)
            return None
        try:
            folder = project_dialogue_folder(self.project_file, create=True)
        except (LocalTemplateError, OSError) as exc:
            self.folder.setText(str(exc))
            return None
        self.folder.setText(str(folder))
        self.open_button.setEnabled(True)
        return folder

    def open_folder(self):
        folder = self.prepare_folder()
        if folder is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def copy_commands(self):
        QApplication.clipboard().setText(self.commands.toPlainText())


class LocalGameSourceWidget(QWidget):
    changed = Signal()
    SETTINGS_KEY = "localGame/contentPatcherExportFolder"

    def __init__(self, template_id, kind, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.settings = game_import_settings()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        root.addWidget(label("1. With Content Patcher loaded, run these commands in the SMAPI console.", "muted", True))
        command_row = QHBoxLayout()
        self.commands = QPlainTextEdit()
        self.commands.setReadOnly(True)
        self.commands.setAccessibleName("Content Patcher export commands")
        if kind == "artwork":
            line_h = self.commands.fontMetrics().lineSpacing()
            min_h = max(82, line_h * 3 + 24)
            self.commands.setMinimumHeight(min_h)
            self.commands.setMaximumHeight(max(104, min_h + 22))
        else:
            self.commands.setMinimumHeight(48)
            self.commands.setMaximumHeight(64)
        command_row.addWidget(self.commands, 1)
        self.copy_button = button("Copy commands", self.copy_commands)
        command_row.addWidget(self.copy_button)
        root.addLayout(command_row)
        root.addWidget(label("2. Choose the resulting patch export folder, or its game folder.", "muted", True))
        folder_row = QHBoxLayout()
        self.folder = QLineEdit()
        self.folder.setAccessibleName("Local Content Patcher export folder")
        self.folder.setPlaceholderText("Choose a local export folder…")
        saved = self.settings.value(self.SETTINGS_KEY, "")
        self.folder.setText(saved if isinstance(saved, str) else "")
        self.folder.textChanged.connect(lambda *_: self.changed.emit())
        self.folder.editingFinished.connect(self.remember_directory)
        folder_row.addWidget(self.folder, 1)
        self.browse_button = button("Browse…", self.browse)
        folder_row.addWidget(self.browse_button)
        root.addLayout(folder_row)
        root.addWidget(label("Exports include active mods. For vanilla references, run only SMAPI and Content Patcher. This folder is remembered on this computer only.", "hint", True))
        self.set_template(template_id)

    def set_template(self, template_id):
        self.commands.setPlainText(export_commands(template_id, self.kind))

    def directory(self):
        return self.folder.text().strip()

    def remember_directory(self):
        self.settings.setValue(self.SETTINGS_KEY, self.directory())

    def browse(self):
        selected = QFileDialog.getExistingDirectory(self, "Choose Content Patcher exports or your game folder", self.directory())
        if selected:
            self.folder.setText(selected)
            self.remember_directory()

    def copy_commands(self):
        QApplication.clipboard().setText(self.commands.toPlainText())
