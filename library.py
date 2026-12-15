"""Read AoW4 package metadata, override records and Paradox playsets."""
from collections import defaultdict
from contextlib import closing
from pathlib import Path
import os
import shutil
import tempfile
import json
import re
import sqlite3
import struct


def u32(data, pos):
    return struct.unpack_from("<I", data, pos)[0]


def fields(data, pos):
    """Triumph object directory. Small offsets precede 32-bit entries."""
    n = data[pos]
    pos += 1
    large = 0
    if n & 128:
        large = u32(data, pos)
        pos += 4
        n &= 127
    mid = pos + 2 * n
    end = mid + 8 * large
    if end > len(data) or large > 100_000:
        raise ValueError("Invalid object directory")
    offsets = dict(struct.iter_unpack("<BB", data[pos:mid]))
    offsets.update(struct.iter_unpack("<II", data[mid:end]))
    return {k: end + delta for k, delta in offsets.items()}


def string(data, pos):
    length = u32(data, pos)
    if length > 65536 or pos + 4 + length > len(data):
        raise ValueError("Invalid string")
    raw = data[pos + 4:pos + 4 + length]
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace").strip()


def objects(data, pos, code):
    for _, start in sorted(fields(data, pos + 3).items()):
        if data[start:start+4] != code:
            raise ValueError("Unrecognized ACP record")
        yield fields(data, start + 17)


def package_names(data, root):
    """Field 33 is a counted array of length-prefixed internal package names."""
    if 33 not in root:
        return []
    pos = root[33]
    end = min((p for p in root.values() if p > pos), default=len(data))
    count = u32(data, pos)
    pos += 4
    if count > 4096 or pos + count * 4 > end:
        raise ValueError("Invalid requirement count")
    result = []
    for _ in range(count):
        name = string(data, pos)
        pos += 4 + u32(data, pos)
        if not name or pos > end:
            raise ValueError("Invalid package requirement")
        result.append(name)
    return result


def package(data):
    """Only field 38 describes hooked packs. Field 26 also lists new packs.
    Entry field 3 identifies the target. Embedded references in field 1 can
    point into unrelated packs, so never treat them as additional edits.
    """
    info = {}
    hooks = {}
    try:
        if data[:4] != b"CPR\0":
            raise ValueError("Unknown header")
        root = fields(data, 36)
        for k, key in [(20, "package"), (21, "title"), (23, "author")]:
            if k in root:
                info[key] = string(data, root[k])
        try:
            info["requires"] = package_names(data, root)
        except (ValueError, struct.error):
            info["partial"] = True
        if 38 in root:
            for pack in objects(data, root[38], b"\x04\x12@\0"):
                name = string(data, pack[1]).upper()
                if not name.endswith(".RPK"):
                    raise ValueError("Invalid RPK name")
                entries = hooks.setdefault(name, set())
                if 2 in pack:
                    for item in objects(data, pack[2], b"\x06\x12@\0"):
                        target = string(data, item[3])
                        m = re.match(r"\[#([0-9A-Fa-f]{16})\]", target)
                        if m:
                            entries.add(m[1].upper())
                        else:
                            info["partial"] = True
        elif b"\x04\x12@\0\x80" in data:
            raise ValueError("Unexpected pack location")
    except (IndexError, KeyError, ValueError, struct.error):
        info["partial"] = True
        # Conservatively fall back to filenames only for unfamiliar formats.
        for m in re.finditer(rb"[\w &+'.()-]{1,180}\.rpk\b", data, re.I):
            hooks.setdefault(m[0].decode().strip().upper(), set())
    return info, hooks


def base_entries(data, wanted):
    """Match text IDs and their little-endian binary copy in the RPK."""
    found = {}
    for m in re.finditer(rb"\[#([A-Fa-f0-9]{16})\]", data):
        key = m[1].decode().upper()
        if key not in wanted or m.start() < 4:
            continue
        size = u32(data, m.start() - 4)
        if not 19 <= size <= 256:
            continue
        i = m.start() + size
        marker = int(key, 16).to_bytes(8, "little")
        try:
            if data[i:i+8] == marker:
                name = string(data, i+8)
            else:
                name = string(data, i)
                j = i + 4 + u32(data, i)
                if data[j:j+8] != marker:
                    continue
            if name and name.isprintable():
                found[key] = name
        except (ValueError, struct.error):
            continue
    return found


