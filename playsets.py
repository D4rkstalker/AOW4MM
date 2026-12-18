"""Paradox launcher playsets. Only write after comparing under a SQLite lock."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import tempfile
import time
from uuid import uuid4


class Diverged(ValueError):
    """The user must pick which version to keep before saving."""


def entries(state, name):
    if name not in state["lists"]:
        return None
    off = set(state["disabled"].get(name, ()))
    return [(key, key not in off) for key in state["lists"][name]]


def differences(left, right):
    names = dict.fromkeys([*left["lists"], *right["lists"]])
    return [name for name in names if entries(left, name) != entries(right, name)]


def matches(left, right):
    return left["current"] == right["current"] and not differences(left, right)


class Launcher:
    def __init__(self, db):
        self.rows, self.labels, self.mod_ids, self.playset_ids = {}, {}, {}, {}
        self.members = {}
        self.state = dict(lists={}, disabled={}, current=None)
        keys = {}
        for mid, sid, folder, title, status, stamp in db.execute(
                "SELECT id,steamId,dirPath,displayName,status,timeUpdated FROM mods"):
            if sid:
                key = str(sid)
            elif folder:
                key = "local:" + Path(folder).name.casefold()
            else:
                key = "launcher:" + mid
            keys[mid] = key
            if key not in self.mod_ids or status != "unsubscribed":
                self.mod_ids[key] = mid
                self.labels[key] = title or key
            if status != "unsubscribed":
                self.rows[key] = (title, stamp)

        for pid, name, current in db.execute(
                "SELECT id,name,isActive FROM playsets WHERE NOT isRemoved"):
            if name in self.playset_ids:
                raise ValueError(f"Rename the duplicate playlist “{name}” in the Paradox launcher.")
            self.playset_ids[name] = pid
            if current:
                if self.state["current"] is not None:
                    raise ValueError("Select a single active playlist in the Paradox launcher.")
                self.state["current"] = name
            members = self.members[name] = {}
            off = self.state["disabled"][name] = []
            for mid, enabled in db.execute(
                    "SELECT modId,enabled FROM playsets_mods WHERE playsetId=? ORDER BY position",
                    (pid,)):
                if mid not in keys or keys[mid] in members:
                    raise ValueError(f"Check “{name}” for duplicate or unregistered entries in the launcher.")
                members[keys[mid]] = mid
                if not enabled:
                    off.append(keys[mid])
            self.state["lists"][name] = list(members)

    def register(self, db, key, mods):
        # The manager may see a new download or a local clone before the launcher does.
        mod = mods.get(key)
        if not mod or mod.get("missing") or not Path(mod["path"]).is_dir():
            raise ValueError(f"Cannot register missing mod {key}. Install it or remove it from the playlist.")
        local = key.startswith("local:")
        if not local and not key.isdecimal():
            raise ValueError(f"Unknown launcher mod {key}.")
        mid = str(uuid4())
        db.execute("""INSERT INTO mods
                   (id, steamId, name, displayName, dirPath, status, source, timeUpdated, createdDate, isNew)
                   VALUES (?,?,?,?,?,'ready_to_play',?,?,?,0)""",
                   (mid, None if local else key, Path(mod["path"]).name if local else None,
                    mod["name"], mod["path"], "local" if local else "steam",
                    mod.get("updated") or None, int(time.time())))
        self.mod_ids[key] = mid
        return mid

    def apply(self, db, target, mods, rename):
        now = time.time_ns() // 1_000_000
        active = target["current"]
        owner = None
        if target["lists"].keys() - self.playset_ids.keys() and not rename:
            # Keep new private playsets in the same local profile as the active one.
            columns = {row[1] for row in db.execute("PRAGMA table_info(playsets)")}
            if "pdxUserId" in columns:
                row = db.execute("SELECT pdxUserId FROM playsets WHERE isActive AND NOT isRemoved").fetchone()
                owner = row[0] if row else None
        if self.state["current"] != active:
            db.execute("UPDATE playsets SET isActive=0 WHERE isActive AND NOT isRemoved")
        for name, pid in self.playset_ids.items():
            if name not in target["lists"] and name != rename:
                db.execute("UPDATE playsets SET isRemoved=1, isActive=0, updatedOn=? WHERE id=?", (now, pid))

        for name in target["lists"]:
            old = rename if rename and name == active else name
            pid = self.playset_ids.get(old)
            items = entries(target, name)
            changed = items != entries(self.state, old)
            if pid is None:
                pid = str(uuid4())
                db.execute("""INSERT INTO playsets (id,name,isActive,loadOrder,createdOn,updatedOn)
                              VALUES (?,?,0,'custom',?,?)""", (pid, name, now, now))
                if owner:
                    db.execute("UPDATE playsets SET pdxUserId=? WHERE id=?", (owner, pid))
            elif changed or old != name:
                db.execute("UPDATE playsets SET name=?,updatedOn=? WHERE id=?", (name, now, pid))
            if name == active and self.state["current"] != active:
                db.execute("UPDATE playsets SET isActive=1 WHERE id=?", (pid,))
            if not changed:
                continue
            db.execute("UPDATE playsets SET loadOrder='custom' WHERE id=?", (pid,))
            db.execute("DELETE FROM playsets_mods WHERE playsetId=?", (pid,))
            rows = []
            for pos, (key, enabled) in enumerate(items):
                mid = self.members.get(old, {}).get(key) or self.mod_ids.get(key)
                rows.append((pid, mid or self.register(db, key, mods), enabled, pos))
            db.executemany("""INSERT INTO playsets_mods (playsetId,modId,enabled,position)
                              VALUES (?,?,?,?)""", rows)


def connect(path, mode):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=1)


def read(path):
    if not path.is_file():
        return None
    try:
        with closing(connect(path, "ro")) as db:
            db.execute("BEGIN")
            return Launcher(db)
    except sqlite3.Error as exc:
        raise ValueError(f"Cannot read launcher playlists. Close the launcher and retry.\n{exc}") from exc


def backup(path, file):
    folder = file.parent / "backups"
    folder.mkdir(exist_ok=True)
    pair = Path(tempfile.mkdtemp(dir=folder, prefix=time.strftime("playlists-%Y%m%d-%H%M%S-")))
    (pair / file.name).write_bytes(file.read_bytes())
    # Use a separate reader while the writer holds BEGIN IMMEDIATE, including WAL pages.
    with closing(connect(path, "ro")) as source, closing(sqlite3.connect(pair / path.name)) as dest:
        source.backup(dest)


@contextmanager
def transaction(path, expected, target, mods, rename, backup_file):
    """Keep the database transaction open until the JSON replacement succeeds."""
    try:
        with closing(connect(path, "rw")) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            live = Launcher(db)
            if not matches(live.state, expected):
                raise Diverged("Launcher playlists changed. Review the differences before editing again.")
            if backup_file:
                backup(path, backup_file)
            if not matches(live.state, target):
                live.apply(db, target, mods, rename)
                live = Launcher(db)
                if not matches(live.state, target):
                    raise ValueError("Could not verify the saved launcher playlists.")
            yield live
    except sqlite3.Error as exc:
        raise ValueError(f"Could not sync launcher playlists. Close the Paradox launcher and retry.\n{exc}") from exc

