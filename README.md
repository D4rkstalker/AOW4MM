# Age of Wonders 4 Mod Manager

## Portable Windows download

Extract **AOW4MM-Windows-x64.zip** into a writable folder and run **AOW4MM.exe**. Python and Qt are included. The app creates its own `data` folder beside the executable on first run. To keep your existing playlists, exit the game and manager, then put the new executable beside your existing `data` folder. Keep this folder when upgrading. Click **Sync Steam** on first use to populate Workshop and release metadata.

## Running from source

Double-click **Start AOW4MM.cmd** for the native Windows application. The launcher uses PySide6 Essentials in a private `.venv` and installs it from PyPI if missing. The main window runs without a browser or local server. Right-click a Workshop mod and choose **Open in Steam Workshop** to open the item in the Steam desktop client. The mod details button uses the same link.

If the previous browser version is still running, close its console before editing playlists here. Both versions use the same playlist file.

## Moving the manager and locating the game

Close the manager and game before moving the entire AOW4MM folder, including `data`, to any writable folder. Start it with **Start AOW4MM.cmd**. The application keeps its settings, playlist files and backups with it.

On startup it checks the Windows Documents location, including redirected folders, and searches Steam's configured libraries. The game installation and Workshop downloads can be on separate drives. If a required folder is missing or a saved path is invalid, the folder picker opens before any playlist is loaded.

Use **Folders** in the header to check or change these locations.

- **Game Documents** is normally `Documents/Paradox Interactive/Age of Wonders 4`. Select the folder containing the local `mods` directory and launcher data. The manager writes `content_load.json` here during play.
- **Game installation** contains `AOW4.exe`.
- **Steam Workshop** normally ends in `steamapps/workshop/content/1669000`. Keep it on Auto if there are no downloads.

**Browse** sets a manual path. **Auto** clears one override and **Detect all** clears all three in the dialog. **Save** stores manual overrides in `data/folders.json` and rescans immediately. Automatic paths are checked again at every startup. If an interrupted session needs recovery, select its original Game Documents location before switching folders.

## Desktop controls

- Right-click a mod in either pane and select **Open mod folder** to show its directory in Explorer. Double-click the mod name for details.
- **Hide in playlist** hides all entries in the current playlist from the library, including disabled ones.
- Click **≥ 1 update** beside **Outdated only** to set the minimum number of releases behind, or choose a calendar cutoff. The release count is inclusive. A date cutoff flags only mods last updated before the selected local day. Unknown dates are excluded. The amber age labels and **Outdated only** filter use the same rule.
- In **Load order**, uncheck a row to disable it or check it again to enable it. Space toggles the focused row. Disabled mods retain their positions and are excluded from launches, conflict checks and binary tests. Filter the right pane to show enabled, disabled or missing entries.
- Sort the playlist view independently by **Name**, **Last updated** (newest first), or **Uploader**. Row numbers always show the saved load order. Switch back to **Load order** to reorder mods. Sorting leaves game launches and binary-test splits unchanged.
- The header switches between **Dark theme** and **Light theme**. Theme, hide and cutoff preferences persist in `data/settings.json` across playlists and restarts.

## Clone local

Right-click an installed Workshop mod in either pane and choose **Clone local**. The manager copies all files, including metadata and nested folders, into the local mods directory under Game Documents. A root file named `Example.acp` produces `mods/Example/`. Choose which name to use if there are multiple root ACP files. Existing directories are never overwritten. The Workshop subscription and load order stay unchanged.

Find the copy with the **Local** filter. Disable the Workshop original before enabling the copy because they share the same internal package ID. The copy retains its installed update date until local files change. Subsequent Workshop updates do not modify it.

## RPK dates

The second indicator on each mod compares the installed update time to the modification time of each distinct hooked RPK under the game's Content folder, including DLC. **Newer RPKs** filters by this check independently of the release threshold. Double-click a mod to inspect the timestamps. **Rescan** refreshes these dates after a game update.

- **X outdated RPK hooks** counts files newer than the installed mod. A newer file might have changed unrelated entries. Reinstalling or verifying game files can also change their timestamps.
- Green **No outdated patches** means the mod is behind on announcements and none of its verified hooks is newer. This does not prove compatibility.
- **No RPK hooks** and **RPK dates unknown** are neutral. Missing dates, unmatched filenames and partial scans cannot produce a green result.
- When Steam reports an update that is still pending, the RPK check uses the installed timestamp. The release count continues to use the latest known Workshop timestamp.

## Playlists

On first start the manager copies Paradox playsets, including disabled entries, into `data/playlists.json` and opens the active playset. Existing manager playlists retain their contents on upgrade. Changes save automatically in the manager. The launcher database is opened read-only.

