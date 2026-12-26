[![Download Aion 2 Min-Max Studio for Windows](https://img.shields.io/badge/%E2%AC%87%EF%B8%8F_Download_Aion_2_Min--Max_Studio_for_Windows-1--Click%2C_No_Install-2ea44f?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/UsefulRandomApps/aion-2-apps/releases/latest/download/Aion2_MinMax_Studio.zip)

# [⬇️ Download Aion 2 Min-Max Studio for Windows (1-Click, No Install)](https://github.com/UsefulRandomApps/aion-2-apps/releases/latest/download/Aion2_MinMax_Studio.zip)

## How to Run

1. **Click Download above.** It saves `Aion2_MinMax_Studio.zip` to your PC.
2. **Right-click the `.zip` → Extract All.** Pick a folder like your Desktop. Don't run the app from inside the zip.
3. **Double-click `Aion2_MinMax_Studio.exe`.** No Python or setup needed.
   - If Windows SmartScreen pops up ("Windows protected your PC"), click **More info → Run anyway**.
   - Or double-click `Launch_Aion2_MinMax.bat` instead. It starts the same app.

> **Used GitHub's green Code → Download ZIP button?** That works too! Open the `aion-2-minmax-studio` folder inside it, then double-click `Aion2_MinMax_Studio.exe`. The 1-click `.exe` and the bundled runtime are included there.

---

# Aion 2 Apps

Lightweight, 1-click local tools for **Aion 2**. Every Windows tool here ships with its runtime bundled: unzip it and double-click. No Python install and no setup needed.

## Aion 2 Min-Max Studio

A small local Windows app that analyzes any Aion 2 Global character and builds a personal min-max roadmap: **what to pursue first, and where and how to get it**.

After the app opens, type a character name, pick the region, and click **Analyze**, or click **Import NotMeter Code (NMCHAR5.)** and paste a NotMeter share code.

## Features

- **All 8 Aion 2 classes**: Gladiator, Templar, Assassin, Ranger, Sorcerer, Spiritmaster, Cleric, and Chanter. Each one is compared with the top players of its own class.
- **Live PlayNC lookup + NotMeter `NMCHAR` share-code import**: pull a character from PlayNC's public armory data, or paste a NotMeter code (`NMCHAR1.` to `NMCHAR5.`) to add exact Soul Imprint %, Daevanion nodes, and more.
- **Build Goal checkboxes**: Max DPS, Tankiness / Survivability, PvE Hard Mode, and PvP. Any combination re-ranks the roadmap and stat priorities.
- **Current vs. Optimal gear and stat-roll comparisons**: see what you have now next to the target, with the **Where** and **How** to get each upgrade.
- **Expandable Daevanion boards**: all 7 boards start as Current vs. Optimal cards, and you can click one to expand its node grid after a NotMeter import.
- **Stat-Optimized Daevanion Path (v1.1.0)**: each expanded board computes the best connected layout for your class and checked Build Goals using exactly the Daevanion points you already spent on that board (Common 1 pt, Rare 2 pts, Legend 3 pts, Unique core 4 pts, Start free). Red borders = remove, green borders = add. Roadmap guide cards can be collapsed by clicking their header.
- **Titles comparison**: collected titles vs. the collection target, plus your equipped Attack, Defense, and Etc titles with slot priority for your goal.
- **1-click in-app auto-updater (v1.2.0)**: the app checks GitHub for new releases when it opens and shows a gold **Update vX.Y.Z available — Update & Restart** banner. One click updates the app files in place and restarts it. The `.exe` and bundled runtime are never replaced, so Windows SmartScreen does not ask again. (Upgrading from v1.1.0 or older needs one last manual download.)
- **Persistent saved characters (v1.2.0)**: characters, checkmarks, and settings are saved in your Windows user folder (`%LOCALAPPDATA%\Aion2_MinMax_Studio\profiles`), so they survive updates, and the app automatically reopens the last character you viewed.
- **All Stigmas Maxed (Lv. 20) checkbox (v1.2.0)**: one click on the Skills & Stigmas tab marks every stigma as Lv. 20 and clears stigma leveling steps. It stays on across refreshes, NotMeter imports, and updates until a new Aion 2 stigma patch, when it asks you to re-confirm once.
- **Active checkboxes for skills, passives & stigmas (v1.2.1)**: PlayNC and NotMeter only export Skill/Stigma Preset 1. If you use Preset 2 or 3 for PvE/PvP, tick the **Active** checkbox on each skill, passive, and stigma you actually use on the Skills & Stigmas tab. Your picks are saved per character across refreshes, NotMeter imports, and updates, and the roadmap and exported guide use them. A small **Reset** link goes back to Preset 1.
- **Cleaner Daevanion boards (v1.2.2)**: the purple **Add next** highlights and list are removed. Expanded boards now show only Start, Keep, red Remove and green Add tiles, and the red/green respec updates automatically when you change Build Goals or import new data.
- **Dungeon Gear Only (F2P) (v1.3.0)**: a Build Goal checkbox that switches gear slots whose top pick is crafted Dragon Lord gear to the best real dungeon / drop item for that class, with dungeon source chips. Each switched tile shows a small **Crafted gear is long-term BiS** note and a **Switch to Crafted BiS** checkbox to put just that slot back on crafted priority. Saved per character and mirrored in the exported guide.
- **Manual skill level dropdowns (v1.3.0)**: each Active skill, Passive skill and Stigma row has a small level dropdown that starts at the auto-populated level and lets you set your real level. Saved per character; the section **Reset** link restores auto levels.
- **Cleaner Pursue First tile (v1.3.0)**: compact title, chips and one short next step.
- **100% local and read-only**: the app runs on your PC, saves characters only in your own user folder, and never touches the game client or anti-cheat.

## Files

The app is in [`aion-2-minmax-studio/`](aion-2-minmax-studio/). See its [README](aion-2-minmax-studio/README.md) for full details.

| Path | Purpose |
| --- | --- |
| `aion-2-minmax-studio/Aion2_MinMax_Studio.exe` | 1-click launcher (starts the bundled runtime with no console window) |
| `aion-2-minmax-studio/runtime/` | Bundled official Python 3.12 runtime, so nothing needs to be installed |
| `aion-2-minmax-studio/Launch_Aion2_MinMax.bat` | Plain-text alternative launcher (uses the bundled runtime) |
| `aion-2-minmax-studio/aion2_minmax.py` | The app (Python standard library only) |
| `aion-2-minmax-studio/ui/` | The app window interface, including the bundled Brotli decoder for NotMeter codes |
| `aion-2-minmax-studio/data/benchmarks.json` | Bundled per-class benchmarks, item catalog, and acquisition sources |
| `aion-2-minmax-studio/Build_Standalone_EXE.bat` | Optional PyInstaller build script |
