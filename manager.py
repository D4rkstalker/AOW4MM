"""Playlist state and reversible direct game launches."""
from pathlib import Path
from base64 import b64encode, b64decode
from hashlib import sha256
from datetime import date
from collections import defaultdict
from copy import deepcopy
import json
import os
import subprocess
import sys
import tempfile
import time

from library import Library, clone_local, resolve_packages
import steam
import locations
import playsets

ROOT = Path(__file__).resolve().parent  # bundled read-only application resources
HOME = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT
DEFAULTS = dict(dark=False, hide=False, threshold=1, cutoff=None, version="latest")


def preferences(saved):
    # Older settings stored 1 + no date even when only theme or visibility was changed.
    if "version" not in saved and (saved.get("cutoff") or saved.get("threshold", 1) != 1):
        saved = dict(saved, version=None)
    return DEFAULTS | saved


def matches_update_filter(mod, prefs, latest=None):
    """Return None when the date or release count is unknown so it stays uncolored."""
    stamp = mod.get("updated")
    version = prefs.get("version")
    if version:
        release = latest if version == "latest" else version
        return stamp > release["date"] if stamp and release else None
    if prefs["cutoff"]:
        return date.fromtimestamp(stamp) > date.fromisoformat(prefs["cutoff"]) if stamp else None
    behind = mod.get("behind")
    return behind <= prefs["threshold"] if behind is not None else None


def conflicts(mods, enabled):
    files = defaultdict(list)
    resources = defaultdict(lambda: defaultdict(list))
    for key in enabled:
        for pack, ids in mods.get(key, {}).get("hooks", {}).items():
            files[pack].append(key)
            for uid in ids:
                resources[pack][uid].append(key)
    groups = [(pack, keys, {uid: owners for uid, owners in resources[pack].items() if len(owners) > 1})
              for pack, keys in files.items() if len(keys) > 1]
    return sorted(groups, key=lambda group: (-len(group[2]), -len(group[1]), group[0]))


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(f.name, path)
        finally:
            f.close()
            Path(f.name).unlink(missing_ok=True)


def save(path, obj):
    atomic(path, json.dumps(obj, indent=2).encode())


def load(path, default):
    return json.loads(path.read_text("utf-8-sig")) if path.exists() else default


class EnableRequired(Exception):
    """An edit needs consent. No playlist changes have been applied yet."""
    def __init__(self, keys):
        self.keys = tuple(keys)
        super().__init__("Required mods need to be enabled.")


def dependencies(mods, roots):
    """Include nested requirements once, even when packages form a cycle."""
    seen, ordered, problems = set(), [], []

    def visit(key):
        if key in seen:
            return
        seen.add(key)
        mod = mods.get(key, {})
        for issue in mod.get("issues", []):
            problems.append(f"{mod['name']} requires {issue}")
        for base in mod.get("deps", []):
            visit(base)
        ordered.append(key)

    for key in roots:
        visit(key)
    if problems:
        raise ValueError("Unresolved ACP dependencies. Install the required packages or resolve "
                         "duplicate copies, then rescan.\n\n" + "\n".join(problems))
    return ordered


def dependents(mods, removed, active):
    blocked = set(removed)
    remaining = set(active) - blocked
    while True:
        affected = {key for key in remaining if blocked.intersection(mods.get(key, {}).get("deps", []))}
        if not affected:
            return blocked - set(removed)
        blocked.update(affected)
        remaining.difference_update(affected)


def include_required(mods, order, roots):
    """Preserve existing positions. Insert absent packages before their consumers."""
    needed = set(dependencies(mods, roots))
    absent = needed.difference(order)
    plan = []

    def insert_before(key):
        for dep in mods.get(key, {}).get("deps", []):
            if dep in absent:
                absent.remove(dep)
                insert_before(dep)
                plan.append(dep)

    for key in order:
        if key in needed:
            insert_before(key)
        plan.append(key)
    return plan, needed


