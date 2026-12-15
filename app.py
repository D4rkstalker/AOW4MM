"""Windows desktop entry point for AoW4 Mod Manager."""
import os
from pathlib import Path
import sys
import traceback


def main():
    root = Path(__file__).resolve().parent
    venv = root / ".venv" / "Scripts" / Path(sys.executable).name
    if venv.exists() and Path(sys.prefix) != root / ".venv":
        import subprocess
        return subprocess.call([str(venv), str(root / "app.py"), *sys.argv[1:]])

    from PySide6.QtCore import QLockFile
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox
    from desktop import Window
    from manager import Manager, save
    from folders import FolderDialog
    from locations import FolderError

    app = QApplication(sys.argv)
    app.setApplicationName("Age of Wonders 4 Mod Manager")
    app.setStyle("Fusion")
    app.setWindowIcon(QIcon(str(root / "ui/crest.svg")))
    (root / "data").mkdir(exist_ok=True)
    lock = QLockFile(str(root / "data/desktop.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, "AoW4 Mod Manager", "The manager is already open or its data folder is locked.")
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
    window = Window(manager)
    window.show()
    return app.exec()


def report(kind, value, tb):
    text = "".join(traceback.format_exception(kind, value, tb))
    if sys.stderr:
        print(text, file=sys.stderr)
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "AoW4 Mod Manager", 16)


if __name__ == "__main__":
    sys.excepthook = report
    sys.exit(main())