def manifest(path):
    """Read only item timestamps and subscription flags from Steam's ACF."""
    try:
        data = path.read_text("utf-8-sig", errors="replace")
    except OSError:
        return {}, None
    installed, sep, details = data.partition('"WorkshopItemDetails"')
    stamps, subs = {}, set()
    for section, subscribed in ((installed, False), (details, True)):
        for sid, body in re.findall(r'"(\d+)"\s*\{([^{}]*)\}', section):
            values = dict(re.findall(r'"(\w+)"\s*"(\d+)"', body))
            if "timeupdated" in values:
                stamps[sid] = int(values["timeupdated"])
            if subscribed and int(values.get("subscribedby", 0)):
                subs.add(sid)
    return stamps, subs if sep and subs else None


def launcher(doc):
    rows, lists, active, labels, disabled = {}, {}, None, {}, {}
    path = doc / "launcher-v2.sqlite"
    if not path.is_file():
        return rows, lists, active, labels, disabled
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        ids = {}
        for mid, sid, folder, title, status, stamp in db.execute(
            "SELECT id,steamId,dirPath,displayName,status,timeUpdated FROM mods"
        ):
            if not sid and not folder:
                continue
            key = str(sid) if sid else "local:" + Path(folder).name.casefold()
            ids[mid] = key
            if title:
                labels[key] = title
            if status != "unsubscribed":
                rows[key] = (title, stamp)
        for pid, name, current in db.execute("SELECT id,name,isActive FROM playsets WHERE NOT isRemoved"):
            if current:
                active = name
            flags = {ids[mid]: enabled for mid, enabled in db.execute(
                "SELECT modId,enabled FROM playsets_mods WHERE playsetId=? ORDER BY position",
                (pid,)) if mid in ids}
            lists[name] = list(flags)
            disabled[name] = [key for key, enabled in flags.items() if not enabled]
    return rows, lists, active, labels, disabled


def clone_local(source, mods, acp_name=None):
    """Copy a complete Workshop directory. Publish only after a successful copy."""
    def guard(path):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError(f"Cannot clone a linked file or directory: {path.name}")

    def check_entries(directory, entries):
        for name in entries:
            guard(Path(directory) / name)
        return ()

    guard(source)
    acps = [p for p in source.glob("*.acp") if p.is_file()]
    if acp_name is not None:
        acps = [p for p in acps if p.name == acp_name]
    if len(acps) != 1:
        raise ValueError("Choose exactly one root ACP file for the local folder name.")
    stem = acps[0].stem
    if (not stem or stem in (".", "..") or stem.endswith((" ", ".")) or
            (hasattr(os.path, "isreserved") and os.path.isreserved(stem))):
        raise ValueError("The ACP name cannot be used as a Windows folder name.")
    if mods.resolve().is_relative_to(source.resolve()):
        raise ValueError("Local mods cannot be stored inside the Workshop mod.")
    target = mods / stem
    if os.path.lexists(target):
        raise FileExistsError(f"Local folder already exists. No files were changed.\n{target}")
    mods.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".aow4mm-copy-", dir=mods) as temp:
        staged = Path(temp) / "files"
        shutil.copytree(source, staged, ignore=check_entries, copy_function=shutil.copy2)
        if not (staged / acps[0].name).is_file():
            raise ValueError("Workshop files changed during the copy. Rescan and try again.")
        if os.path.lexists(target):
            raise FileExistsError(f"Local folder already exists: {target}")
        staged.rename(target)
    return target


def resolve_packages(mods, enabled=()):
    """Resolve field 33 against field 20, independent of Workshop display titles."""
    enabled = set(enabled)
    providers = defaultdict(set)
    for key, mod in mods.items():
        for name in mod.get("packages", []):
            providers[name.casefold()].add(key)
    for key, mod in mods.items():
        deps, issues = [], []
        for name in mod.get("requires", []):
            matches = providers[name.casefold()]
            if key in matches:
                continue
            # A Workshop package and its tracked local copy share an internal
            # identifier. Use the enabled copy, otherwise keep the original.
            if len(matches) > 1:
                originals = {mods[k].get("clone_of", k) for k in matches}
                if len(originals) == 1 and originals <= matches:
                    matches = (matches & enabled) or originals
            if len(matches) == 1:
                dep = next(iter(matches))
                if dep not in deps:
                    deps.append(dep)
            else:
                issues.append(f"{name} ({'multiple installed copies' if matches else 'missing'})")
        mod["deps"], mod["issues"] = deps, issues