- Use **New playlist** for a blank list. **Manage** renames, duplicates, deletes or imports a fresh copy of a Paradox playset. Use **Rescan** first if you've edited playsets in Paradox.
- Choose **+** on the left to append a mod. Remove it with **×** on the right, Delete, or the left pane's checkmark. Drag rows in the unfiltered playlist, focus a row and press Alt + Up or Down, or right-click to move it to the top or end.
- Both mod searches match only the displayed mod name, ignoring case. Both panes show the estimated number of releases behind, including for disabled entries. **Group by RPK** groups by verified game packs, including DLC. Mods may appear in several groups. The count is unique mods.
- **Rescan** reads installed files, local Steam records and Paradox playsets again. **Sync Steam** refreshes public metadata and patch history. The app never subscribes, unsubscribes, downloads mods or deletes their files. An old playlist can contain unavailable mods. Use its missing count to review them.

## Dependencies

The manager reads package identifiers from ACP field 20 and declared requirements from field 33. Workshop titles can differ from these identifiers. Double-click a mod to see its requirements and which installed mods depend on it.

Adding or enabling a mod that needs other packages prompts you to add or re-enable all required mods, including nested requirements. Declining cancels the change. Newly added requirements go before the mod that needs them. Existing entries keep their positions. Disabling or removing a base automatically disables its dependents and keeps them in the playlist.

If a declared requirement is missing or matches multiple installed packages, the manager reports the package name. Install the required package or resolve the duplicate and rescan. The manager cannot detect dependencies the author omitted from the ACP.

## Launch and recovery

Close the Paradox launcher before launching and keep Steam running. **Launch game** backs up the existing Documents `content_load.json` in `data/backups`, substitutes only the enabled mod list and runs `AOW4.exe` from the game directory. The manager restores the original bytes after the game closes. If the manager is interrupted, restart it to recover from `data/session.json`. If another program changed the file meanwhile, the manager leaves that edit in place. Compare the saved backup manually if needed.

**Binary test** splits enabled candidates and temporarily restores the requirements of each half, even if they are disabled or outside the playlist. **Trial details** lists candidates and restored requirements separately. The saved playlist stays unchanged.

Exit the game after testing and choose **Worked** or **Failed**. Worked switches halves. Failed splits the failing candidates. Each answer starts the next trial automatically until one candidate remains and fails or the result is inconclusive. A failure with dependencies could come from any of those packages or their interaction. Use **End test** to stop and use a separate save during testing.

## Interpreting results

- **Conflicts** groups selected mods by RPK. The reader uses the ACP override directory (field 38), follows each pack's entry records and compares the 64-bit target IDs in field 3. This avoids counting every embedded reference as an edit. It cross-checks IDs against installed RPKs for readable names. These binary layouts were inferred from local files and may change. Unverified IDs and file-only hooks are shown separately. A shared target cannot prove a property-level collision.
- By default, **Outdated only** includes mods at least one Steam release or hotfix announcement behind. Click the footer to inspect the list. News titles are filtered to exclude previews and beta posts. Unannounced builds and unusual titles can be missed. Older mods can still work.
- Subscription status comes from Steam's local Workshop manifest with launcher and disk fallbacks. It can lag the online account. Steam's [Workshop details API](https://partner.steamgames.com/doc/webapi/ISteamRemoteStorage) returns titles, creator IDs and timestamps. The [news API](https://partner.steamgames.com/doc/webapi/ISteamNews) supplies announcements. Results are cached in `data/steam.json`. Sync sends numeric Workshop IDs to Steam. Local mod names and files stay on this computer.
- Uploader labels use a package author associated with the Steam creator or the numeric ID. Optionally, if the environment provides `STEAM_WEB_API_KEY`, sync also retrieves [Steam profile names](https://partner.steamgames.com/doc/webapi/ISteamUser). Local mod dates use file modification times.

## Building a portable release

On Windows x64 with 64-bit Python 3.14, run **Build portable.cmd** in the source directory. The first build needs network access for dependencies. It creates a private build environment, runs the test suite, builds a windowed single-file executable using PyInstaller and tests it in a temporary folder with a restricted PATH. The ZIP includes source and notices using a fixed file list. It excludes all personal playlists, cache files, mods and backups.

Distribute `dist/AOW4MM-Windows-x64.zip`. A standalone `dist/AOW4MM.exe` and checksums in `dist/SHA256SUMS.txt` are also generated. The build does not sign or publish the executable.

## Development

Directory discovery and validation live in `locations.py`. **Sources** shows the resolved paths. Run `.venv\Scripts\python.exe -m unittest -v` for all checks, including the offscreen Qt controls and simulated game launches. Run `.venv\Scripts\python.exe app.py` for the desktop app with console output.