def trial_order(mods, order, candidates):
    plan, needed = include_required(mods, order, candidates)
    return [key for key in plan if key in needed]


def subset(test):
    """Candidates under test, excluding mods kept from earlier trials."""
    pool = test["pool"]
    split = (len(pool) + 1) // 2
    return pool[split:] if test["second"] else pool[:split]


def trial_parts(test):
    """Return the working group and candidates for the current launch."""
    if not test:
        return [], []
    if test.get("manual"):
        return [], test["manual"]
    if test.get("result"):
        return [], []
    return test.get("kept", []), subset(test)


def test_statuses(test):
    """A failed group implicates its additions, not the working group."""
    statuses = {}
    if test:
        for record in test["history"]:
            if record["passed"]:
                statuses.update(dict.fromkeys(record["ids"], "Worked"))
            else:
                for key in record["ids"]:
                    # Also flag previously untested requirements in the failed run.
                    statuses.setdefault(key, "Failed")
                statuses.update(dict.fromkeys(record.get("candidates", record["ids"]), "Failed"))
    return statuses


def answer(test, passed):
    if not test["launched"] or test.get("paused"):
        raise ValueError("Launch this trial before recording its result.")
    kept, trial = trial_parts(test)
    if not trial:
        raise ValueError("No active trial.")
    # Restored prerequisites are part of the run, not the next split.
    actual = test.pop("actual", kept + trial)
    record = dict(ids=actual, candidates=trial, kept=kept, passed=passed)
    test["history"].append(record)
    test["launched"] = False
    if test.pop("manual", None):
        record["manual"] = True
        return
    if not passed:
        test.update(pool=trial, second=False)
        if len(trial) == 1:
            test["result"] = "suspect"
    elif test.get("cumulative"):
        # A later candidate loaded as a requirement is already in the working set.
        loaded = set(actual)
        test["kept"] = kept + trial
        test["pool"] = [key for key in test["pool"] if key not in loaded]
        if not test["pool"]:
            had_failure = any(not h["passed"] and not h.get("manual") for h in test["history"])
            test["result"] = "inconclusive" if had_failure else "passed"
    elif test["second"] or len(test["pool"]) == 1:
        test["result"] = "inconclusive"
    else:
        test["second"] = True