class Library:
    def __init__(self, doc, game, workshop):
        self.doc, self.game, self.workshop = doc, game, workshop
        self.mods, self.thumbs, self.names, self.warnings = {}, {}, {}, []
        self.rpk_times = {}
        try:
            rows, self.lists, self.active, self.labels, self.disabled = launcher(doc)
        except sqlite3.Error as error:
            self.warnings.append(f"Launcher import unavailable: {error}")
            rows, self.lists, self.active, self.labels, self.disabled = {}, {}, None, {}, {}
        stamps, subscriptions = manifest(workshop.parent.parent / "appworkshop_1669000.acf")
        if subscriptions is None:
            self.warnings.append("Steam subscription flags unavailable. Using launcher or disk records.")
        for base, local in [(workshop, False), (doc / "mods", True)]:
            if not base.is_dir():
                self.warnings.append(f"Missing directory: {base}")
                continue
            for folder in base.iterdir():
                if not folder.is_dir() or (not local and not folder.name.isdecimal()):
                    continue
                key = "local:" + folder.name.casefold() if local else folder.name
                try:
                    self.read(folder, key, local, rows.get(key, ("", 0)), stamps.get(key, 0),
                              not local and (key in subscriptions if subscriptions is not None
                                             else key in rows or not rows))
                except OSError as error:
                    self.warnings.append(f"{folder.name}: {error}")
        missing = subscriptions if subscriptions is not None else {k for k in rows if k.isdecimal()}
        for key in missing - self.mods.keys():
            self.mods[key] = dict(name=rows.get(key, (key,))[0] or key, sub=True, missing=True,
                                  hooks={}, updated=stamps.get(key, 0))
        resolve_packages(self.mods)
        wanted = defaultdict(set)
        for mod in self.mods.values():
            for pack, ids in mod["hooks"].items():
                wanted[pack].update(ids)
        for path in (game / "Content").rglob("*.rpk"):
            name = path.name.upper()
            if name in wanted:
                self.names.setdefault(name, {})
                try:
                    # One hook per pack, even if several resources are overridden.
                    modified = int(path.stat().st_mtime)
                    self.rpk_times[name] = max(modified, self.rpk_times.get(name, 0))
                    if wanted[name]:
                        self.names[name].update(base_entries(path.read_bytes(), wanted[name]))
                except OSError as error:
                    self.warnings.append(str(error))
        if not self.names and wanted:
            self.warnings.append("Could not verify RPKs against the game Content folder.")

    def read(self, folder, key, local, record, stamp, sub):
        acps = list(folder.glob("*.acp"))
        if not acps and local:
            return
        try:
            meta = json.loads((folder / ".metadata/metadata.json").read_text("utf-8-sig"))
            if not isinstance(meta, dict):
                meta = {}
        except (OSError, ValueError):
            meta = {}
        info, hooks = {}, defaultdict(set)
        packages, requires = [], []
        for acp in acps:
            details, overrides = package(acp.read_bytes())
            if details.get("package"):
                packages.append(details["package"])
            requires.extend(details.get("requires", []))
            if info.get("partial"):
                details["partial"] = True
            info.update(details)
            for file, ids in overrides.items():
                hooks[file].update(ids)
        name = record[0] or meta.get("name") or info.get("title") or folder.name
        updated = stamp or record[1] or 0
        if local:
            updated = int(max((p.stat().st_mtime for p in folder.rglob("*") if p.is_file()
                               and not p.suffix.startswith(".~")), default=0))
        for root in [folder / ".metadata", folder]:
            for thumb in root.glob("thumbnail.*"):
                if (thumb.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") and
                        thumb.resolve().is_relative_to(folder.resolve()) and thumb.is_file()):
                    self.thumbs[key] = thumb
                    break
            if key in self.thumbs:
                break
        self.mods[key] = dict(name=str(name), author=info.get("author", ""), sub=sub, local=local,
                              packages=packages, requires=list(dict.fromkeys(requires)),
                              path=str(folder), missing=not acps, updated=updated, thumb=key in self.thumbs,
                              partial=info.get("partial", False), description=str(meta.get("short_description") or ""),
                              hooks={k: sorted(v) for k, v in sorted(hooks.items())})

