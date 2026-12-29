"""Build, smoke-test and zip the Windows desktop manager. Run via Build portable.cmd."""
from hashlib import sha256
from importlib import metadata
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "dist"
WORK = ROOT / "build"
NAME = "AOW4MM"
SOURCE = ["app.py", "desktop.py", "folders.py", "library.py", "locations.py", "manager.py", "playsets.py", "playlist_dialog.py", "test_playsets.py",
          "steam.py", "widgets.py", "test_manager.py", "test_desktop.py", "test_locations.py",
          "test_cloning.py", "i18n.py", "test_i18n.py", "locales/en.json",
          "build_portable.py", "requirements.txt", "requirements-build.txt",
          "Start AOW4MM.cmd", "Build portable.cmd", "README.md", "ui/crest.svg", "ui/down.svg",
          "ui/checked.svg", "notices/GPL-3.0-only.txt", "notices/LGPL-3.0-only.txt"]


def icon():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QIcon
    app = QApplication.instance() or QApplication([])
    images = []
    for size in (16, 32, 48, 64, 128, 256):
        image = QIcon(str(ROOT / "ui/crest.svg")).pixmap(size, size)
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        if not image.save(buf, "PNG"):
            raise RuntimeError("Could not render the application icon.")
        images.append((size % 256, bytes(buf.data())))
    result = WORK / "crest.ico"
    with result.open("wb") as f:
        f.write(struct.pack("<HHH", 0, 1, len(images)))
        offset = 6 + 16*len(images)
        for side, image in images:
            f.write(struct.pack("<BBBBHHII",side,side,0,0,1,32,len(image),offset))
            offset += len(image)
        for _, image in images:
            f.write(image)
    return result


def smoke(executable):
    # Run an isolated copy with no developer interpreter, venv or bundled files on PATH.
    with tempfile.TemporaryDirectory(prefix="AoW4 portable test ") as scratch:
        path = Path(scratch) / executable.name
        shutil.copyfile(executable, path)
        env = {k:v for k,v in os.environ.items() if not k.upper().startswith(("PYTHON","VIRTUAL_ENV","QT_"))}
        env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        env["QT_QPA_PLATFORM"] = "offscreen"
        subprocess.run([str(path), "--smoke-test"], cwd=scratch, env=env, check=True, timeout=120)


def release(executable):
    archive = OUT / "AOW4MM-Windows-x64.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.write(executable, executable.name, compress_type=zipfile.ZIP_STORED)
        bundle.mkdir("locales")
        bundle.write(ROOT/"README.md","README.md")
        bundle.write(Path(sys.base_prefix)/"LICENSE.txt","notices/Python.txt")
        dist = metadata.distribution("pyinstaller")
        license_path = next(file for file in dist.files if file.name == "COPYING.txt")
        bundle.write(dist.locate_file(license_path), "notices/PyInstaller.txt")
        bundle.writestr("notices/Components.txt",
            "Python " + sys.version.split()[0] + "   https://www.python.org/downloads/\n"
            "PyInstaller bootloader " + dist.version + "   https://pyinstaller.org/\n"
            "Qt, PySide6 Essentials and Shiboken6 " + metadata.version("PySide6-Essentials") +
            "   The Qt Company and contributors, LGPL v3\n"
            "https://code.qt.io/cgit/qt/qtbase.git/\nhttps://code.qt.io/cgit/pyside/pyside-setup.git/\n"
            "https://download.qt.io/archive/qt/\n"
            "The source directory includes the build scripts. To use a modified Qt runtime, "
            "install the replacement wheels in .build-venv, then run .build-venv\\Scripts\\python.exe build_portable.py.\n")
        for relative in SOURCE:
            bundle.write(ROOT / relative, "source/" + relative)
    with zipfile.ZipFile(archive) as bundle:
        if bundle.testzip() is not None:
            raise RuntimeError("Archive integrity check failed.")
    with (OUT/"SHA256SUMS.txt").open("w",encoding="utf-8") as sums:
        for file in (archive, executable):
            sums.write(f"{sha256(file.read_bytes()).hexdigest()}  {file.name}\n")
    print("Verified", archive, flush=True)


def main():
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise SystemExit("Build with 64-bit Python on Windows.")
    os.chdir(ROOT)
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    WORK.mkdir(exist_ok=True)
    OUT.mkdir(exist_ok=True)
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-v"], check=True)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--noupx",
                    "--windowed", "--onefile", "--name", NAME, "--icon", str(icon()),
                    "--specpath", str(WORK), "--workpath", str(WORK/"work"), "--distpath", str(OUT),
                    "--add-data", str(ROOT/"ui") + ":ui", "--hidden-import", "PySide6.QtSvg",
                    "--add-data", str(ROOT/"locales/en.json") + ":locales",
                    str(ROOT/"app.py")], check=True)
    executable = OUT/(NAME+".exe")
    smoke(executable)
    release(executable)


if __name__ == "__main__":
    main()

