"""Offline checks. Every launch uses a mock process and a temporary Documents directory."""
from pathlib import Path
from datetime import datetime
import json
import struct
import tempfile
import unittest
from unittest.mock import patch

import library
import manager
import steam


def string(value):
    return struct.pack("<I", len(value)) + value


def table(**items):
    directory = b""
    payload = b""
    for key, value in items.items():
        directory += struct.pack("<II", int(key[1:]), len(payload))
        payload += value
    return b"\x80" + struct.pack("<I", len(items)) + directory + payload


def array(code, item):
    return bytes(3) + table(f0=code + bytes(13) + item)


class Formats(unittest.TestCase):
    def test_package_names_and_requirements(self):
        names = [b"ANIMAL CULTS - SOCIETY TRAITS", b"EXPANDED WILDLIFE PACK"]
        raw = struct.pack("<I",2) + b"".join(string(name) for name in names)
        acp = b"CPR\0" + bytes(32) + table(f20=string(b"COMPAT"), f21=string(b"Animal Cults Patch"),
                                         f33=raw, f39=struct.pack("<I",2))
        info, _ = library.package(acp)
        self.assertEqual(info["package"], "COMPAT")
        self.assertEqual(info["requires"],[n.decode() for n in names])
        mods = {"patch":info, "a":dict(packages=[names[0].decode().lower()]),
                "b":dict(packages=[names[1].decode()])}
        library.resolve_packages(mods)
        self.assertEqual(mods["patch"]["deps"],["a","b"])
        mods["duplicate"] = dict(packages=mods["a"]["packages"])
        del mods["b"]
        library.resolve_packages(mods)
        self.assertEqual(len(mods["patch"]["issues"]),2)
        self.assertFalse(mods["patch"]["deps"])
        invalid, _ = library.package(b"CPR\0"+bytes(32)+table(f33=raw[:-1],f39=string(b"wrong")))
        self.assertTrue(invalid["partial"])
        self.assertNotIn("requires",invalid)

    def test_max_updates_behind(self):
        prefs = dict(threshold=4, cutoff=None)
        for behind in (0, 3, 4):
            self.assertTrue(manager.matches_update_filter(dict(behind=behind), prefs))
        self.assertFalse(manager.matches_update_filter(dict(behind=5), prefs))
        self.assertIsNone(manager.matches_update_filter(dict(behind=None), prefs))
        prefs["threshold"] = 0
        self.assertTrue(manager.matches_update_filter(dict(behind=0), prefs))
        self.assertFalse(manager.matches_update_filter(dict(behind=1), prefs))
        self.assertIsNone(manager.matches_update_filter({}, prefs))

    def test_after_calendar_date(self):
        prefs = dict(cutoff="2026-05-01")
        midnight = datetime(2026, 5, 2).timestamp()
        self.assertFalse(manager.matches_update_filter(dict(updated=midnight-1), prefs))
        self.assertTrue(manager.matches_update_filter(dict(updated=midnight), prefs))
        self.assertIsNone(manager.matches_update_filter({}, prefs))

    def test_real_target_not_cross_reference(self):
        key = "000003E8000000A8"
        marker = string(b"[#" + key.encode() + b"]2\\13")
        target = table(f1=string(b"[#1111111100000000]0\\1"), f3=marker)
        pack = table(f1=string(b"Test.Rpk"), f2=array(b"\x06\x12@\0", target))
        acp = b"CPR\0" + bytes(32) + table(f23=string(b"Author"), f26=string(b"OTHER.RPK"),
                                          f38=array(b"\x04\x12@\0", pack))
        info, refs = library.package(acp)
        self.assertEqual(info["author"], "Author")
        self.assertEqual(refs, {"TEST.RPK": {key}})
        raw = int(key, 16).to_bytes(8, "little")
        for record in [raw + string(b"Interior"), string(b"Interior") + raw]:
            self.assertEqual(library.base_entries(marker+record, {key}), {key:"Interior"})
        self.assertFalse(library.base_entries(marker + string(b"False") + bytes(8), {key}))

    def test_fallback(self):
        info, refs = library.package(b"broken\0hero_events.rpk\0")
        self.assertTrue(info["partial"])
        self.assertEqual(refs, {"HERO_EVENTS.RPK": set()})

    def test_numbered_releases(self):
        titles = ["Ogre Update 1.2", "Age of Wonders 4 - Mystic Update 1.1 Hotfix #2",
                  "Age of Wonders 4: Manta 1.2.1 Update - 10/12/2026",
                  "Manta 1.2.1 Hotfix", "Manta 1.3 Update Open Beta",
                  "PC Hotfix [26.05.23]", "The Watcher Update is Here!", "Minor Patch - 26/5/2023"]
        updates = steam.versioned_updates([dict(title=t, date=i+1) for i,t in enumerate(titles)])
        self.assertEqual([u["label"] for u in updates], ["Manta 1.2.1 Hotfix", "Manta 1.2.1",
                                                        "Mystic 1.1 Hotfix #2", "Ogre 1.2"])
        self.assertEqual(updates[0]["date"], 4)
        for prefs in (manager.DEFAULTS, dict(version=updates[0])):
            self.assertFalse(manager.matches_update_filter(dict(updated=3), prefs, updates[0]))
            self.assertFalse(manager.matches_update_filter(dict(updated=4), prefs, updates[0]))
            self.assertTrue(manager.matches_update_filter(dict(updated=5), prefs, updates[0]))
            self.assertIsNone(manager.matches_update_filter(dict(updated=0), prefs, updates[0]))
        self.assertIsNone(manager.matches_update_filter(dict(updated=1,behind=2), manager.DEFAULTS, None))

    def test_legacy_threshold_migration(self):
        self.assertEqual(manager.preferences(dict(threshold=1, cutoff=None, dark=True))["version"], "latest")
        self.assertIsNone(manager.preferences(dict(threshold=3, cutoff=None))["version"])
        self.assertIsNone(manager.preferences(dict(threshold=1, cutoff="2026-03-03"))["version"])
        self.assertIsNone(manager.preferences(dict(threshold=1, cutoff=None, version=None))["version"])

    def test_announcements(self):
        for title in ["Manta 1.1 Hotfix", "The Watcher Update is Here!", "Wolf Update 1.2",
                      "Giant Kings and Ogre Update Out Now!", "Minor Patch - 26/5/2023"]:
            self.assertTrue(steam.released(title))
        for title in ["Manta Update Patch Notes - Coming Tomorrow", "Tiger 1.3 Update Open Beta",
                      "Dev Diary #64 - Empire Tree Update"]:
            self.assertFalse(steam.released(title))

    def test_offline(self):
        cache = {"patches":[{"date":51}, {"date":50}], "items":{}}
        with patch("steam.get", side_effect=OSError):
            new = steam.refresh(["1"], cache)
        self.assertTrue(new["warnings"])
        mod = steam.enrich({"1":{"name":"Test","updated":50}}, new)["1"]
        self.assertEqual(mod["behind"], 1)


