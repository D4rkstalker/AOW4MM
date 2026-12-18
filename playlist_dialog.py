"""Let the user resolve differences without changing either copy on cancel."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QTextBrowser
from playsets import differences, entries
from widgets import button, combo, label, line


def summary(items):
    if items is None:
        return "Absent"
    enabled = sum(on for _, on in items)
    return f"{len(items)} mods · {len(items) - enabled} off"


class PlaylistDialog(QDialog):
    def __init__(self, manager, remote, parent=None):
        super().__init__(parent)
        self.local, self.remote = manager.saved, remote
        self.lib = manager.lib
        self.setWindowTitle("Sync playlists with Paradox Launcher")
        names = differences(self.local, remote)
        self.resize(815, 550 if names else 210)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(label("Which playlists should both apps use?", "title"))
        hint = label(("Choose a copy for each difference. Select a row to compare mods and load order. "
                      if names else "The playlists match, but the active selection differs. ") +
                     "Both copies will be backed up before saving.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.sources = {}
        if names:
            line(layout, button("Use manager for all", lambda: self.choose_all(1)),
                 button("Use launcher for all", lambda: self.choose_all(2)), None)
            self.rows = QTreeWidget()
            self.rows.setRootIsDecorated(False)
            self.rows.setHeaderLabels(["Playlist", "Mod manager", "Paradox Launcher", "Keep"])
            for i, width in enumerate((218, 150, 155)):
                self.rows.setColumnWidth(i, width)
            layout.addWidget(self.rows, 2)
            for name in names:
                a, b = entries(self.local, name), entries(remote, name)
                item = QTreeWidgetItem(self.rows, [name, summary(a), summary(b)])
                item.setToolTip(0, name)
                choose = combo(["Choose…", "Manager" if a is not None else "Manager (remove)",
                                 "Launcher" if b is not None else "Launcher (remove)"])
                self.sources[name] = choose
                self.rows.setItemWidget(item, 3, choose)
                choose.currentIndexChanged.connect(self.update_active)
            self.details = QTextBrowser()
            layout.addWidget(self.details, 1)
            self.rows.currentItemChanged.connect(self.compare)
            self.rows.setCurrentItem(self.rows.topLevelItem(0))
        local_name, remote_name = self.local["current"], remote["current"]
        self.active = combo([])
        active_hint = label(f"Manager   {local_name}     ·     Launcher   {remote_name or 'None'}", "muted")
        active_hint.setWordWrap(True)
        line(layout, label("Active playlist"), (self.active, 1), (active_hint, 1))
        self.active.currentIndexChanged.connect(self.validate)
        self.warning = label("", "warn")
        self.warning.setWordWrap(True)
        layout.addWidget(self.warning)
        self.apply = button("Save to both", self.accept, "launch")
        line(layout, None, button("Cancel", self.reject), self.apply)
        self.update_active()
        if local_name == remote_name:
            self.active.setCurrentText(local_name)

    def compare(self, item):
        if not item:
            return
        name = item.text(0)
        def index(state):
            return {key: (pos, on) for pos, (key, on) in enumerate(entries(state, name) or [], 1)}

        def describe(item):
            return f"#{item[0]} {'on' if item[1] else 'off'}" if item else "absent"

        left, right = index(self.local), index(self.remote)
        changes, moves = [], []
        for key in dict.fromkeys([*left, *right]):
            a, b = left.get(key), right.get(key)
            if a == b:
                continue
            title = self.lib.mods.get(key, {}).get("name") or self.lib.labels.get(key, key)
            lines = moves if a and b and a[1] == b[1] else changes
            lines.append(f"{title}    ·    Manager {describe(a)}    ·    Launcher {describe(b)}")
        self.details.setPlainText("\n".join(changes + moves) or "This empty playlist exists in only one copy.")

    def choose_all(self, index):
        for field in self.sources.values():
            field.setCurrentIndex(index)
        name = (self.local if index == 1 else self.remote)["current"]
        if name:
            self.active.setCurrentText(name)

    @property
    def choices(self):
        return {name: ("", "manager", "launcher")[field.currentIndex()]
                for name, field in self.sources.items()}

    def update_active(self):
        choices = self.choices
        removed = []
        kept = []
        for name in dict.fromkeys([*self.local["lists"], *self.remote["lists"]]):
            source = choices.get(name)
            if source and name not in (self.local if source == "manager" else self.remote)["lists"]:
                removed.append(name)
            else:
                kept.append(name)
        self.removed = removed
        current = self.active.currentText()
        self.active.blockSignals(True)
        self.active.clear()
        self.active.addItem("Choose active playlist…", None)
        for name in kept:
            self.active.addItem(name, name)
        if current in kept:
            self.active.setCurrentText(current)
        elif len(kept) == 1:
            self.active.setCurrentIndex(1)
        self.active.blockSignals(False)
        self.validate()

    def validate(self):
        current = self.active.currentData()
        warnings = []
        if self.removed:
            warnings.append("Remove from both copies: " + ", ".join(self.removed))
        if self.local["test"] and current and (current != self.local["current"] or
                self.choices.get(current) == "launcher"):
            warnings.append("Changing the playlist under test will end the binary test.")
        self.warning.setText("\n".join(warnings))
        self.warning.setVisible(bool(warnings))
        self.apply.setEnabled(bool(current) and all(self.choices.values()))

