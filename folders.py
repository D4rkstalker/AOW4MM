"""Native directory selection shared by startup and the Folders button."""
from pathlib import Path

from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QLineEdit,
                               QVBoxLayout)
import locations
from widgets import button, label, line


class FolderDialog(QDialog):
    def __init__(self, data, parent=None, message=""):
        super().__init__(parent)
        self.setWindowTitle("Age of Wonders 4  ·  Folders")
        self.setMinimumWidth(660)
        self.resize(780, 450)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(label("Game folders", "title"))
        layout.addWidget(label("Browse to override an individual path. Auto follows Windows and Steam on startup.", "muted"))
        self.message = label(message, "warn")
        self.message.setWordWrap(True)
        self.message.setVisible(bool(message))
        layout.addWidget(self.message)
        self.automatic = locations.discover()
        try:
            saved = locations.overrides(data)
        except (ValueError, OSError, TypeError):
            saved = {}
        hints = [
            "Age of Wonders 4 inside Documents / Paradox Interactive. Contains local mods and content_load.json.",
            "Select the folder containing AOW4.exe.",
            "Select steamapps / workshop / content / 1669000. Leave on Auto if you have no Workshop downloads.",
        ]
        self.fields, self.states = {}, {}
        for i, key in enumerate(locations.KEYS):
            status = label("", "muted")
            self.states[key] = status
            line(layout, label(locations.LABELS[i]), None, status)
            field = QLineEdit(saved.get(key, ""))
            field.setAccessibleName(locations.LABELS[i])
            field.setClearButtonEnabled(True)
            self.fields[key] = field
            field.textChanged.connect(self.validate)
            line(layout, (field, 1), button("Browse…", lambda key=key: self.browse(key)),
                 button("Auto", field.clear, tip="Use the automatically detected location"))
            layout.addWidget(label(hints[i], "muted"))
        layout.addStretch()
        actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.save_button = actions.button(QDialogButtonBox.Save)
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        line(layout, button("Detect all", self.reset), None, actions)
        self.update_auto()

    def update_auto(self):
        for key, path in zip(locations.KEYS, self.automatic):
            self.fields[key].setPlaceholderText(str(path))
        self.validate()

    def reset(self):
        self.automatic = locations.discover()
        for field in self.fields.values():
            field.clear()
        self.update_auto()

    def browse(self, key):
        field = self.fields[key]
        start = Path(field.text() or field.placeholderText())
        while not start.is_dir() and start != start.parent:
            start = start.parent
        chosen = QFileDialog.getExistingDirectory(self, "Select " + locations.LABELS[locations.KEYS.index(key)],
                                                  str(start) if start.is_dir() else str(Path.home()))
        if chosen:
            field.setText(str(Path(chosen)))

    def validate(self):
        self.manual = {k: field.text().strip().strip('"') for k, field in self.fields.items()
                       if field.text().strip().strip('"')}
        paths = locations.resolve(self.automatic, self.manual)
        checks = (locations.valid_documents, locations.valid_game, locations.valid_workshop)
        for key, path, check in zip(locations.KEYS, paths, checks):
            if key not in self.manual:
                self.fields[key].setPlaceholderText(str(path))
            self.fields[key].setToolTip(str(path))
            if path.is_absolute() and check(path):
                status = "Manual" if key in self.manual else "Auto detected"
            elif key == "workshop" and key not in self.manual:
                status = "No local downloads found"
            else:
                status = "Folder not recognized"
            self.states[key].setText(status)
        self.save_button.setEnabled(not locations.problems(paths, self.manual))

