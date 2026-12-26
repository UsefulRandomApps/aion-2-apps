# Aion 2 Min-Max Studio

**Unzip -> Double-click `Aion2_MinMax_Studio.exe` (or `Launch_Aion2_MinMax.bat`). No Python or installation required.**

A small local Windows tool that analyzes any Aion 2 Global character and builds a personal min-max roadmap: **what to pursue first, and where and how to get it**.

No servers, no hosting, no accounts, no extra Python packages. It only makes normal web requests to PlayNC's public Aion 2 website API (the same data the official armory site shows). It never reads, hooks, or injects into the game client.

## Run it

1. Right-click the zip, choose **Extract All...**, and pick a folder (for example your Desktop). Do not run the app from inside the zip.
2. Double-click **Aion2_MinMax_Studio.exe**.
   - If Windows SmartScreen says "Windows protected your PC" (the launcher is not code-signed), click **More info**, then **Run anyway**.
   - If you prefer not to use the .exe, double-click **Launch_Aion2_MinMax.bat** instead. It starts the same app.
3. A clean app window opens (Microsoft Edge or Google Chrome in app mode, no address bar). If neither is installed, it opens in your default browser.
4. Type a character name, pick the region (NA East, NA West, Europe, Asia, Latin America) and click **Analyze**, or click **Import NotMeter Code (NMCHAR5.)**.

The official Python 3.12 runtime from python.org is bundled in the `runtime` folder, so nothing needs to be installed. The app runs fully locally. Saved characters, checkmarks and settings are stored in your Windows user folder (`%LOCALAPPDATA%\Aion2_MinMax_Studio\profiles`), outside the app folder, so they survive every update. When the app opens it automatically loads the last character you viewed.

## Updates (v1.2.0)

The app checks GitHub for a newer release in the background when it opens. If one is available, a gold banner appears: **Update vX.Y.Z available — Update & Restart**. Click it and the app downloads the release, replaces only its own app files (`aion2_minmax.py`, `ui/`, `data/`, `README.md`) and restarts on the same window. The `.exe` launcher and the bundled `runtime/` are never replaced, so Windows SmartScreen does not ask again, and your saved characters are never touched. You can also click **Check updates** next to the version pill in the top bar at any time.

If you are on v1.1.0 or older, download v1.2.0 once from GitHub and unzip it (SmartScreen may ask one last time). From v1.2.0 onward, updates are one click inside the app. Saved characters from an older `profiles` folder next to the app are copied into the user folder automatically on first start.

## What it does

