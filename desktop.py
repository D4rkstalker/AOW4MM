"""Native playlist editor. All changes to the game go through Manager."""
from collections import Counter, defaultdict
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDateEdit, QDialog, QDialogButtonBox,
                               QFrame, QInputDialog, QLineEdit, QMainWindow, QMenu, QMessageBox,
                               QSizePolicy, QSpinBox, QSplitter, QTabWidget, QTextBrowser, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from manager import (ROOT, EnableRequired, conflicts, matches_update_filter, save,
                     test_statuses, trial_order, trial_parts)
from library import Library
from folders import FolderDialog
from playsets import Diverged
from playlist_dialog import PlaylistDialog
import steam
from widgets import TEST_COLORS, ModGrid, ModList, button, combo, label, line, stamp, theme, thumbnail


class Refresh(QThread):
    """Keep Steam requests and filesystem scans off the event loop."""
    ready = Signal(object)

    def __init__(self, manager, op, clone=None):
        super().__init__()
        self.manager = manager
        self.op = op
        self.clone = clone
        self.destination = None

    def run(self):
        try:
            if self.op == "clone":
                result, self.destination = self.manager.clone_workshop(*self.clone)
            elif self.op == "sync":
                result = steam.refresh(self.manager.lib.mods, self.manager.cache)
                save(self.manager.cachefile, result)
            else:
                result = Library(*self.manager.paths)
        except Exception as exc:
            result = exc
        self.ready.emit(result)


def search(placeholder):
    field = QLineEdit()
    field.setPlaceholderText(placeholder)
    field.setClearButtonEnabled(True)
    return field


def contains(query, mod):
    return query in mod["name"].casefold()


SORT_OPTIONS = ["Name", "Last updated", "Uploader"]


def display_key(mod, mode):
    name = mod["name"].casefold()
    if mode == "Last updated":
        return -(mod.get("updated") or 0), name
    if mode == "Uploader":
        return (mod.get("uploader") or "Unknown").casefold(), mod.get("creator") or "", name
    return name


