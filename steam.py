"""Public Steam Web API. Only Workshop item IDs go into the item query."""
from copy import deepcopy
import json
import os
import re
import time
from urllib.parse import urlencode
from urllib.request import urlopen

API = "https://api.steampowered.com/"
NEWS = "ISteamNews/GetNewsForApp/v2/?appid=1669000&count=500&maxlength=100&feeds=steam_community_announcements"


def get(path, form=None):
    body = urlencode(form).encode() if form else None
    with urlopen(API + path, body, timeout=15) as response:
        return json.load(response)


def released(title):
    if re.search(r"beta|dev diary|coming|preview|upcoming|announcement|tomorrow", title, re.I):
        return False
    return bool(re.search(
        r"\b(?:hotfix|minor patch)\b|\b\d+(?:\.\d+)+\s+update\b|"
        r"\bupdate\s+(?:\d+\.\d+|(?:is |are )?(?:out now|here))\b", title, re.I))


def refresh(ids, previous):
    cache = deepcopy(previous)
    items = cache.setdefault("items", {})
    warnings = []
    now = int(time.time())
    try:
        news = get(NEWS)["appnews"]["newsitems"]
        releases = {i["gid"]: dict(title=i["title"], date=int(i["date"]))
                    for i in news if released(i["title"])}
        if not releases:
            raise ValueError("No releases found")
        cache["patches"] = sorted(releases.values(), key=lambda p: -p["date"])
        cache["newsTime"] = now
    except (OSError, ValueError, KeyError, TypeError) as exc:
        warnings.append(f"Steam news unavailable ({type(exc).__name__}). Keeping cached dates.")
    count = 0
    ids = [sid for sid in ids if sid.isdecimal()]
    for i in range(0, len(ids), 50):
        batch = ids[i:i+50]
        form = {f"publishedfileids[{n}]": sid for n, sid in enumerate(batch)}
        form["itemcount"] = len(batch)
        try:
            result = get("ISteamRemoteStorage/GetPublishedFileDetails/v1/", form)
            for r in result["response"]["publishedfiledetails"]:
                sid = str(r["publishedfileid"])
                if sid in batch and r["result"] == 1 and int(r["consumer_app_id"]) == 1669000:
                    items[sid] = dict(title=r["title"], creator=str(r["creator"]),
                                      updated=int(r["time_updated"]), checked=now)
                    count += 1
        except (OSError, ValueError, KeyError, TypeError) as exc:
            warnings.append(f"Workshop unavailable ({type(exc).__name__}). Keeping cached details.")
            break
    if count < len(ids):
        warnings.append(f"Steam returned details for {count} of {len(ids)} items.")
    key = os.getenv("STEAM_WEB_API_KEY")
    if key:
        creators = sorted({items[sid]["creator"] for sid in ids if sid in items})
        for i in range(0, len(creators), 100):
            params = urlencode(dict(key=key, steamids=",".join(creators[i:i+100])))
            try:
                result = get("ISteamUser/GetPlayerSummaries/v2/?" + params)
                for profile in result["response"]["players"]:
                    cache.setdefault("profiles", {})[str(profile["steamid"])] = profile["personaname"]
            except (OSError, ValueError, KeyError, TypeError):
                warnings.append("Steam profile names unavailable. Using package authors or IDs.")
                break
    cache["warnings"] = warnings
    cache["checked"] = now
    cache["count"] = count
    return cache


def enrich(mods, cache):
    patches = cache.get("patches", [])
    result = {}
    # Keep one stable sort key per uploader even when package credits differ.
    aliases = {}
    for key, mod in mods.items():
        creator = cache.get("items", {}).get(key, {}).get("creator")
        if creator and mod.get("author"):
            aliases.setdefault(creator, mod["author"])
    for key, mod in mods.items():
        record = cache.get("items", {}).get(key, {})
        creator = record.get("creator", "")
        uploader = cache.get("profiles", {}).get(creator) or aliases.get(creator) or mod.get("author")
        stamp = record.get("updated", 0)
        installed = mod["updated"]
        source = "Local files" if mod.get("local") else "Steam manifest / launcher"
        if stamp and stamp >= installed:
            source = "Steam Workshop"
        date = max(stamp, installed)
        behind = sum(p["date"] > date for p in patches) if patches and date else None
        result[key] = dict(mod, name=record.get("title") or mod["name"],
                           uploader=uploader or creator or "Unknown", creator=creator, updated=date,
                           source=source, behind=behind, pending=bool(installed and stamp > installed))
    return result

