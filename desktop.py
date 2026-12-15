"""Native playlist editor. All changes to the game go through Manager."""
from collections import Counter, defaultdict
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDateEdit, QDialog, QDialogButtonBox,
                               QFrame, QInputDialog, QLineEdit, QMainWindow, QMenu, QMessageBox,
                               QSizePolicy, QSpinBox, QSplitter, QTextBrowser, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from manager import ROOT, EnableRequired, conflicts, outdated, subset, save, trial_order
from library import Library
from folders import FolderDialog
import steam
from widgets import ModList, button, combo, label, line, stamp, theme, thumbnail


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
        self.launch = button("▶   Launch game",lambda:self.act("launch"),"launch")
        line(main,label("Playlist","muted"),self.playlist,self.manage,self.new,None,self.test_button,self.launch)
        self.trial = QFrame()
        self.trial.setObjectName("panel")
        trial = QVBoxLayout(self.trial)
        self.question = label("")
        self.question.setWordWrap(True)
        self.trial_actions = {op:button(title, lambda op=op:self.act(op)) for op,title in
                              [("pass","Worked"),("fail","Failed"),("trial","Retry"),("stop","End test")]}
        line(trial,(self.question,1),button("Trial details",self.history),*self.trial_actions.values())
        main.addWidget(self.trial)
        self.split = QSplitter()
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(16)
        main.addWidget(self.split,1)
        self.left = ModList(self)
        self.right = ModList(self,True)
        self.left.action.connect(self.mod_action)
        self.right.action.connect(self.mod_action)
        self.build_library()
        self.build_order()
        self.split.setSizes([690,640])
        self.status = label("Saved locally","muted")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.patch_link = button("",self.patch_history,"ghost")
        line(main, self.patch_link, (self.status,1))
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.render()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1400)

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
        self.old = QCheckBox("Outdated")
        self.old.setToolTip("Filter by release count or calendar cutoff")
        self.old.toggled.connect(self.filter_library)
        self.cutoff = button("", self.edit_cutoff, "ghost","Set the outdated threshold")
        line(panel,self.hide,self.old,self.rpk_filter,None,self.cutoff,margin=15,gap=10)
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
        self.test = d["test"]
        self.ids = d["lists"][d["current"]]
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
        self.launch.setText("Game running" if d["busy"] else "▶   Launch game")
        can_launch = not (d["busy"] or self.test or set(self.absent)-self.off)
        self.launch.setEnabled(can_launch)
        self.launch.setToolTip("Disable or remove missing mods first" if set(self.absent)-self.off else "Launch enabled mods")
        self.test_button.setEnabled(can_launch and bool(d["enabled"]))
        self.show_trial()
        self.patch_link.setText(f"Patch history   ·   {len(d['patches'])} releases")
        self.note()
        self.filter_library()
        self.filter_order()

    def note(self, text=""):
        d = self.data
        if self.worker:
            text = {"sync":"Contacting Steam…", "clone":"Copying to local mods…"}.get(self.worker.op, "Scanning files…")
        elif not text and d["warnings"]:
            text = d["warnings"][0]
        self.status.setText(text or d["message"] or f"Saved locally   ·   Steam sync   {stamp(d['checked'])}")
        self.status.setToolTip(text or "\n".join(d["warnings"]) or self.status.text())

    def filter_library(self):
        query = self.query.text().strip().casefold()
        source = self.source.currentIndex()
        cutoff = self.prefs["cutoff"]
        n = self.prefs["threshold"]
        self.cutoff.setText(f"Before {cutoff}  ▾" if cutoff else f"≥ {n} update{'s' if n != 1 else ''}  ▾")
        keys = []
        for key, m in self.mods.items():
            if self.prefs["hide"] and key in self.positions:
                continue
            if self.rpk_filter.isChecked() and not m.get("stale"):
                continue
            if self.old.isChecked() and not outdated(m,self.prefs):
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
        for tree in [self.left,self.right]:
            tree.viewport().update()

    def hide_changed(self):
        self.manager.settings(hide=self.hide.isChecked())
        self.prefs = self.manager.prefs
        self.filter_library()

    def edit_cutoff(self):
        dialog, layout = self.dialog("Outdated threshold",440,205)
        mode = combo(["At least this many game updates behind","Last updated before this date"])
        count = QSpinBox()
        count.setRange(1,999)
        count.setValue(self.prefs["threshold"])
        date = QDateEdit()
        date.setDisplayFormat("dd MMM yyyy")
        date.setCalendarPopup(True)
        date.setDate(QDate.fromString(self.prefs["cutoff"],Qt.ISODate) if self.prefs["cutoff"] else QDate.currentDate())
        def show_mode(i):
            count.setVisible(i==0)
            date.setVisible(i==1)
        layout.addWidget(mode)
        layout.addWidget(count)
        layout.addWidget(date)
        mode.currentIndexChanged.connect(show_mode)
        mode.setCurrentIndex(int(bool(self.prefs["cutoff"])))
        show_mode(mode.currentIndex())
        layout.addWidget(label("Applies to all playlists. Unknown dates are excluded.","muted"))
        actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        if dialog.exec():
            self.manager.settings(threshold=count.value(),cutoff=date.date().toString(Qt.ISODate) if mode.currentIndex() else None)
            self.prefs = self.manager.prefs
            self.filter_library()

    def act(self,op,**args):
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
        except Exception as exc:
            self.error(exc)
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
        for text,op in [("Rename","rename"),("Duplicate","copy"),("Import Paradox playset…","import")]:
            item = menu.addAction(text)
            item.setEnabled(op!="import" or bool(self.data["imports"]))
            item.triggered.connect(lambda checked=False,op=op:self.naming(op))
        menu.addSeparator()
        delete = menu.addAction("Delete playlist…")
        delete.setEnabled(len(self.data["lists"])>1)
        if menu.exec(self.manage.mapToGlobal(self.manage.rect().bottomLeft())) == delete:
            if self.confirm("Delete playlist","Remove this playlist from the manager?"):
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
                self.render()
                self.note("Folders saved and library rescanned")
        dialog.deleteLater()

    def sources(self):
        text = "\n\n".join(f"{name}\n{value}" for name,value in zip(
            ["Documents","Game installation","Steam Workshop"],self.data["paths"]))
        self.info("Data sources",text+f"\n\nSteam returned {self.data['count']} items at the last sync on {stamp(self.data['checked'])}."
                  "\nRescan reads installed files, Steam subscriptions and Paradox playsets. Sync Steam refreshes Workshop metadata and patch history."
                  "\n\nClose the Paradox launcher before launching the game. Leave the manager open during play to restore content_load.json on exit."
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
        if self.confirm("Start binary test?",f"Test {len(first)} of {n} candidates first? "
                        f"The first trial loads {len(actual)} mods including requirements.\n\n"
                        "Each trial restores required packages automatically without editing the playlist. "
                        "Exit the game and report the result to continue. Use a separate save."+note):
            self.act("start")

    def show_trial(self):
        t = self.test
        self.trial.setVisible(bool(t))
        if not t:
            return
        result = t.get("result")
        busy = self.data["busy"]
        if result=="suspect":
            with_deps = len(t["history"][-1]["ids"]) > 1
            message = ("Failed with dependencies   ·   " if with_deps else "Failed alone   ·   ")+self.names(t["pool"])
        elif result:
            message = "Inconclusive. Check dependencies or interactions between halves."
        else:
            question = "Exit the game to report the result" if busy else "Did it work?" if t["launched"] else "Ready to launch"
            count = len(subset(t))
            extra = len(t.get("actual",subset(t))) - count
            required = f" + {extra} required" if extra else ""
            message = f"Trial {len(t['history'])+1}   ·   {count} of {len(t['pool'])} candidates{required}   ·   {question}"
        self.question.setText(message)
        for op,btn in self.trial_actions.items():
            btn.setVisible(op=="stop" or (not result and (op=="trial" or t["launched"])))
            btn.setEnabled(not busy)
        self.trial_actions["trial"].setText("Retry" if t["launched"] else "Launch trial")
        self.trial_actions["stop"].setText("Finish" if result else "End test")

    def history(self):
        t = self.test
        ids = t["pool"] if t.get("result") else subset(t)
        lines = ["Remaining candidates" if t.get("result") else "Current trial",self.names(ids)]
        def requirements(actual,candidates):
            extra = [key for key in actual if key not in candidates]
            if extra:
                lines.append("Restored requirements   ·   " + self.names(extra))
        if not t.get("result"):
            requirements(t.get("actual",ids),ids)
        for i,h in enumerate(t["history"],1):
            candidates = h.get("candidates",h["ids"])
            lines.extend(["",f"Trial {i}   ·   "+("Worked" if h["passed"] else "Failed"),self.names(candidates)])
            requirements(h["ids"], candidates)
        self.info("Temporary test playlist","\n".join(lines))