class Window(QMainWindow):
    def __init__(self, manager):
        super().__init__()
        self.manager = manager
        self.prefs = manager.prefs
        self.worker = None
        self.pending_sync = False
        self.colors = theme(self.prefs["dark"])
        self.setWindowTitle("Age of Wonders 4  ·  Mod Manager")
        self.setMinimumSize(1050, 650)
        screen = self.screen().availableGeometry()
        self.resize(min(1440, int(screen.width()*.94)), min(940, int(screen.height()*.92)))
        body = QWidget()
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(0)
        banner = QFrame()
        banner.setObjectName("banner")
        banner.setFixedHeight(66)
        header = QVBoxLayout(banner)
        logo = label("")
        logo.setPixmap(QIcon(str(ROOT / "ui/crest.svg")).pixmap(40,40))
        self.dark = button("Light theme" if self.prefs["dark"] else "Dark theme", self.toggle_theme)
        self.dark.setCheckable(True)
        self.dark.setChecked(self.prefs["dark"])
        self.sync = button("Sync Steam", lambda: self.refresh("sync"))
        line(header, logo, label("Age of Wonders 4","brand"), label("  /  MOD MANAGER","tag"),
             None, self.dark, self.sync, button("Folders",self.folders), button("Sources",self.sources), margin=13, gap=13)
        layout.addWidget(banner)
        main = QVBoxLayout()
        main.setContentsMargins(22,16,22,8)
        main.setSpacing(13)
        layout.addLayout(main,1)
        self.playlist = combo([])
        self.playlist.setObjectName("playlist")
        self.playlist.setMinimumWidth(180)
        self.playlist.setMaximumWidth(340)
        self.playlist.textActivated.connect(lambda name: self.act("select", name=name))
        self.new = button("+  New playlist",lambda: self.naming("new"))
        self.manage = button("Manage",self.manage_menu)
        self.test_button = button("Binary test",self.start_test)
        self.continue_game = QCheckBox("Continue latest save")
        self.continue_game.setToolTip("Load the last save on launch, including test trials. Use a separate test save.")
        self.continue_game.toggled.connect(self.launch_label)
        self.launch = button("▶   Launch game",lambda:self.act("launch"),"launch")
        line(main,label("Playlist","muted"),self.playlist,self.manage,self.new,None,
             self.test_button,self.continue_game,self.launch)
        self.trial = QFrame()
        self.trial.setObjectName("panel")
        trial = QVBoxLayout(self.trial)
        self.question = label("")
        self.question.setWordWrap(True)
        self.trial_actions = {op:button(title, lambda op=op:self.act(op)) for op,title in
                              [("pass","Worked"),("fail","Failed"),("trial","Retry"),
                               ("pause","Pause test"),("resume","Resume test"),("stop","End test")]}
        line(trial,(self.question,1),button("Trial details",self.history),*self.trial_actions.values())
        main.addWidget(self.trial)
        self.split = QSplitter()
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(16)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.split, "Mod lists")
        main.addWidget(self.tabs,1)
        self.left = ModList(self)
        self.right = ModList(self,True)
        self.left.action.connect(self.mod_action)
        self.right.action.connect(self.mod_action)
        self.build_library()
        self.build_order()
        self.split.setSizes([690,640])
        self.draft = None
        self.build_grid()
        self.tabs.currentChanged.connect(self.show_grid)
        self.status = label("Saved locally","muted")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.patch_link = button("",self.patch_history,"ghost")
        line(main, self.patch_link, (self.status,1))
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.render()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1400)

    def launch_label(self):
        text = "▶   Continue game" if self.continue_game.isChecked() else "▶   Launch game"
        self.launch.setText("Game running" if self.data["busy"] else text)

    def build_grid(self):
        panel = QFrame()
        panel.setObjectName("panel")
        self.tabs.addTab(panel, "Test grid")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 10, 14, 10)
        self.grid = ModGrid(self)
        self.grid.choose.connect(self.grid_choose)
        self.grid_count = label("", "count")
        self.grid_hint = label("", "muted")
        self.grid_hint.setWordWrap(True)
        self.grid_reset = button("Reset", lambda:self.grid_select(None), tip="Restore the suggested trial")
        self.grid_clear = button("Clear", lambda:self.grid_select(set()))
        self.grid_enabled = button("Select enabled", lambda:self.grid_select(set(self.data["enabled"])))
        self.grid_launch = button("Test selection", self.launch_selection, "launch")
        legend = []
        for name, color in TEST_COLORS.items():
            swatch = label("")
            swatch.setFixedSize(13, 13)
            swatch.setStyleSheet(f"background:{color};border-radius:2px")
            legend.extend([swatch, label(name)])
        line(layout, *legend, label("Untested · no tint", "muted"), None, self.grid_count,
             self.grid_enabled, self.grid_clear, self.grid_reset, self.grid_launch)
        line(layout, label("Left-click to include   ·   Right-click to exclude"), None, (self.grid_hint, 1))
        self.grid_hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self.grid, 1)

    def grid_choose(self, key, include):
        if self.test and self.test.get("paused"):
            return
        if include and key in self.absent:
            self.grid_hint.setText("Missing mod. Rescan or reinstall it first.")
            return
        kept, candidates = trial_parts(self.test)
        draft = set(kept + candidates) if self.draft is None else self.draft.copy()
        if include:
            draft.add(key)
        else:
            draft.discard(key)
        self.grid_select(draft)
        if not include and self.grid.status.get(key) == "Next":
            self.grid_hint.setText("This mod is required. Exclude the mod that needs it first.")

    def grid_select(self, draft):
        self.draft = draft
        self.show_trial()
        self.show_grid()

    def launch_selection(self):
        self.act("manual", ids=[key for key in self.ids if key in self.draft])

    def show_grid(self):
        if self.tabs.currentIndex() != 1:
            return
        t = self.test or {}
        kept, candidates = trial_parts(self.test)
        statuses = test_statuses(t)
        roots = set(kept + candidates) if self.draft is None else self.draft
        problem = ""
        try:
            actual = (t["actual"] if self.draft is None and t.get("launched") else
                      trial_order(self.mods, self.ids, [k for k in self.ids if k in roots]))
        except ValueError as exc:
            actual = list(roots)
            problem = str(exc)
        required = set(actual) - roots
        for key in actual:
            if self.draft is None and (key in kept or (key in required and statuses.get(key) == "Worked")):
                continue
            statuses[key] = "Next"
        self.grid.display(statuses, required)
        count = f"{len(roots)} selected"
        if required:
            count += f" + {len(required)} required"
        self.grid_count.setText(count)
        paused = t.get("paused")
        self.grid.setEnabled(not paused)
        self.grid_enabled.setEnabled(not paused and bool(self.data["enabled"]))
        self.grid_reset.setEnabled(not paused and self.draft is not None)
        self.grid_clear.setEnabled(not paused and bool(roots))
        self.grid_launch.setEnabled(bool(self.draft) and not (paused or t.get("launched") or
                                    self.data["busy"] or problem or roots.intersection(self.absent)))
        if paused:
            hint = "Resume the test to change your selection."
        elif roots.intersection(self.absent):
            hint = "Exclude missing mods before testing."
        elif problem:
            hint = "Unresolved requirements. Hover here for details."
        elif t.get("launched"):
            hint = "Report the current result first. The next trial waits for review here."
        elif self.draft is not None:
            hint = "Manual trials leave the playlist and binary search unchanged."
        elif candidates:
            hint = "Launch the suggested trial above or edit the selection for a manual test."
        else:
            hint = "Dimmed mods are disabled in the playlist. You can still test them here."
        self.grid_hint.setText(hint)
        self.grid_hint.setToolTip(problem)

    def panel(self):
        frame = QFrame()
        frame.setObjectName("panel")
        panel = QVBoxLayout(frame)
        panel.setContentsMargins(0,13,0,6)
        panel.setSpacing(9)
        self.split.addWidget(frame)
        return panel

    def build_library(self):
        panel = self.panel()
        self.total = label("","count")
        self.scan = button("Rescan",lambda:self.refresh("scan"),"ghost")
        self.group = QCheckBox("Group by RPK")
        self.group.toggled.connect(self.filter_library)
        line(panel,label("Mod library","title"),self.total,None,self.group,self.scan,margin=15)
        self.query = search("Search mod names")
        self.query.textChanged.connect(self.filter_library)
        self.source = combo(["All sources","Subscribed","Local","Workshop on disk"])
        self.sort = combo(SORT_OPTIONS)
        self.sort.setToolTip("Sort library")
        for field in [self.source,self.sort]:
            field.currentIndexChanged.connect(self.filter_library)
        line(panel,(self.query,1),self.source,self.sort,margin=15)
        self.hide = QCheckBox("Hide in playlist")
        self.hide.setToolTip("Hide all mods already in this playlist, including disabled ones")
        self.hide.setChecked(self.prefs["hide"])
        self.hide.clicked.connect(self.hide_changed)
        self.rpk_filter = QCheckBox("Newer RPKs")
        self.rpk_filter.setToolTip("Only mods whose hooked game files were modified after the mod update")
        self.rpk_filter.toggled.connect(self.filter_library)
        self.update_filter = QCheckBox("Updates")
        self.update_filter.setToolTip("Only show mods that meet the selected update cutoff")
        self.update_filter.toggled.connect(self.filter_library)
        self.update_filter.toggled.connect(lambda: self.note())
        self.cutoff = button("", self.edit_cutoff, "ghost")
        self.cutoff.setIcon(QIcon(str(ROOT / "ui/down.svg")))
        self.cutoff.setLayoutDirection(Qt.RightToLeft)
        line(panel,self.hide,self.rpk_filter,None,self.update_filter,self.cutoff,margin=15,gap=8)
        panel.addWidget(self.left,1)

    def build_order(self):
        panel = self.panel()
        self.count = label("","count")
        self.overlaps = button("",self.show_conflicts,"warn")
        self.overlaps.setFixedHeight(30)
        line(panel,label("Load order","title"),self.count,None,self.overlaps,margin=15)
        self.find = search("Search playlist by mod name")
        self.find.textChanged.connect(self.filter_order)
        self.scope = combo(["All mods","Enabled","Disabled","Missing","Newer RPKs"])
        self.scope.currentIndexChanged.connect(self.filter_order)
        self.playlist_sort = combo(["Load order", *SORT_OPTIONS])
        self.playlist_sort.setAccessibleName("Sort playlist view")
        self.playlist_sort.setToolTip("Sort the view only. Row numbers always show the game's load order.")
        self.playlist_sort.currentIndexChanged.connect(self.filter_order)
        self.playlist_sort.currentIndexChanged.connect(lambda: self.right.scrollToTop())
        line(panel,(self.find,1),self.scope,self.playlist_sort,margin=15)
        self.hint = label("","muted")
        self.clear = button("Clear all",self.clear_all,"ghost")
        self.missing = button("",self.review_missing,"warn")
        line(panel,self.hint,None,self.missing,self.clear,margin=15)
        panel.addWidget(self.right,1)

    def mod(self,key):
        return self.mods.get(key) or dict(name=self.manager.lib.labels.get(key,key), missing=True, hooks={})

    def render(self):
        self.data = self.manager.view()
        d = self.data
        self.prefs = self.manager.prefs
        self.mods = d["mods"]
        self.versions = steam.versioned_updates(d["patches"])
        self.latest = self.versions[0] if self.versions else None
        self.test = d["test"]
        self.ids = d["lists"][d["current"]]
        grid_playlist = (d["current"], tuple(self.ids))
        if getattr(self, "grid_playlist", None) != grid_playlist:
            self.draft = None
        self.grid_playlist = grid_playlist
        self.positions = {key:i for i,key in enumerate(self.ids,1)}
        self.off = set(d["disabled"].get(d["current"],[]))
        self.groups = conflicts(self.mods,d["enabled"])
        self.hits = Counter(key for _,_,shared in self.groups for owners in shared.values() for key in owners)
        self.absent = [k for k in self.ids if self.mod(k).get("missing")]
        self.playlist.clear()
        self.playlist.addItems(list(d["lists"]))
        self.playlist.setCurrentText(d["current"])
        self.total.setToolTip(f"{len(self.mods)} known mods")
        self.count.setText(f"{len(d['enabled'])} enabled  /  {len(self.ids)}")
        self.overlaps.setText(f"Conflicts  ·  {len(self.groups)} shared RPKs")
        self.overlaps.setToolTip("Check potential conflicts between enabled mods")
        self.missing.setVisible(bool(self.absent))
        self.missing.setText(f"{len(self.absent)} missing")
        self.clear.setEnabled(bool(self.ids) and not self.test)
        for w in [self.playlist,self.manage,self.new]:
            w.setEnabled(not self.test)
        self.launch_label()
        can_launch = not (d["busy"] or set(self.absent)-self.off or (self.test and not self.test.get("paused")))
        self.launch.setEnabled(can_launch)
        self.launch.setToolTip("Disable or remove missing mods first" if set(self.absent)-self.off else "Launch enabled mods")
        self.test_button.setEnabled(can_launch and not self.test and bool(d["enabled"]))
        self.show_trial()
        self.show_grid()
        self.patch_link.setText(f"Patch history   ·   {len(d['patches'])} releases")
        self.note()
        self.filter_library()
        self.filter_order()

    def note(self, text=""):
        d = self.data
        if self.worker:
            text = {"sync":"Contacting Steam…", "clone":"Copying to local mods…"}.get(self.worker.op, "Scanning files…")
        elif not text and self.pending_sync:
            text = "Playlist sync pending   ·   Manage → Sync playlists"
        elif not text and self.update_filter.isChecked() and self.prefs["version"] == "latest" and not self.latest:
            text = "Use Sync Steam to load versions for the Updates filter."
        elif not text and d["warnings"]:
            text = d["warnings"][0]
        saved = "Saved to manager and launcher" if d["linked"] else "Saved locally · No launcher database"
        self.status.setText(text or d["message"] or f"{saved}   ·   Steam sync   {stamp(d['checked'])}")
        self.status.setToolTip(text or "\n".join(d["warnings"]) or self.status.text())

    def filter_library(self):
        query = self.query.text().strip().casefold()
        source = self.source.currentIndex()
        cutoff = self.prefs["cutoff"]
        n = self.prefs["threshold"]
        version = self.prefs["version"]
        if version:
            release = self.latest if version == "latest" else version
            if release:
                text = "After " + release["label"]
                tip = f"Updated after {release['label']} · {stamp(release['date'], True)} (local time)"
                if version == "latest":
                    tip += "\nFollows the latest numbered release."
            else:
                text = "After latest version"
                tip = "Use Sync Steam to load game versions. No version cutoff is available yet."
        elif cutoff:
            text = f"After {cutoff}"
            tip = "Updated on a later calendar day in local time"
        else:
            text = f"≤ {n} behind" if n else "0 behind"
            tip = f"At most {n} game update{'s' if n != 1 else ''} behind"
        self.cutoff.setText(text)
        self.cutoff.setToolTip(tip)
        keys = []
        for key, m in self.mods.items():
            if self.prefs["hide"] and key in self.positions:
                continue
            if self.rpk_filter.isChecked() and not m.get("stale"):
                continue
            if self.update_filter.isChecked() and not matches_update_filter(m,self.prefs,self.latest):
                continue
            if not (True, m.get("sub"), m.get("local"), not m.get("local") and not m.get("missing"))[source]:
                continue
            if contains(query,m):
                keys.append(key)
        mode = self.sort.currentText()
        keys.sort(key=lambda key: display_key(self.mods[key],mode))
        self.total.setText(str(len(keys)))
        if self.group.isChecked():
            groups = defaultdict(list)
            for key in keys:
                files = [p for p in self.mods[key]["hooks"] if p in self.data["names"]]
                for file in files or ["Other / no verified base RPK"]:
                    groups[file].append(key)
            self.left.populate(dict(sorted(groups.items())))
        else:
            self.left.populate({None:keys})

    def filter_order(self):
        q = self.find.text().casefold().strip()
        scope = self.scope.currentIndex()
        visible = [k for k in self.ids if (True,k not in self.off,k in self.off,k in self.absent,self.mod(k).get("stale"))[scope]
                   and contains(q,self.mod(k))]
        sorted_view = self.playlist_sort.currentIndex() != 0
        if sorted_view:
            mode = self.playlist_sort.currentText()
            visible.sort(key=lambda key: display_key(self.mod(key),mode))
        allow = not (q or scope or self.test or sorted_view)
        self.right.setDragDropMode(QAbstractItemView.InternalMove if allow else QAbstractItemView.NoDragDrop)
        self.hint.setText(f"{len(visible)} shown   ·   Numbers show load order" if sorted_view else
                          f"{len(visible)} shown" if q or scope else
                          "Temporary test running" if self.test else "Drag to reorder   ·   Uncheck to disable")
        self.right.populate({None:visible})

    def toggle_theme(self):
        self.manager.settings(dark=self.dark.isChecked())
        self.prefs = self.manager.prefs
        self.dark.setText("Light theme" if self.prefs["dark"] else "Dark theme")
        self.colors = theme(self.prefs["dark"])
        for tree in [self.left,self.right,self.grid]:
            tree.viewport().update()

    def hide_changed(self):
        self.manager.settings(hide=self.hide.isChecked())
        self.prefs = self.manager.prefs
        self.filter_library()

    def edit_cutoff(self):
        dialog, layout = self.dialog("Filter by mod updates",480,240)
        mode = combo(["At most this many game updates behind", "Last updated after this date",
                      "Last updated after a game version"])
        version = self.prefs["version"]
        releases = combo([])
        releases.setObjectName("versionPicker")
        releases.setMaxVisibleItems(12)
        def describe(update):
            return f"{update['label']}   ·   {stamp(update['date'])}"
        releases.addItem("Latest version" + ("   ·   " + describe(self.latest) if self.latest else ""), "latest")
        options = self.versions.copy()
        if isinstance(version, dict) and version not in options:
            options.insert(0, version)  # Keep pins even if Steam drops the announcement.
        for update in options:
            releases.addItem(describe(update), update)
            if update == version:
                releases.setCurrentIndex(releases.count()-1)
        note = label("", "muted")
        note.setWordWrap(True)
        count = QSpinBox()
        count.setRange(0,999)
        count.setValue(self.prefs["threshold"])
        date = QDateEdit()
        date.setDisplayFormat("dd MMM yyyy")
        date.setCalendarPopup(True)
        date.setDate(QDate.fromString(self.prefs["cutoff"],Qt.ISODate) if self.prefs["cutoff"] else QDate.currentDate())
        def show_mode():
            i = mode.currentIndex()
            count.setVisible(i==0)
            date.setVisible(i==1)
            releases.setVisible(i==2)
            if i == 0:
                text = "Includes mods exactly at the limit. Choose 0 for mods with no updates behind."
            elif i == 1:
                text = "Shows mods updated from the next calendar day onward, in local time."
            else:
                auto = releases.currentIndex() == 0
                chosen = self.latest if auto else releases.currentData()
                if chosen:
                    text = f"Shows mods updated after {stamp(chosen['date'], True)} (local time). "
                    text += "Follows new numbered releases after Sync Steam." if auto else "Stays on this version after Sync Steam."
                else:
                    text = "Use Sync Steam to load numbered updates. Until then, the version filter has no matches."
            note.setText(text)
        for field in (mode, count, date, releases, note):
            layout.addWidget(field)
        mode.setCurrentIndex(2 if version else int(bool(self.prefs["cutoff"])))
        mode.currentIndexChanged.connect(show_mode)
        releases.currentIndexChanged.connect(show_mode)
        show_mode()
        actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        if dialog.exec():
            self.manager.settings(threshold=count.value(),
                                  cutoff=date.date().toString(Qt.ISODate) if mode.currentIndex()==1 else None,
                                  version=releases.currentData() if mode.currentIndex()==2 else None)
            self.prefs = self.manager.prefs
            self.filter_library()
            self.right.viewport().update()
            self.note()

    def check_playlists(self, manual=False):
        try:
            remote = self.manager.check_playlists()
            self.pending_sync = remote is not None
            if remote is not None:
                dialog = PlaylistDialog(self.manager, remote, self)
                try:
                    if not dialog.exec():
                        return
                    self.manager.reconcile(remote, dialog.choices, dialog.active.currentData())
                    self.pending_sync = False
                finally:
                    dialog.deleteLater()
            elif manual:
                QMessageBox.information(self, "Sync playlists",
                    "Both copies match." if self.manager.linked else
                    "No launcher database found. Open the Paradox launcher once to create it, then rescan.")
        except (OSError, ValueError) as exc:
            self.pending_sync = True
            self.error(exc)
        finally:
            self.render()

    def act(self,op,**args):
        if op in ("pass","fail") and (self.tabs.currentIndex()==1 or self.draft is not None):
            args["review"] = True
        if self.continue_game.isChecked():
            args["continue_game"] = True
        request = dict(op=op,rev=self.data["rev"],**args)
        disabled = []
        try:
            try:
                disabled = self.manager.act(request)
            except EnableRequired as prompt:
                names = "\n".join("• " + self.mod(key)["name"] for key in prompt.keys)
                question = ("Add or re-enable these required mods in this playlist?\n\n" + names +
                            "\n\nChoosing No cancels this action.")
                if not self.confirm("Enable required mods?",question):
                    return
                disabled = self.manager.act(dict(request, approved=prompt.keys))
        except Diverged:
            self.check_playlists()
            self.note("The last edit was not saved. Retry it after syncing playlists.")
            return
        except Exception as exc:
            self.error(exc)
        else:
            if op in ("start","stop","manual","trial"):
                self.draft = None
        if op in ("new","select","delete","copy","import"):
            self.find.clear()
            self.scope.setCurrentIndex(0)
            self.right.verticalScrollBar().setValue(0)
        self.render()
        if disabled:
            self.note("Disabled dependents   ·   " + self.names(disabled))

    def refresh(self,op,clone=None):
        if self.worker:
            return
        self.sync.setEnabled(False)
        self.scan.setEnabled(False)
        self.worker = Refresh(self.manager,op,clone)
        self.worker.ready.connect(self.refreshed)
        self.worker.start()
        self.note()

    def refreshed(self,result):
        self.worker.wait()
        destination = self.worker.destination
        self.worker.deleteLater()
        self.worker = None
        self.sync.setEnabled(True)
        self.scan.setEnabled(True)
        if isinstance(result,Exception):
            self.error(result)
        elif isinstance(result,Library):
            self.manager.lib = result
            thumbnail.cache_clear()
            self.check_playlists()
        else:
            self.manager.cache = result
        self.render()
        if destination:
            self.note(f"Cloned to {destination}")
            QMessageBox.information(self, "Clone local",
                                    f"Copied to {destination}\n\nThe playlist is unchanged. Find the copy under Local. "
                                    "Disable the Workshop original before enabling its clone.")

    def tick(self):
        try:
            status = self.manager.status()
            if status["busy"] != self.data["busy"] or status["message"] != self.data["message"]:
                self.render()
        except Exception as exc:
            self.status.setText(str(exc))

    def closeEvent(self,event):
        if self.worker or self.manager.session.busy():
            event.ignore()
            self.error("Wait for the refresh to finish." if self.worker else
                       "Exit the game before closing so the original load order can be restored.")
            return
        super().closeEvent(event)

    def error(self,error):
        QMessageBox.warning(self,"AoW4 Mod Manager",str(error))

    def confirm(self,title,body):
        return QMessageBox.question(self,title,body,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes

    def naming(self,op):
        title = {"new":"New playlist","copy":"Duplicate playlist","rename":"Rename playlist","import":"Import Paradox playset"}[op]
        source = self.data["current"]
        if op=="import":
            source, ok = QInputDialog.getItem(self,title,"Playset",self.data["imports"],0,False)
            if not ok:
                return
        suggestion = {"new":"","copy":source+" copy","rename":source,"import":source+" import"}[op]
        name, ok = QInputDialog.getText(self,title,"Playlist name",text=suggestion)
        if ok and not (op=="rename" and name==source):
            self.act(op,name=name,source=source)

    def manage_menu(self):
        menu = QMenu(self)
        menu.addAction("Sync playlists…").triggered.connect(lambda: self.check_playlists(manual=True))
        for text,op in [("Rename","rename"),("Duplicate","copy"),("Import Paradox playset…","import")]:
            item = menu.addAction(text)
            item.setEnabled(op!="import" or bool(self.data["imports"]))
            item.triggered.connect(lambda checked=False,op=op:self.naming(op))
        menu.addSeparator()
        delete = menu.addAction("Delete playlist…")
        delete.setEnabled(len(self.data["lists"])>1)
        if menu.exec(self.manage.mapToGlobal(self.manage.rect().bottomLeft())) == delete:
            if self.confirm("Delete playlist","Remove this playlist from the manager and the Paradox launcher?" if self.manager.linked else "Remove this playlist from the manager?"):
                self.act("delete")
        menu.deleteLater()

    def clear_all(self):
        if self.confirm("Clear playlist","Remove all entries, including disabled mods, from this playlist?"):
            self.act("order",ids=[])

    def move_mod(self,key,index):
        if self.test or self.playlist_sort.currentIndex() != 0 or key not in self.positions:
            return
        ids = self.ids.copy()
        ids.remove(key)
        ids.insert(max(0,index),key)
        if ids != self.ids:
            self.act("order",ids=ids)
            if self.right.currentItem():
                self.right.scrollToItem(self.right.currentItem())

    def mod_action(self,op,key):
        if op=="folder":
            try:
                self.manager.open_folder(key)
            except (OSError,ValueError) as exc:
                self.error(exc)
        elif op=="clone":
            files = sorted(p.name for p in Path(self.mod(key)["path"]).glob("*.acp") if p.is_file())
            if not files:
                self.error("No root ACP file found. Rescan the Workshop folder.")
                return
            chosen = files[0]
            if len(files) > 1:
                chosen, ok = QInputDialog.getItem(self,"Clone local","Use this ACP for the folder name",files,0,False)
                if not ok:
                    return
            self.refresh("clone",(key,chosen))
        elif op=="details":
            self.details(key)
        elif op=="workshop":
            if not QDesktopServices.openUrl(QUrl(f"steam://url/CommunityFilePage/{key}")):
                self.error("Could not open this Workshop item in Steam. Check that the Steam desktop client is installed.")
        elif op=="conflicts":
            self.show_conflicts(key)
        elif self.test:
            self.error("End the binary test before editing the playlist.")
        elif op=="toggle":
            self.act(op,key=key)
        elif op in ("top","bottom","up","down"):
            pos = self.positions[key]-1
            self.move_mod(key,{"top":0,"bottom":len(self.ids),"up":pos-1,"down":pos+1}[op])
        elif op in ("add","remove"):
            if key in self.positions:
                self.act("order",ids=[k for k in self.ids if k!=key])
            elif op=="add" and not self.mod(key).get("missing"):
                self.act("order",ids=self.ids+[key])

    def menu(self,key):
        menu = QMenu(self)
        def add(text,op,enabled=True):
            action = menu.addAction(text)
            action.setEnabled(enabled)
            action.triggered.connect(lambda checked=False:self.mod_action(op,key))
        add("Open mod folder","folder",bool(self.mod(key).get("path")))
        add("Mod details","details")
        if key.isdecimal():
            add("Open in Steam Workshop","workshop")
            if self.mod(key).get("path") and not self.mod(key).get("missing"):
                add("Clone local","clone",not self.worker and not self.test and not self.data["busy"])
        if any(key in group[1] for group in self.groups):
            add("Potential conflicts","conflicts")
        if not self.test:
            menu.addSeparator()
            if key in self.positions:
                add("Enable mod" if key in self.off else "Disable mod","toggle")
                add("Move to top","top",self.playlist_sort.currentIndex()==0)
                add("Move to bottom","bottom",self.playlist_sort.currentIndex()==0)
                add("Remove from playlist","remove")
            else:
                add("Add to playlist","add",not self.mod(key).get("missing"))
        return menu

    def context(self,key,point):
        menu = self.menu(key)
        menu.exec(point)
        menu.deleteLater()

    def dialog(self,title,width=700,height=490):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(width,height)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18,18,18,18)
        layout.setSpacing(12)
        dialog.finished.connect(dialog.deleteLater)
        return dialog,layout

    def info(self,title,text):
        dialog,layout = self.dialog(title)
        view = QTextBrowser()
        view.setPlainText(text)
        layout.addWidget(view)
        line(layout,None,button("Close",dialog.accept))
        dialog.exec()

    def folders(self):
        if self.worker or self.data["busy"] or self.test:
            self.error("Finish the refresh, game or binary test before changing folders.")
            return
        dialog = FolderDialog(self.manager.file.parent, self)
        if dialog.exec():
            try:
                self.manager.change_folders(dialog.manual)
            except (OSError, ValueError) as exc:
                self.error(exc)
            else:
                thumbnail.cache_clear()
                self.check_playlists()
        dialog.deleteLater()

    def sources(self):
        text = "\n\n".join(f"{name}\n{value}" for name,value in zip(
            ["Documents","Game installation","Steam Workshop"],self.data["paths"]))
        self.info("Data sources",text+f"\n\nSteam returned {self.data['count']} items at the last sync on {stamp(self.data['checked'])}."
                  "\nRescan reads installed files, Steam subscriptions and Paradox playsets. Sync Steam refreshes Workshop metadata and patch history."
                  "\n\nClose the Paradox launcher before editing playlists or launching the game. Leave the manager open during play to restore content_load.json on exit."
                  "\n\n"+"\n".join(self.data["warnings"]))

    def patch_history(self):
        self.info("Game update history","These are estimated release dates from Steam announcements. A mod's age alone cannot establish compatibility."
                  "\n\n"+"\n\n".join(f"{stamp(p['date'])}    {p['title']}" for p in self.data["patches"]))

    def review_missing(self):
        dialog,layout = self.dialog("Missing mods",560,360)
        layout.addWidget(label("Install these mods and rescan, or disable them to launch without them."))
        view = QTextBrowser()
        view.setPlainText("\n".join(self.mod(k)["name"] for k in self.absent))
        layout.addWidget(view)
        if not self.test:
            line(layout,None,button("Cancel",dialog.reject),button("Remove missing from playlist",dialog.accept))
        if dialog.exec() and not self.test:
            self.act("order",ids=[k for k in self.ids if k not in self.absent])

    def entry(self,file,uid):
        return self.data["names"].get(file,{}).get(uid,"Unverified entry") + "   ·   #" + uid

    def details(self,key):
        mod = self.mod(key)
        dialog,layout = self.dialog("Mod details")
        title = label(mod["name"],"title")
        title.setWordWrap(True)
        layout.addWidget(title)
        text = QTextBrowser()
        text.setMaximumHeight(158)
        behind = mod.get("behind")
        lines = [mod.get("description",""), mod.get("uploader","") + "   " + mod.get("creator",""),
                 f"{stamp(mod.get('updated'))}   ·   {mod.get('source','')}",
                 f"{behind} releases behind" if behind is not None else "Unknown release count",
                 mod.get("path","Missing on disk")]
        if mod.get("pending"):
            lines.append("A newer version is available on Steam. Hook comparison uses the installed version.")
        if mod.get("clone_of"):
            lines.append(f"Local copy of Workshop item {mod['clone_of']}")
        if mod.get("partial"):
            lines.append("Partial ACP scan. Some references may be missing or unrelated.")
        if mod.get("deps"):
            lines.append("Requires   ·   " + self.names(mod["deps"]))
        if mod.get("issues"):
            lines.append("Unresolved requirements   ·   " + "  ·  ".join(mod["issues"]))
        children = [k for k,m in self.mods.items() if key in m.get("deps", [])]
        if children:
            lines.append("Required by   ·   " + self.names(children))
        text.setPlainText("\n".join(filter(None,lines)))
        layout.addWidget(text)
        tree = QTreeWidget()
        when = stamp(mod.get("installed"), exact=True)
        tree.setHeaderLabel(f"{mod.get('hook_label','RPK dates unknown')}   ·   Compared with {when}")
        tree.setToolTip("Modified dates are a compatibility hint. A newer pack may have changed unrelated entries.")
        tree.setWordWrap(True)
        stale = set(mod.get("stale", []))
        for file,entries in sorted(mod["hooks"].items(),key=lambda pair: (pair[0] not in stale, pair[0])):
            pack_time = self.manager.lib.rpk_times.get(file)
            status = ("Newer" if file in stale else "Unknown" if file in mod.get("unknown_hooks",[]) else "Up to date")
            item = QTreeWidgetItem(tree,[f"{file}   ·   {len(entries)} entries\n{status}   ·   {stamp(pack_time, exact=True)}"])
            if file in stale:
                item.setForeground(0,self.colors[6])
            for uid in entries:
                QTreeWidgetItem(item,[self.entry(file,uid)])
        layout.addWidget(tree,1)
        actions = []
        if mod.get("path"):
            actions.append(button("Open mod folder",lambda:self.mod_action("folder",key)))
        if key.isdecimal():
            actions.append(button("Steam Workshop",lambda:self.mod_action("workshop",key)))
        if any(key in keys for _,keys,_ in self.groups):
            actions.append(button("Conflicts",lambda:self.show_conflicts(key)))
        line(layout,*actions,None,button("Close",dialog.accept))
        dialog.exec()

    def names(self,ids):
        return "  ·  ".join(self.mod(k)["name"] for k in ids)

    def show_conflicts(self,key=None):
        dialog,layout = self.dialog("Potential conflicts",820,565)
        groups = [(file,keys,{uid:list_ for uid,list_ in shared.items() if not key or key in list_})
                  for file,keys,shared in self.groups if not key or key in keys]
        layout.addWidget(label(f"{len(groups)} shared RPKs   ·   {sum(len(g[2]) for g in groups)} shared resource IDs","title"))
        hint = label("Enabled mods only. A shared ID may still involve different properties. File-only matches are weaker evidence.","muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        query = search("Search by file, mod, entry or ID")
        layout.addWidget(query)
        tree = QTreeWidget()
        tree.setWordWrap(True)
        tree.setHeaderHidden(True)
        tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(tree,1)
        for i,(file,keys,shared) in enumerate(groups):
            desc = f"{len(shared)} shared IDs" if shared else "file only"
            node = QTreeWidgetItem(tree,[f"{file}   ·   {len(keys)} mods   ·   {desc}"])
            QTreeWidgetItem(node,[self.names(keys)])
            for uid,owners in shared.items():
                QTreeWidgetItem(node,[self.entry(file,uid)+"\n"+self.names(owners)])
            node.setExpanded(i==0)
        def filter_groups(value):
            value = value.casefold()
            for i in range(tree.topLevelItemCount()):
                node = tree.topLevelItem(i)
                found = value in node.text(0).casefold() or any(
                    value in node.child(j).text(0).casefold() for j in range(node.childCount()))
                node.setHidden(not found)
                node.setExpanded(found and (bool(value) or i==0))
        query.textChanged.connect(filter_groups)
        line(layout,None,button("Close",dialog.accept))
        dialog.exec()

    def start_test(self):
        enabled = self.data["enabled"]
        n = len(enabled)
        first = enabled[:(n+1)//2]
        try:
            actual = trial_order(self.mods, self.ids, first)
            all_ids = trial_order(self.mods, self.ids, enabled)
        except ValueError as exc:
            self.error(exc)
            return
        restored = [k for k in all_ids if k not in enabled]
        note = ("\n\nRequired mods currently off or outside this playlist will be enabled only for trials that need them.\n"
                +self.names(restored)) if restored else ""
        if self.continue_game.isChecked():
            note = "\n\nContinue latest save is on for test trials." + note
        prompt = QMessageBox(QMessageBox.Question, "Start binary test?",
                             f"Test {len(first)} of {n} candidates first? "
                             f"The first trial loads {len(actual)} mods including requirements.",
                             QMessageBox.Yes | QMessageBox.No, self)
        prompt.setDefaultButton(QMessageBox.No)
        prompt.setInformativeText(
            "By default, Worked switches to the other half. To check for interactions, "
            "keep passing mods enabled and add half of the remaining candidates each time.\n\n"
            "Trials leave the playlist unchanged. Use a separate save and exit the game "
            "before reporting the result." + note)
        cumulative = QCheckBox("Keep passing mods enabled (cumulative)")
        prompt.setCheckBox(cumulative)
        if prompt.exec() == QMessageBox.Yes:
            self.act("start", cumulative=cumulative.isChecked())
        prompt.deleteLater()

    def show_trial(self):
        t = self.test
        self.trial.setVisible(bool(t))
        if not t:
            return
        result = t.get("result") if not t.get("manual") else None
        busy = self.data["busy"]
        paused = t.get("paused")
        kept, candidates = trial_parts(t)
        if paused:
            message = "Test paused   ·   Launch game uses the full enabled playlist."
        elif self.draft is not None and not t["launched"]:
            message = "Manual selection   ·   Use Test selection or Reset in Test grid."
        elif result=="suspect" and t.get("kept"):
            message = "Failed when added to the working group   ·   " + self.names(t["pool"])
        elif result=="suspect":
            failed = next(h for h in reversed(t["history"]) if not h.get("manual"))
            with_deps = len(failed["ids"]) > 1
            message = ("Failed with dependencies   ·   " if with_deps else "Failed alone   ·   ")+self.names(t["pool"])
        elif result=="passed":
            message = "All enabled mods worked together."
        elif result and t.get("cumulative"):
            message = "Inconclusive. The earlier failure did not repeat."
        elif result:
            message = "Inconclusive. Check dependencies or interactions between halves."
        elif not candidates:
            message = "Manual test   ·   Select the next group in Test grid."
        else:
            question = "Exit the game to report the result" if busy else "Did it work?" if t["launched"] else "Ready to launch"
            count = len(candidates)
            extra = len(t["actual"]) - count - len(kept) if "actual" in t else 0
            required = f" + {extra} required" if extra else ""
            selection = (f"Manual   ·   {count} selected" if t.get("manual") else
                         f"Cumulative   ·   {len(kept)} kept + {count} new" if t.get("cumulative")
                         else f"{count} of {len(t['pool'])} candidates")
            message = f"Trial {len(t['history'])+1}   ·   {selection}{required}   ·   {question}"
        self.question.setText(message)
        visible = {"stop", "resume" if paused else "pause"}
        if not paused and candidates and (self.draft is None or t["launched"]):
            visible.add("trial")
            if t["launched"]:
                visible.update(("pass", "fail"))
        for op,btn in self.trial_actions.items():
            btn.setVisible(op in visible)
            btn.setEnabled(not busy)
        self.trial_actions["trial"].setText("Retry" if t["launched"] else "Launch trial")
        self.trial_actions["stop"].setText("Finish" if result else "End test")

    def history(self):
        t = self.test
        lines = []
        def details(trial, candidates, actual):
            kept = trial.get("kept", [])
            lines.append(("Added   ·   " if kept else "") + self.names(candidates))
            if kept:
                lines.append("Kept enabled   ·   " + self.names(kept))
            selected = set(kept + candidates)
            extra = [key for key in actual if key not in selected]
            if extra:
                lines.append("Restored requirements   ·   " + self.names(extra))
        kept, candidates = trial_parts(t)
        if candidates:
            lines.append("Manual trial" if t.get("manual") else "Current trial")
            details(dict(kept=kept), candidates, t.get("actual", []))
        elif t["pool"]:
            lines.extend(["Remaining candidates", self.names(t["pool"])])
        else:
            lines.append(self.question.text())
        for i,h in enumerate(t["history"],1):
            candidates = h.get("candidates",h["ids"])
            title = "Manual trial" if h.get("manual") else "Trial"
            lines.extend(["",f"{title} {i}   ·   "+("Worked" if h["passed"] else "Failed")])
            details(h, candidates, h["ids"])
        self.info("Temporary test playlist","\n".join(lines))

