"""Exercise the native controls with an isolated, offscreen QApplication."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from manager import Manager

os.environ["QT_QPA_PLATFORM"] = "offscreen"
try:
    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QComboBox, QSpinBox
    from desktop import Window
except ModuleNotFoundError as exc:
    if exc.name != "PySide6":
        raise
    QApplication = None


@unittest.skipIf(QApplication is None, "Use the project .venv for native controls")
class NativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        ws = root/"workshop/content/1669000"
        for key in ["1", "2", "3", "4"]:
            folder = ws / key
            folder.mkdir(parents=True)
            (folder/"test.acp").write_bytes(b"TEST.RPK\0")
        (root/"mods").mkdir()
        self.paths = (root/"data",root,root/"game",ws)
        manager = Manager(*self.paths)
        manager.act(dict(op="order",rev=manager.rev,ids=["2","3"]))
        manager.cache = {"patches":[dict(title=str(i), date=i) for i in range(10,15)]}
        for key,m in manager.lib.mods.items():
            m["updated"] = int(key)+9
        self.w = Window(manager)
        self.w.resize(1200,750)
        self.w.show()
        self.app.processEvents()
        self.addCleanup(self.w.close)

    def click(self,tree,row,offset):
        y = tree.visualItemRect(tree.topLevelItem(row)).center().y()
        QTest.mouseClick(tree.viewport(),Qt.LeftButton,Qt.NoModifier,QPoint(tree.viewport().width()-offset,y))
        self.app.processEvents()

    def test_folder_dialog(self):
        from folders import FolderDialog
        data, doc, game, workshop = self.paths
        (doc / "content_load.json").write_text("{}")
        game.mkdir()
        (game / "AOW4.exe").touch()
        with patch("locations.discover", return_value=(doc, game, workshop)):
            dialog = FolderDialog(data,self.w)
            self.assertTrue(dialog.save_button.isEnabled())
            dialog.fields["documents"].setText(str(game))
            self.assertFalse(dialog.save_button.isEnabled())
            with patch("folders.QFileDialog.getExistingDirectory",return_value=str(doc)):
                dialog.browse("documents")
            self.assertTrue(dialog.save_button.isEnabled())
            self.assertEqual(dialog.manual,{"documents":str(doc)})
            dialog.reset()
            self.assertEqual(dialog.manual,{})
            self.assertTrue(dialog.save_button.isEnabled())
            dialog.reject()

    def test_native_controls(self):
        w = self.w
        self.assertEqual(w.left.topLevelItemCount(),4)
        w.hide.click()
        self.assertEqual(w.left.topLevelItemCount(),2)
        self.click(w.right,0,65)
        self.assertEqual(w.ids,["2","3"])
        self.assertEqual(w.data["enabled"],["3"])
        self.assertEqual(w.left.topLevelItemCount(),2)
        w.scope.setCurrentIndex(2)
        self.assertEqual(w.right.topLevelItemCount(),1)
        self.click(w.right,0,24)
        self.assertEqual(w.ids,["3"])
        self.assertEqual(w.left.topLevelItemCount(),3)
        self.click(w.left,0,24)
        self.assertEqual(w.ids,["3","1"])
        w.dark.click()
        self.assertTrue(w.manager.prefs["dark"])
        saved = Manager(*self.paths)
        self.assertTrue(saved.prefs["hide"])
        self.assertTrue(saved.prefs["dark"])
        self.assertEqual(saved.enabled(),["3","1"])

    def test_clone_menu_and_rpk_filter(self):
        w = self.w
        (self.paths[1]/"content_load.json").write_text("{}")
        menu = w.menu("2")
        with patch.object(w, "refresh") as refresh:
            next(a for a in menu.actions() if a.text()=="Clone local").trigger()
            refresh.assert_called_once_with("clone",("2","test.acp"))
        self.assertFalse(any(a.text()=="Clone local" for a in w.menu("local:test").actions()))
        w.mods["2"]["stale"] = ["TEST.RPK"]
        w.rpk_filter.click()
        w.scope.setCurrentText("Newer RPKs")
        self.assertEqual(w.left.topLevelItemCount(),1)
        self.assertEqual(w.right.topLevelItemCount(),1)
        self.assertEqual(w.manager.enabled(),["2","3"])

    def test_workshop_menu_opens_steam_client(self):
        key = "3469068865"
        menu = self.w.menu(key)
        item = next(a for a in menu.actions() if a.text() == "Open in Steam Workshop")
        with patch("desktop.QDesktopServices.openUrl", return_value=True) as opened:
            item.trigger()
            opened.assert_called_once()
            self.assertEqual(opened.call_args.args[0].toString(), "steam://url/CommunityFilePage/3469068865")
        with patch("desktop.QDesktopServices.openUrl", return_value=False) as opened, patch.object(self.w, "error") as error:
            item.trigger()
            opened.assert_called_once()
            error.assert_called_once()
        self.assertFalse(any("Workshop" in a.text() for a in self.w.menu("local:test").actions()))

    def test_threshold_and_menu(self):
        w = self.w
        def threshold():
            dialog = QApplication.activeModalWidget()
            dialog.findChild(QSpinBox).setValue(3)
            dialog.accept()
        QTimer.singleShot(0,threshold)
        w.edit_cutoff()
        w.old.click()
        self.assertEqual(w.left.topLevelItemCount(),2)
        menu = w.menu("2")
        with patch.object(w.manager,"open_folder") as opened:
            menu.actions()[0].trigger()
            opened.assert_called_once_with("2")
        next(a for a in menu.actions() if a.text()=="Disable mod").trigger()
        self.assertEqual(w.data["enabled"],["3"])
        self.assertEqual(w.groups,[])
        def by_date():
            dialog = QApplication.activeModalWidget()
            dialog.findChild(QComboBox).setCurrentIndex(1)
            dialog.accept()
        QTimer.singleShot(0,by_date)
        w.edit_cutoff()
        self.assertEqual(w.left.topLevelItemCount(),4)
        self.assertTrue(Manager(*self.paths).prefs["cutoff"])

    def test_grouping_and_dialogs(self):
        w = self.w
        w.group.click()
        self.assertEqual(w.left.topLevelItemCount(),1)
        self.assertEqual(w.left.topLevelItem(0).childCount(),4)
        for display in (w.sources,w.patch_history,w.show_conflicts,lambda:w.details("2")):
            QTimer.singleShot(0,lambda:QApplication.activeModalWidget().reject())
            display()

    def test_name_only_in_both_panes(self):
        w = self.w
        w.mods["2"].update(name="Ice Age", description="Hidden", uploader="Hidden",
                           author="Hidden", hooks={"HIDDEN.RPK":[]})
        for search,tree in [(w.query,w.left),(w.find,w.right)]:
            search.setText("HIDDEN")
            self.assertEqual(tree.topLevelItemCount(),0)
            search.setText("age")
            self.assertEqual(tree.topLevelItemCount(),1)
            search.setText("2")
            self.assertEqual(tree.topLevelItemCount(),0)

    def test_required_mod_prompt(self):
        w = self.w
        w.manager.lib.mods["4"]["deps"] = ["1","2"]
        w.mod_action("toggle","2")
        with patch.object(w,"confirm",return_value=False) as prompt:
            w.mod_action("add","4")
            prompt.assert_called_once()
            self.assertEqual(w.data["enabled"],["3"])
            self.assertEqual(w.ids,["2","3"])
        with patch.object(w,"confirm",return_value=True):
            w.mod_action("add","4")
        self.assertEqual(set(w.data["enabled"]),set("1234"))
        w.mod_action("toggle","2")
        self.assertEqual(w.off,{"2","4"})

    def test_playlist_sort_is_visual_only(self):
        w = self.w
        ids = ["2","3","1","4"]
        w.act("order",ids=ids.copy())
        w.mods["2"].update(name="Zulu",uploader="Ada")
        w.mods["3"].update(name="Beta",uploader="Xander")
        w.mods["1"].update(name="Alpha",uploader="Eva")
        w.mods["4"].update(name="Gamma",uploader="Bo")
        before = w.manager.file.read_bytes()
        def visible():
            return [w.right.topLevelItem(i).data(0,Qt.UserRole) for i in range(w.right.topLevelItemCount())]
        for mode,expected in [("Name","1342"),("Last updated","4321"),("Uploader","2413")]:
            w.playlist_sort.setCurrentText(mode)
            self.assertEqual(visible(),list(expected))
            self.assertEqual(w.positions,{key:i for i,key in enumerate(ids,1)})
            self.assertFalse(w.right.dragEnabled())
            w.move_mod("2",3)
            self.assertEqual(w.manager.enabled(),ids)
            self.assertEqual(w.manager.file.read_bytes(),before)
        w.find.setText("a")
        self.assertEqual(visible(),list("413"))
        w.find.clear()
        w.playlist_sort.setCurrentIndex(0)
        self.assertEqual(visible(),ids)
        self.assertTrue(w.right.dragEnabled())
        w.playlist_sort.setCurrentText("Last updated")
        with patch.object(w.manager,"launch") as launch:
            w.act("launch")
            launch.assert_called_once_with(ids)
            w.act("start")
            launch.assert_called_with(ids[:2])
            w.act("pass")
            launch.assert_called_with(ids[2:])
            w.act("stop")

    def test_sorted_actions_use_mod_identity(self):
        w = self.w
        w.playlist_sort.setCurrentText("Last updated")
        self.click(w.right,0,65)
        self.assertEqual(w.off,{"3"})
        self.assertEqual(w.ids,["2","3"])
        w.scope.setCurrentIndex(2)
        self.click(w.right,0,24)
        self.assertEqual(w.ids,["2"])