- **Live character data** from PlayNC: profile, Combat Power, Item Level, stats, every equipped item with enchant / Amplify levels, manastones / soulstones, theostones, Arcana, skills, stigmas, Daevanion boards, titles, wings and pet.
- **Benchmark comparison**: Every class (Gladiator, Templar, Assassin, Ranger, Sorcerer, Spiritmaster, Cleric, Chanter) is compared with the top players of that same class. Bundled per-class benchmarks live in `data/benchmarks.json`; other classes also refresh from the matching public top-player build page on aion2tierlist.com when it is reachable.
- **#1 → #N upgrade roadmap**: each card shows rank, estimated impact, what you have now vs. the target, and the exact **Where** / **How** to get it (Dragon Lord crafting ladder, dungeon drops, Substance Morph, shops, etc.).
- **Build goal checkboxes**: Max DPS, Tankiness / Survivability, PvE Hard Mode, PvP. Any combination re-ranks the roadmap, stat priorities, manastone / soulstone and theostone targets.
- **Hard Mode gates**: progress bars for 220K, 240K, 256.8K (Top-5K median) and the median Combat Power of the top players of the character's own class.
- **Auto-tracking**: every analysis saves a timestamped snapshot in `<region>_<serverId>_<name>.json` in your user profiles folder. **Refresh Live Data** pulls fresh data and shows a **Progress since last sync** banner (CP delta, Item Level delta, changed slots / stones / stigmas / Daevanion, newly completed upgrades). Finished upgrades drop off the roadmap automatically.
- **Mark Completed / Already Maxed**: every card has a one-click toggle. It is saved in the character's profile JSON and survives live refreshes. Use **Undo** in the "Marked completed by you" section to restore a card.
- **All Stigmas Maxed (Lv. 20)** (v1.2.0): one checkbox at the top of the **Skills & Stigmas** tab marks every stigma as Lv. 20 and clears all stigma leveling steps from the roadmap. It is saved in the character's profile and stays on across PlayNC refreshes, NotMeter imports and app updates. It is tied to the stigma patch it was confirmed on; if a later app version notes a new Aion 2 stigma patch, the checkbox asks you to re-confirm with one click.
- **Preset 1 note & Active checkboxes** (v1.2.1): PlayNC and NotMeter only export Skill/Stigma Preset 1. On the **Skills & Stigmas** tab, every Active skill, Passive skill and Stigma row has an **Active** checkbox. Tick the ones you actually use in Preset 2 or 3 (PvE/PvP). The choice is saved per character and stays across PlayNC refreshes, NotMeter imports and app updates; upgrade recommendations and the exported guide then use your active selection. A small **Reset** link returns a category to Preset 1 as exported.
- **Dungeon Gear Only (F2P)** (v1.3.0): a Build Goal checkbox. When checked, gear slots whose top-player pick is crafted Dragon Lord gear instead target the best real dungeon / drop item for that slot and class (for example Nuakum, Ancient Spirit, Durvati, Afflicted Bakarma, Enraged Kromede or Ludra drops), with its dungeon source chips. Each switched gear card and Gear & Stones row shows a small **Crafted gear is long-term BiS** note with a **Switch to Crafted BiS** checkbox that puts just that slot back on crafted priority. Slots where you already wear crafted gear at or above the dungeon target's item level are left alone. Choices are saved per character across refreshes, NotMeter imports and updates, and the exported guide mirrors them.
- **Manual skill level dropdowns** (v1.3.0): every Active skill, Passive skill and Stigma row on the **Skills & Stigmas** tab has a small level dropdown. It starts at the auto-populated PlayNC / NotMeter level (or Lv. 20 with All Stigmas Maxed) and lets you pick the level you really have. Manual levels are saved per character, recalculate the roadmap right away, and survive refreshes, NotMeter imports and updates. The section's **Reset** link returns that section to the auto-populated levels.
- **Cleaner Pursue First tile** (v1.3.0): the top banner now shows the title, compact Now / Target / impact / source chips and one short next step.
- **Daevanion & Titles**: each of the 7 Daevanion boards is a card showing current opened nodes vs the class top-player average and the board cap, with a Pursue First badge on the highest-impact board for the checked goals. Click a card to expand the node grid (available after a NotMeter import). The **Stat-Optimized Daevanion Path** then computes the best connected layout for your class and checked Build Goals using exactly the Daevanion points you have already spent on that board (Common 1 pt, Rare 2 pts, Legend 3 pts, Unique/core 4 pts, Start free). Red borders mark tiles to remove, green borders mark tiles to add. Each board header shows **Using your X pts**. Roadmap guide cards can be collapsed by clicking their header. Titles shows equipped Attack / Defense / Etc titles and collected count vs slot priority and the collection target.
- **NotMeter paste-import**: click **Import NotMeter Code (NMCHAR5.)** next to the search bar and paste a NotMeter character share code (`NMCHAR1.` to `NMCHAR5.`), or drop / choose a decoded NotMeter JSON file. The code is decoded inside the app window by the bundled Brotli decoder (`ui/brotli_decode.js`), so nothing extra needs to be installed. The decoded JSON is checked (uncompressed length and the first 12 bytes of its SHA-256) and sent to the local `/api/import-notmeter` endpoint. If the optional Python `brotli` package happens to be installed, the endpoint can also decode a share code itself.
  - The import reads the profile, all gear with the exact **Soul Imprint %** of every piece, skills and stigmas, Arcana, all 7 Daevanion boards and the NotMeter character sheet, then merges it with the character's saved profile on this PC.
  - Manual **Already Maxed / Completed** checkmarks are always kept. NotMeter, like PlayNC, can report base stigma levels, so an import never undoes a stigma you marked as already maxed.
  - Low Soul Imprint pieces (for example a bracelet at 29.1% or earrings at 71%) get their own roadmap cards, and every gear card shows its Soul Imprint %. Daevanion cards show the exact nodes still unopened on each board, and a summary banner lists the low Soul Imprint pieces and board gaps.
- **Saved characters** in the left sidebar: click one to switch and refresh it.
- **Export Shareable Guide**: downloads a single self-contained HTML file of the character's guide that you can post on Discord.

## Share with friends

Send them `Aion2_MinMax_Studio.zip`. They unzip it and double-click `Aion2_MinMax_Studio.exe` (or `Launch_Aion2_MinMax.bat`). No Python, no installer, no setup.

`Build_Standalone_EXE.bat` is an optional leftover for building a PyInstaller .exe; it is not needed to run or share the app.

## Files

| File | Purpose |
| --- | --- |
| `Aion2_MinMax_Studio.exe` | 1-click launcher (starts the bundled runtime with no console window) |
| `aion2_minmax.py` | The app (Python standard library only) |
| `runtime/` | Bundled official Python 3.12.8 embeddable runtime from python.org, plus `cacert.pem` as an HTTPS certificate fallback |
| `Launch_Aion2_MinMax.bat` | Plain-text alternative launcher (uses the bundled runtime) |
| `Build_Standalone_EXE.bat` | Optional one-click .exe build |
| `ui/` | The app window interface, including the bundled Brotli decoder for NotMeter share codes |
| `data/benchmarks.json` | Bundled benchmark, item catalog and acquisition sources |
| `profiles/` | Empty placeholder. Saved characters now live in `%LOCALAPPDATA%\Aion2_MinMax_Studio\profiles` (older saves there are migrated automatically) |

## Command line

`python aion2_minmax.py --no-browser --port 8742` starts the local server without opening a window.

## Notes

- Estimated CP impact splits the gap to the benchmark median across open upgrades by priority; it is guidance, not an exact in-game value.
- PlayNC profile data updates after the character logs out, so very recent changes may appear on the next sync.
- If a game patch changes item sources, the bundled `data/benchmarks.json` can be edited by hand.
