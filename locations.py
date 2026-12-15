"""Find AoW4 folders independently of the manager's installation."""
import json
import os
from pathlib import Path
import re


class FolderError(ValueError):
    """A location needs user attention before the game can be managed."""


TITLE = "Age of Wonders 4"
APP_ID = "1669000"
KEYS = ("documents", "game", "workshop")
LABELS = ("Game Documents", "Game installation", "Steam Workshop")


def registry(hive, key, value):
    if os.name != "nt":
        return None
    import winreg
    try:
        with winreg.OpenKey(getattr(winreg, hive), key) as handle:
            result = winreg.QueryValueEx(handle, value)[0]
            return Path(os.path.expandvars(result)) if result else None
    except OSError:
        return None


def document_roots():
    # The Windows Documents folder can be redirected, including to OneDrive.
    if os.name == "nt":
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            yield Path(buf.value)
    personal = registry("HKEY_CURRENT_USER",
                        r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
                        "Personal")
    if personal:
        yield personal
    yield Path.home() / "Documents"
    for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        if os.environ.get(name):
            yield Path(os.environ[name]) / "Documents"
    yield Path.home() / "OneDrive/Documents"


def steam_roots():
    for hive, key, name in (
        ("HKEY_CURRENT_USER", r"Software\Valve\Steam", "SteamPath"),
        ("HKEY_LOCAL_MACHINE", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        ("HKEY_LOCAL_MACHINE", r"SOFTWARE\Valve\Steam", "InstallPath"),
    ):
        root = registry(hive, key, name)
        if root:
            yield root
    yield Path(os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"
    yield Path(os.getenv("ProgramFiles", r"C:\Program Files")) / "Steam"


def config_text(path):
    try:
        return path.read_text("utf-8-sig", errors="replace")
    except OSError:
        return ""


def steam_libraries(roots):
    # Steam's current VDF uses a "path" field. Old libraries use numeric keys.
    libraries = []
    for root in dict.fromkeys(roots):
        libraries.append(root / "steamapps")
        for source in ("steamapps/libraryfolders.vdf", "config/libraryfolders.vdf"):
            for value in re.findall(r'^\s*"(?:path|\d+)"\s*"([^"]+)"',
                                    config_text(root / source), re.M | re.I):
                base = Path(value.replace("\\\\", "\\"))
                if base.is_absolute():
                    libraries.append(base / "steamapps")
    return list(dict.fromkeys(libraries))


def valid_documents(path):
    if not path.is_dir() or (path / "AOW4.exe").exists():
        return False
    # A stray content_load.json alone is not a reliable identifier.
    if (path / TITLE / "launcher-v2.sqlite").is_file():
        return False
    named = path.name.casefold() == TITLE.casefold()
    return ((named and any((path / name).exists() for name in
                           ("launcher-v2.sqlite", "mods", "Config", "game_data.json", "content_load.json")))
            or ((path / "mods").is_dir() and any((path / marker).is_file()
                for marker in ("launcher-v2.sqlite", "content_load.json"))))


def valid_game(path):
    return (path / "AOW4.exe").is_file()


def valid_workshop(path):
    if not path.is_dir():
        return False
    if path.name == APP_ID:
        return True
    if path.name.isdecimal():
        return False
    try:
        return any(folder.name.isdecimal() and any(folder.glob("*.acp"))
                   for folder in path.iterdir() if folder.is_dir())
    except OSError:
        return False


def discover():
    docs = [base / "Paradox Interactive" / TITLE for base in dict.fromkeys(document_roots())]
    doc = next((p for p in docs if valid_documents(p)), docs[0])
    libraries = steam_libraries(steam_roots())
    games = []
    for apps in libraries:
        manifest = config_text(apps / f"appmanifest_{APP_ID}.acf")
        match = re.search(r'"installdir"\s*"([^"]+)"', manifest, re.I)
        if match and Path(match[1]).name == match[1] and match[1] not in (".", ".."):
            games.append(apps / "common" / match[1])
    games.extend(apps / "common" / TITLE for apps in libraries)
    game = next((p for p in games if valid_game(p)), games[0])
    # Prefer the game's own library but support separately located downloads.
    workshops = [p / "workshop/content" / APP_ID for p in dict.fromkeys([game.parent.parent, *libraries])]
    present = [p for p in workshops if p.is_dir()]
    workshop = next((p for p in present if any(p.glob("*/*.acp"))), (present or workshops)[0])
    return doc, game, workshop


def overrides(data):
    source = data / "folders.json"
    if not source.is_file():
        return {}
    try:
        paths = json.loads(source.read_text("utf-8-sig"))
        if not isinstance(paths, dict) or not all(isinstance(v, str) for v in paths.values()):
            raise ValueError()
    except ValueError as exc:
        raise FolderError("Saved folder settings could not be read. Choose folders again.") from exc
    return {name: paths[name] for name in KEYS if paths.get(name)}


def resolve(automatic, manual):
    doc, game, workshop = (Path(os.path.expandvars(manual[key])) if key in manual else fallback
                           for key, fallback in zip(KEYS, automatic))
    if "game" in manual and "workshop" not in manual and game.parent.name.casefold() == "common":
        sibling = game.parent.parent / "workshop/content" / APP_ID
        if sibling.is_dir() and (not workshop.is_dir() or any(sibling.glob("*/*.acp"))):
            workshop = sibling
    return doc, game, workshop


def problems(paths, manual):
    doc, game, workshop = paths
    errors = []
    if not doc.is_absolute() or not valid_documents(doc):
        errors.append("Choose the Age of Wonders 4 user folder inside Documents / Paradox Interactive.")
    if not game.is_absolute() or not valid_game(game):
        errors.append("Choose the installation folder containing AOW4.exe.")
    if "workshop" in manual and (not workshop.is_absolute() or not valid_workshop(workshop)):
        errors.append("Choose the 1669000 folder or a folder containing numeric Workshop mod subfolders.")
    return errors


def configured(data):
    manual = overrides(data)
    paths = resolve(discover(), manual)
    issues = problems(paths, manual)
    if issues:
        raise FolderError("\n".join(issues))
    return paths

