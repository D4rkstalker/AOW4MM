"""Windows desktop entry point for AoW4 Mod Manager."""
import os
from pathlib import Path
import sys
import traceback
from i18n import tr


def main():
    frozen = getattr(sys, "frozen", False)
    root = Path(sys.executable if frozen else __file__).resolve().parent
    venv = root / ".venv" / "Scripts" / Path(sys.executable).name
    if not frozen and venv.exists() and Path(sys.prefix) != root / ".venv":
        import subprocess
        return subprocess.call([str(venv), str(root / "app.py"), *sys.argv[1:]])

    from PySide6.QtCore import QLockFile
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox
    from widgets import LanguagePicker, StandardTranslator
    from desktop import Window
    from manager import Manager, ROOT, load, save
    from folders import FolderDialog
    from locations import FolderError

    app = QApplication(sys.argv)
    settings = load(root / "data/settings.json", {})
    language = LanguagePicker(root, settings.get("language"))
    translator = StandardTranslator(app)
    app.installTranslator(translator)
    app.setStyle("Fusion")
    app.setWindowIcon(QIcon(str(ROOT / "ui/crest.svg")))
    if "--smoke-test" in sys.argv:
        return smoke_test(app, root, ROOT, language)
    (root / "data").mkdir(exist_ok=True)
    lock = QLockFile(str(root / "data/desktop.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, tr("app.short_name"), tr("app.locked"))
        return 1
    while True:
        try:
            manager = Manager()
            break
        except FolderError as exc:
            picker = FolderDialog(root / "data", message=str(exc))
            if not picker.exec():
                return 0
            save(root / "data/folders.json", picker.manual)
    window = Window(manager, language)
    window.check_playlists()
    window.show()
    return app.exec()


def smoke_test(app, root, resources, language):
    """Exercise the packaged runtime and native controls without touching game data."""
    from tempfile import TemporaryDirectory
    from desktop import Window
    from manager import Manager, HOME
    with TemporaryDirectory() as scratch:
        base = Path(scratch)
        doc = base / "Age of Wonders 4"
        (doc / "mods").mkdir(parents=True)
        workshop = base / "workshop/content/1669000"
        (workshop / "123").mkdir(parents=True)
        (workshop / "123/Smoke.acp").write_bytes(b"TEST.RPK\0")
        manager = Manager(base / "data", doc, base / "game", workshop)
        window = Window(manager, language)
        window.check_playlists()
        window.show()
        app.processEvents()
        ok = (root == HOME and (resources / "ui/crest.svg").is_file()
              and window.language.itemData(0) == "en" and window.language.isVisible()
              and window.windowTitle() == language.catalogs[language.currentData()].get("app.title", tr("app.title"))
              and not app.windowIcon().pixmap(32, 32).isNull()
              and window.left.topLevelItemCount() == 1 and not window.grab().isNull())
        window.close()
        return 0 if ok else 1


def report(kind, value, tb):
    text = "".join(traceback.format_exception(kind, value, tb))
    if sys.stderr:
        print(text, file=sys.stderr)
    if os.name == "nt" and "--smoke-test" not in sys.argv:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, tr("app.short_name"), 16)


if __name__ == "__main__":
    sys.excepthook = report
    sys.exit(main())