def game_running():
    result = subprocess.run(["tasklist.exe", "/FI", "IMAGENAME eq AOW4.exe", "/FO", "CSV", "/NH"],
                            capture_output=True, check=True, timeout=10,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    return b'"aow4.exe"' in result.stdout.lower()


class GameSession:
    def __init__(self, doc, game, data):
        self.target = doc / "content_load.json"
        self.exe = game / "AOW4.exe"
        self.journal = data / "session.json"
        self.proc = None
        self.message = ""

    def check_target(self):
        record = load(self.journal, None)
        if record and record.get("target") and Path(record["target"]) != self.target:
            previous = Path(record["target"]).parent
            raise locations.FolderError(f"A previous game session needs recovery. Select its Game Documents folder first.\n{previous}")
        return record

    def restore(self):
        record = self.check_target()
        if record is None:
            return
        current = self.target.read_bytes() if self.target.exists() else None
        original = b64decode(record["original"]) if record["original"] is not None else None
        if current != original:
            if current is not None and sha256(current).hexdigest() == record["hash"]:
                if original is None:
                    self.target.unlink()
                else:
                    atomic(self.target, original)
                self.message = "Restored the original game load order."
            else:
                self.message = "Another program changed content_load.json. Kept its changes. Original backup in data/backups."
        self.journal.unlink()
        self.proc = None

    def busy(self):
        if self.proc and self.proc.poll() is None:
            return True
        if self.journal.exists():
            if game_running():
                return True
            self.restore()
        return False

    def launch(self, paths, continue_game=False):
        if self.busy() or game_running():
            raise ValueError("Close Age of Wonders 4 before launching again.")
        if not self.exe.is_file():
            raise ValueError(f"Game not found at {self.exe}")
        if not locations.valid_documents(self.target.parent):
            raise ValueError("Game Documents is no longer valid. Check the path in Folders before launching.")
        original = self.target.read_bytes() if self.target.exists() else None
        config = json.loads(original) if original is not None else {}
        if not isinstance(config, dict):
            raise ValueError("Unexpected content_load.json format")
        config.setdefault("disabledDLC", [])
        config.setdefault("enabledUGC", [])
        config["enabledMods"] = [{"path": path} for path in paths]
        payload = json.dumps(config, ensure_ascii=False, separators=(",", ":")).encode()
        if original is not None:
            backups = self.journal.parent / "backups"
            backups.mkdir(exist_ok=True)
            backup = backups / f"content_load-{sha256(original).hexdigest()[:16]}.json"
            if not backup.exists():
                atomic(backup, original)
        save(self.journal, dict(original=b64encode(original).decode() if original is not None else None,
                                target=str(self.target), hash=sha256(payload).hexdigest()))
        self.message = ""
        try:
            atomic(self.target, payload)
            args = [str(self.exe)]
            if continue_game:
                args.append("--continuelastsave")
            self.proc = subprocess.Popen(args, cwd=self.exe.parent)
        except Exception:
            self.restore()
            raise


class Manager:
    def __init__(self, data=HOME / "data", doc=None, game=None, workshop=None):
        data.mkdir(exist_ok=True)
        self.file = data / "playlists.json"
        self.settings_file = data / "settings.json"
        self.clone_file = data / "clones.json"
        self.prefs = preferences(load(self.settings_file, {}))
        self.cachefile = data / "steam.json"
        self.cache = load(self.cachefile, {})
        if doc is None and game is None and workshop is None:
            doc, game, workshop = locations.configured(data)
        elif None in (doc, game, workshop):
            raise ValueError("Specify all three directories together.")
        self.paths = doc, game, workshop
        self.session = GameSession(doc, game, data)
        self.session.check_target()
        try:
            self.lib = Library(*self.paths)
        except OSError as exc:
            raise locations.FolderError(f"Cannot scan game folders. {exc}") from exc
        self.rev = time.time_ns() // 1000000
        self.state = load(self.file, None)
        self.linked = self.lib.launcher_path.is_file()
        self.backed_up = False
        if self.state is None:
            if self.lib.launcher and self.lib.launcher.state["lists"]:
                self.state = deepcopy(self.lib.launcher.state)
                self.state["current"] = self.state["current"] or next(iter(self.state["lists"]))
                self.state["test"] = None
            else:
                self.state = dict(lists={"My playlist": []}, current="My playlist", test=None, disabled={})
            save(self.file, self.state)
        self.state.setdefault("disabled", {})
        self.saved = deepcopy(self.state)
        self.digest = sha256(self.file.read_bytes()).digest()

    def change_folders(self, manual):
        if self.session.busy() or self.state["test"]:
            raise ValueError("Finish the game or binary test before changing folders.")
        paths = locations.resolve(locations.discover(), manual)
        errors = locations.problems(paths, manual)
        if errors:
            raise ValueError("\n".join(errors))
        # Finish scanning before changing either the live session or saved preferences.
        library = Library(*paths)
        session = GameSession(paths[0], paths[1], self.file.parent)
        save(self.file.parent / "folders.json", manual)
        self.paths, self.lib, self.session = paths, library, session
        self.linked = library.launcher_path.is_file()
        self.backed_up = False

    def check_playlists(self):
        launcher = playsets.read(self.lib.launcher_path)
        if launcher is None:
            if self.linked:
                raise ValueError("The launcher database disappeared. Check Game Documents in Folders.")
            return None
        self.linked = True
        self.lib.launcher = launcher
        self.lib.labels = launcher.labels
        if not playsets.matches(self.state, launcher.state):
            return launcher.state
        return None

    def reconcile(self, remote, choices, active):
        """Each differing name takes its entire ordered list from the chosen side."""
        merged = deepcopy(self.saved)
        for name in playsets.differences(self.saved, remote):
            if choices.get(name) not in ("manager", "launcher"):
                raise ValueError("Choose a source for each playlist.")
            if choices[name] == "launcher":
                if name in remote["lists"]:
                    for field in ("lists", "disabled"):
                        merged[field][name] = remote[field][name].copy()
                else:
                    merged["lists"].pop(name)
                    merged["disabled"].pop(name, None)
        if active not in merged["lists"]:
            raise ValueError("Keep at least one playlist and choose an active playlist.")
        merged["current"] = active
        if active != self.saved["current"] or playsets.entries(merged, active) != playsets.entries(self.saved, active):
            merged["test"] = None
        self.state = merged
        self.commit(expected=remote)

    def settings(self, **changes):
        if "cutoff" in changes or "threshold" in changes:
            changes.setdefault("version", None)
        prefs = self.prefs | changes
        if prefs["version"]:
            prefs["cutoff"] = None
        if not 0 <= prefs["threshold"] <= 999:
            raise ValueError("Choose between 0 and 999 updates.")
        if prefs["cutoff"]:
            date.fromisoformat(prefs["cutoff"])
        save(self.settings_file, prefs)
        self.prefs = prefs

    def enabled(self):
        name = self.state["current"]
        off = set(self.state["disabled"].get(name, []))
        return [key for key in self.state["lists"][name] if key not in off]

    def clone_workshop(self, key, acp_name=None):
        """Run on the refresh worker. The caller installs the rescanned library."""
        mod = self.lib.mods.get(key)
        if not key.isdecimal() or not mod or mod.get("local") or mod.get("missing"):
            raise ValueError("Only downloaded Workshop mods can be cloned.")
        doc, game, workshop = self.paths
        source = Path(mod["path"])
        if source != workshop / key or not locations.valid_documents(doc):
            raise ValueError("Check the game and Workshop folders before cloning.")
        records = load(self.clone_file, {})
        target = clone_local(source, doc / "mods", acp_name)
        library = Library(doc, game, workshop)
        local_key = "local:" + target.name.casefold()
        if local_key not in library.mods:
            raise ValueError(f"Copied to {target}, but the rescan failed. Check Sources.")
        # Preserve the source release date rather than Steam's download time.
        # Local edits subsequently use the most recent file modification.
        records[local_key] = dict(source=key, path=str(target), modified=library.mods[local_key]["updated"],
                                  updated=mod["updated"] or self.cache.get("items", {}).get(key, {}).get("updated", 0))
        save(self.clone_file, records)
        return library, target

    def resolve_clones(self):
        records = load(self.clone_file, {})
        for key, info in records.items():
            local = self.lib.mods.get(key)
            if local and local.get("local") and Path(local["path"]) == Path(info["path"]):
                local["clone_of"] = info["source"]
                if "file_date" not in local:
                    local["file_date"] = local["updated"]
                if local["file_date"] == info["modified"] and info["updated"]:
                    local["updated"] = info["updated"]
                    local["clone_date"] = True
        if records:
            resolve_packages(self.lib.mods, self.enabled())

    def open_folder(self, key):
        folder = self.lib.mods.get(key, {}).get("path")
        if not folder or not Path(folder).is_dir():
            raise ValueError("This mod folder is missing. Rescan your library.")
        os.startfile(str(Path(folder).resolve()), "open")

    def status(self):
        return dict(busy=self.session.busy(), message=self.session.message, rev=self.rev)

    def view(self):
        self.resolve_clones()
        missing = {key: self.lib.labels.get(key, key) for ids in self.state["lists"].values()
                   for key in ids if key not in self.lib.mods}
        return dict(**self.state, **self.status(), mods=steam.enrich(self.lib.mods, self.cache, self.lib.rpk_times),
                    enabled=self.enabled(),
                    missing=missing,
                    names=self.lib.names, imports=list(self.lib.launcher.state["lists"]) if self.lib.launcher else [],
                    linked=self.linked, paths=list(map(str, self.paths)),
                    warnings=self.lib.warnings + self.cache.get("warnings", []),
                    patches=self.cache.get("patches", []), checked=self.cache.get("checked"),
                    count=self.cache.get("count", 0), newsTime=self.cache.get("newsTime"))

    def launch(self, ids, continue_game=False):
        paths = []
        for key in ids:
            mod = self.lib.mods.get(key)
            if not mod or mod.get("missing") or not any(Path(mod["path"]).glob("*.acp")):
                raise ValueError(f"Missing mod {key}. Rescan, disable or remove it first.")
            paths.append(mod["path"])
        self.session.launch(paths, continue_game)

    def edit(self, ids, off, approved):
        """Plan a complete change before persisting any part of it."""
        current = self.state["current"]
        previous = self.state["lists"][current]
        old_active = set(self.enabled())
        active = [key for key in ids if key not in off]
        adding = [key for key in active if key not in old_active]
        removing = (old_active - set(active)) | (set(previous) - set(ids))
        cascade = dependents(self.lib.mods, removing, active)
        off = off | cascade
        if adding:
            ids, off = self.enable_required(ids, off, adding, approved)
        for key in ids:
            original = self.lib.mods.get(key, {}).get("clone_of")
            if original in ids and original not in off and key not in off and (key in adding or original in adding):
                raise ValueError("Disable the other copy first. The clone and its Workshop original share a package ID.")
        self.state["lists"][current] = ids
        self.state["disabled"][current] = [key for key in ids if key in off]
        return [key for key in ids if key in cascade]

    def enable_required(self, ids, off, roots, approved):
        plan, needed = include_required(self.lib.mods, ids, roots)
        extra = tuple(key for key in plan if key in needed and (key not in ids or key in off))
        if extra and approved != extra:
            raise EnableRequired(extra)
        return plan, off - needed

    def act(self, req):
        if req.get("rev") != self.rev or sha256(self.file.read_bytes()).digest() != self.digest:
            raise ValueError("Playlists changed outside this window. Restart the manager to reload them.")
        self.resolve_clones()
        op = req["op"]
        state = self.state
        lists, current, test = state["lists"], state["current"], state["test"]
        selected = lists[current]
        disabled = state["disabled"]
        off = set(disabled.get(current, []))
        approved = req.get("approved")
        cascade = []
        name = str(req.get("name", "")).strip()
        launch_options = {"continue_game": True} if req.get("continue_game") else {}
        if test and op not in ("stop", "scan", "sync"):
            allowed = ("resume", "launch") if test.get("paused") else ("pause", "trial", "pass", "fail", "manual")
            if op not in allowed:
                raise ValueError("Resume or end the paused test first." if test.get("paused") else
                                 "Pause the test to launch normally, or end it to edit the playlist.")
        if op in ("new", "copy", "rename", "import"):
            if not name or len(name) > 100 or name in lists or name in ("__proto__", "constructor"):
                raise ValueError("Enter a unique playlist name of up to 100 characters.")
            if op == "import":
                source = self.lib.launcher.state
                lists[name] = source["lists"][req["source"]].copy()
                disabled[name] = source["disabled"][req["source"]].copy()
            else:
                lists[name] = [] if op == "new" else selected.copy()
                disabled[name] = [] if op == "new" else disabled.get(current, []).copy()
            if op == "rename":
                del lists[current]
                disabled.pop(current, None)
            state["current"] = name
        elif op == "delete" and len(lists) > 1:
            del lists[current]
            disabled.pop(current, None)
            state["current"] = next(iter(lists))
        elif op == "select" and name in lists:
            state["current"] = name
        elif op == "order":
            ids = req["ids"]
            if (not isinstance(ids, list) or len(set(ids)) != len(ids)
                    or set(ids) - self.lib.mods.keys() - set(selected)):
                raise ValueError("Invalid mod list")
            cascade = self.edit(ids,off,approved)
        elif op == "toggle" and req["key"] in selected:
            off.symmetric_difference_update([req["key"]])
            cascade = self.edit(selected,off,approved)
        elif op == "sync":
            self.cache = steam.refresh(self.lib.mods, self.cache)
            save(self.cachefile, self.cache)
        elif op == "scan":
            self.lib = Library(*self.paths)
        elif op == "launch" and test:
            # A paused test owns the playlist. Restore dependencies only for this run.
            self.launch(trial_order(self.lib.mods, selected, self.enabled()), **launch_options)
        elif op == "launch":
            plan, enabled_off = self.enable_required(selected, off, self.enabled(), approved)
            if plan != selected or enabled_off != off:
                lists[current] = plan
                disabled[current] = [key for key in plan if key in enabled_off]
                self.commit()
            self.launch(self.enabled(), **launch_options)
        elif op in ("pause", "resume", "stop") and test:
            if self.session.busy():
                raise ValueError("Exit the game first.")
            if op == "stop":
                state["test"] = None
            else:
                test["paused"] = op == "pause"
        elif op in ("start", "trial", "pass", "fail", "manual"):
            if self.session.busy():
                raise ValueError("Exit the game before continuing the test.")
            review = False
            if op == "start":
                enabled = self.enabled()
                if not enabled:
                    raise ValueError("Enable at least one mod before testing.")
                dependencies(self.lib.mods, enabled)
                test = dict(pool=enabled, second=False, launched=False, history=[],
                            cumulative=req.get("cumulative", False), kept=[])
                state["test"] = test
            elif op == "manual":
                if test and test["launched"]:
                    raise ValueError("Report the previous trial first.")
                chosen = set(req["ids"])
                if not chosen or not chosen.issubset(selected):
                    raise ValueError("Select mods from this playlist first.")
                ids = [key for key in selected if key in chosen]
                dependencies(self.lib.mods, ids)
                if not test:
                    test = dict(pool=[], second=False, launched=False, history=[])
                    state["test"] = test
                test["manual"] = ids
            elif not trial_parts(test)[1]:
                raise ValueError("No active trial.")
            if op in ("pass", "fail"):
                review = req.get("review", False) or "manual" in test
                answer(test, op == "pass")
            # Persist the next subset first, so a failed launch can be retried.
            self.commit()
            kept, candidates = trial_parts(test)
            if candidates and not review:
                actual = trial_order(self.lib.mods, selected, kept + candidates)
                self.launch(actual, **launch_options)
                test["actual"] = actual
                test["launched"] = True
        else:
            raise ValueError("Action unavailable")
        self.commit(rename=current if op == "rename" else None)
        return cascade

    def commit(self, *, expected=None, rename=None):
        replaced = False
        try:
            original = self.file.read_bytes()
            if sha256(original).digest() != self.digest:
                raise ValueError("Playlists changed on disk. Restart the manager to reload them.")
            changed = not playsets.matches(self.saved, self.state)
            path = self.lib.launcher_path
            if (changed or expected is not None) and (self.linked or path.is_file()):
                with playsets.transaction(path, expected if expected is not None else self.saved,
                                          self.state, self.lib.mods, rename,
                                          self.file if expected is not None or not self.backed_up else None) as live:
                    if self.state != self.saved:
                        save(self.file, self.state)
                        replaced = True
                self.linked = self.backed_up = True
                self.lib.launcher = live
                self.lib.labels = live.labels
            elif self.state != self.saved:
                save(self.file, self.state)
        except Exception:
            self.state = deepcopy(self.saved)
            if replaced:  # SQLite commit failed after the JSON was replaced.
                atomic(self.file, original)
            raise
        self.digest = sha256(self.file.read_bytes()).digest()
        self.saved = deepcopy(self.state)
        self.rev += 1