class Sandbox(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.paths = (root/"data", root, root/"game", root/"workshop/content/1669000")
        (root/"game").mkdir()
        (root/"game/AOW4.exe").touch()
        (root/"mods").mkdir()
        for sid in "12345":
            folder = self.paths[-1]/sid
            folder.mkdir(parents=True)
            (folder/"Mod.acp").write_bytes(b"TEST.RPK\0")
        self.config = root / "content_load.json"
        self.original = b'{"enabledMods":[],"disabledDLC":["keep"],"extra":true}\n'
        self.config.write_bytes(self.original)
        self.m = manager.Manager(*self.paths)
        for name, value in [("manager.game_running", False), ("manager.subprocess.Popen", None)]:
            mock = patch(name)
            obj = mock.start()
            self.addCleanup(mock.stop)
            if value is False:
                obj.return_value = False
            else:
                self.proc = obj
                self.exit()
        self.act("order", ids=list("12345"))

    def exit(self):
        self.proc.return_value.poll.return_value = 0
        self.assertFalse(self.m.session.busy())

    def act(self, op, **kw):
        self.m.act(dict(op=op, rev=self.m.rev, **kw))

    def test_playlists(self):
        self.act("copy", name="another")
        self.act("order", ids=["2","1"])
        self.act("rename", name="renamed")
        saved = manager.Manager(*self.paths).state
        self.assertEqual(saved["lists"]["renamed"], ["2","1"])
        self.assertEqual(saved["lists"]["My playlist"], list("12345"))
        self.act("delete")
        self.assertEqual(self.m.state["current"], "My playlist")
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_disabled_state(self):
        self.act("toggle",key="2")
        self.act("copy",name="second")
        self.act("toggle",key="3")
        self.act("rename",name="third")
        self.act("order",ids=list("53421"))
        self.m = manager.Manager(*self.paths)
        self.assertEqual(self.m.enabled(),list("541"))
        self.act("order",ids=list("5341"))
        self.act("order",ids=list("53412"))
        self.assertEqual(self.m.enabled(),list("5412"))
        self.act("delete")
        self.assertEqual(self.m.enabled(),list("1345"))
        self.assertNotIn("third",self.m.state["disabled"])

    def test_prompt_and_cascade(self):
        self.act("order",ids=["1","2"])
        self.act("toggle",key="2")
        mods = self.m.lib.mods
        mods["5"]["deps"] = ["3","4"]
        mods["4"]["deps"] = ["2"]
        before = self.m.file.read_bytes()
        with self.assertRaises(manager.EnableRequired) as prompted:
            self.act("order",ids=["1","2","5"])
        self.assertEqual(set(prompted.exception.keys),{"2","3","4"})
        self.assertEqual(self.m.file.read_bytes(),before)
        self.assertEqual(self.m.enabled(),["1"])
        self.act("order",ids=["1","2","5"],approved=prompted.exception.keys)
        enabled = self.m.enabled()
        self.assertEqual(set(enabled),set("12345"))
        self.assertEqual(enabled[-1],"5")
        self.act("toggle",key="2")
        self.assertEqual(self.m.enabled(),["1","3"])
        with self.assertRaises(manager.EnableRequired) as prompted:
            self.act("toggle",key="5")
        self.act("toggle",key="5",approved=prompted.exception.keys)
        self.assertEqual(self.m.enabled(),enabled)
        self.act("order",ids=[k for k in enabled if k!="3"])
        self.assertNotIn("5",self.m.enabled())
        self.assertIn("5",self.m.state["lists"]["My playlist"])

    def test_temporary_binary_dependencies(self):
        self.act("toggle",key="5")
        self.m.lib.mods["1"]["deps"] = ["4"]
        self.m.lib.mods["4"]["deps"] = ["5"]
        for op,expected in [("start","1245"),("fail","145"),("pass","2")]:
            self.act(op)
            config = json.loads(self.config.read_bytes())
            self.assertEqual([Path(x["path"]).name for x in config["enabledMods"]],list(expected))
            self.assertEqual(self.m.enabled(),list("1234"))
            self.exit()
        t = self.m.state["test"]
        self.assertEqual(t["pool"],["1","2"])
        self.assertEqual(t["history"][0]["ids"],list("1245"))
        self.assertEqual(t["history"][0]["candidates"],list("12"))
        self.act("stop")
        self.assertEqual(self.m.enabled(),list("1234"))

    def test_complement_and_cycle(self):
        self.m.lib.mods["4"]["deps"] = ["1"]
        self.m.lib.mods["1"]["deps"] = ["4"]
        self.act("start")
        self.assertEqual(self.m.state["test"]["actual"], list("1234"))
        self.exit()
        self.act("pass")
        self.assertEqual(self.m.state["test"]["actual"], list("145"))
        self.exit()
        self.act("stop")
        self.act("toggle",key="1")
        self.assertEqual(self.m.enabled(),list("235"))

    def test_preexisting_missing_requirements(self):
        self.act("order",ids=["1"])
        self.m.lib.mods["1"]["deps"] = ["3"]
        with self.assertRaises(manager.EnableRequired):
            self.act("launch")
        self.proc.assert_not_called()
        self.act("start")
        self.assertEqual(self.m.state["test"]["actual"],["3","1"])
        self.exit()
        self.act("stop")
        self.assertEqual(self.m.enabled(),["1"])
        self.m.lib.mods["3"]["issues"] = ["BASE (missing)"]
        with self.assertRaisesRegex(ValueError,"BASE"):
            self.act("start")
        self.assertIsNone(self.m.state["test"])
        self.assertEqual(self.config.read_bytes(),self.original)

    def test_disabled_not_in_game_or_trial(self):
        self.act("toggle",key="2")
        self.m.lib.mods["2"]["missing"] = True
        for op,expected in [("launch","1345"),("start","13"),("pass","45")]:
            self.act(op)
            paths = json.loads(self.config.read_bytes())["enabledMods"]
            self.assertEqual([Path(d["path"]).name for d in paths],list(expected))
            self.exit()
        self.act("stop")
        self.assertEqual(self.m.enabled(),list("1345"))

    def test_disabled_all(self):
        for key in "12345":
            self.act("toggle",key=key)
        with self.assertRaises(ValueError):
            self.act("start")
        self.act("launch")
        self.assertEqual(json.loads(self.config.read_bytes())["enabledMods"],[])
        self.exit()

    def test_disabled_conflicts(self):
        mods = {k:{"hooks":{"ONE.RPK":["abc"]}} for k in "12"}
        self.assertEqual(manager.conflicts(mods,self.m.enabled())[0][2],{"abc":["1","2"]})
        self.act("toggle",key="2")
        self.assertFalse(manager.conflicts(mods,self.m.enabled()))

    def test_old_state_and_preferences(self):
        state = self.m.state.copy()
        state.pop("disabled")
        manager.save(self.m.file,state)
        self.m = manager.Manager(*self.paths)
        self.assertEqual(self.m.enabled(),list("12345"))
        self.m.settings(dark=True,hide=True,threshold=3,cutoff="2026-04-04")
        self.assertEqual(manager.Manager(*self.paths).prefs,self.m.prefs)
        self.m.settings(threshold=0, cutoff=None)
        self.assertEqual(manager.Manager(*self.paths).prefs["threshold"], 0)
        with self.assertRaises(ValueError):
            self.m.settings(threshold=-1)
        self.act("toggle",key="4")
        self.assertEqual(manager.Manager(*self.paths).enabled(),list("1235"))

    def test_open_folder(self):
        with patch("manager.os.startfile",create=True) as start:
            self.m.open_folder("3")
            start.assert_called_once_with(str(self.paths[-1]/"3"),"open")
            with self.assertRaises(ValueError):
                self.m.open_folder("invalid")

    def test_launch_restore(self):
        self.proc.return_value.poll.return_value = None
        self.act("launch")
        config = json.loads(self.config.read_bytes())
        self.assertEqual(config["disabledDLC"], ["keep"])
        self.assertTrue(config["extra"])
        self.assertEqual([Path(d["path"]).name for d in config["enabledMods"]], list("12345"))
        with self.assertRaises(ValueError):
            self.act("launch")
        self.exit()
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_external_change(self):
        self.act("launch")
        self.config.write_bytes(b"{}")
        self.exit()
        self.assertEqual(self.config.read_bytes(), b"{}")
        backup = next((self.paths[0]/"backups").glob("*.json"))
        self.assertEqual(backup.read_bytes(), self.original)

    def test_crash_recovery(self):
        self.act("launch")
        self.m = manager.Manager(*self.paths)
        self.exit()
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_failed_start(self):
        self.proc.side_effect = OSError("test")
        with self.assertRaises(OSError):
            self.act("start")
        self.assertEqual(self.config.read_bytes(), self.original)
        self.assertFalse(self.m.state["test"]["launched"])
        self.proc.side_effect = None
        self.act("trial")
        self.assertTrue(self.m.state["test"]["launched"])

    def test_pause_launch_continue_and_resume(self):
        self.act("toggle", key="5")
        self.act("start", cumulative=True)
        self.assertEqual(self.proc.call_args.args[0], [str(self.paths[2]/"AOW4.exe")])
        self.exit()
        self.act("pass")
        self.exit()
        pending = json.loads(self.m.file.read_bytes())["test"]
        with self.assertRaises(ValueError):
            self.act("launch")
        self.act("pause")
        self.m = manager.Manager(*self.paths)
        for operation in ("pass", "fail", "trial", "manual", "toggle", "start"):
            with self.assertRaises(ValueError):
                self.act(operation)
        self.proc.return_value.poll.return_value = None
        self.act("launch", continue_game=True)
        self.assertEqual(self.proc.call_args.args[0], [str(self.paths[2]/"AOW4.exe"), "--continuelastsave"])
        loaded = json.loads(self.config.read_bytes())["enabledMods"]
        self.assertEqual([Path(item["path"]).name for item in loaded], list("1234"))
        with self.assertRaises(ValueError):
            self.act("resume")
        self.exit()
        self.assertEqual(self.config.read_bytes(), self.original)
        self.act("resume")
        self.assertEqual(self.m.state["test"], dict(pending, paused=False))
        self.act("pass", continue_game=True)
        self.assertEqual(self.proc.call_args.args[0][-1], "--continuelastsave")
        self.assertEqual(self.m.state["test"]["actual"], list("1234"))

    def test_manual_grid_and_temporary_requirements(self):
        self.act("toggle", key="4")
        self.m.lib.mods["4"]["deps"] = ["1"]
        for invalid in ([], ["6"]):
            with self.assertRaises(ValueError):
                self.act("manual", ids=invalid)
        self.act("manual", ids=["4","2","2"])
        self.assertEqual(self.m.state["test"]["actual"], list("124"))
        self.exit()
        with self.assertRaises(ValueError):
            self.act("manual", ids=["3"])
        self.act("fail")
        self.assertEqual(manager.test_statuses(self.m.state["test"]), {"1":"Failed","2":"Failed","4":"Failed"})
        self.act("manual", ids=["4"])
        self.exit()
        self.act("pass")
        self.assertEqual(manager.test_statuses(self.m.state["test"]), {"1":"Worked","2":"Failed","4":"Worked"})
        self.assertEqual(self.proc.call_count, 2)
        self.act("stop")
        self.assertEqual(self.m.enabled(), list("1235"))
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_manual_trial_preserves_binary_progress(self):
        self.act("start", cumulative=True)
        self.exit()
        self.act("pass", review=True)
        self.assertEqual(self.proc.call_count, 1)
        self.assertEqual(manager.trial_parts(self.m.state["test"]), (list("123"), ["4"]))
        self.act("manual", ids=["5"])
        self.exit()
        self.m = manager.Manager(*self.paths)
        self.act("fail")
        self.assertEqual(self.proc.call_count, 2)
        self.assertEqual(manager.trial_parts(self.m.state["test"]), (list("123"), ["4"]))
        self.act("trial")
        self.assertEqual(self.m.state["test"]["actual"], list("1234"))
        self.exit()
        self.act("pass")
        self.exit()
        self.act("pass")
        self.assertEqual(self.m.state["test"]["result"], "passed")
        self.assertEqual(self.proc.call_count, 4)

    def test_binary_search(self):
        for op, expected in [("start","123"),("pass","45"),("fail","4"),("pass","5")]:
            self.act(op)
            config = json.loads(self.config.read_bytes())
            self.assertEqual([Path(d["path"]).name for d in config["enabledMods"]],list(expected))
            self.exit()
            self.m = manager.Manager(*self.paths)
        self.act("fail")
        self.assertEqual(self.m.state["test"]["result"], "suspect")
        self.assertEqual(self.m.state["test"]["pool"], ["5"])
        self.act("stop")
        self.assertEqual(self.m.state["lists"]["My playlist"],list("12345"))
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_both_halves_pass(self):
        for op in ["start","pass","pass"]:
            self.act(op)
            self.exit()
        self.assertEqual(self.m.state["test"]["result"], "inconclusive")
        self.assertEqual(self.proc.call_count, 2)

    def test_cumulative_cross_half_interaction(self):
        for sid in "678":
            folder = self.paths[-1]/sid
            folder.mkdir()
            (folder/"Mod.acp").write_bytes(b"TEST.RPK\0")
        self.act("scan")
        self.act("order", ids=list("12345678"))
        self.act("start", cumulative=True)
        for expected in ("1234", "123456", "12345", "123456"):
            paths = json.loads(self.config.read_bytes())["enabledMods"]
            loaded = [Path(d["path"]).name for d in paths]
            self.assertEqual(loaded, list(expected))
            self.exit()
            self.m = manager.Manager(*self.paths)
            self.act("fail" if {"2", "6"}.issubset(loaded) else "pass")
        t = self.m.state["test"]
        self.assertEqual(t["result"], "suspect")
        self.assertEqual(t["pool"], ["6"])
        self.assertEqual(t["kept"], list("12345"))
        self.assertEqual(t["history"][1]["kept"], list("1234"))
        self.assertEqual(t["history"][1]["candidates"], list("56"))
        self.assertEqual(self.proc.call_count, 4)
        self.act("stop")
        self.assertEqual(self.m.enabled(), list("12345678"))
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_cumulative_all_pass_and_retry(self):
        self.act("start", cumulative=True)
        for op, expected in [("pass","123"), ("trial","1234"), ("pass","1234"), ("pass","12345")]:
            self.assertEqual(self.m.state["test"]["actual"], list(expected))
            self.exit()
            self.act(op)
        self.assertEqual(self.m.state["test"]["result"], "passed")
        self.assertEqual(len(self.m.state["test"]["history"]), 3)
        self.assertEqual(self.proc.call_count, 4)

    def test_cumulative_requirements(self):
        self.act("toggle", key="5")
        self.m.lib.mods["1"]["deps"] = ["4","5"]
        self.act("start", cumulative=True)
        self.assertEqual(self.m.state["test"]["actual"], list("1245"))
        self.exit()
        self.act("pass")
        self.assertEqual(self.m.state["test"]["actual"], list("12345"))
        self.exit()
        self.act("pass")
        t = self.m.state["test"]
        self.assertEqual(t["result"], "passed")
        self.assertEqual(t["history"][1]["candidates"], ["3"])
        self.assertEqual(self.m.enabled(), list("1234"))
        self.assertEqual(self.proc.call_count, 2)

    def test_cumulative_failure_does_not_repeat(self):
        self.act("start", cumulative=True)
        for op, expected in [("fail","123"), ("pass","12"), ("pass","123")]:
            self.assertEqual(self.m.state["test"]["actual"], list(expected))
            self.exit()
            self.act(op)
        self.assertEqual(self.m.state["test"]["result"], "inconclusive")


if __name__ == "__main__":
    unittest.main()

