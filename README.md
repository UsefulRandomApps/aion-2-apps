# Aion 2 Apps

Lightweight, 1-click local tools for **Aion 2**. Every Windows tool here ships as a zip with its runtime bundled: unzip it and double-click. No Python install and no setup needed.

## Aion 2 Min-Max Studio

A small local Windows app that analyzes any Aion 2 Global character and builds a personal min-max roadmap: **what to pursue first, and where and how to get it**.

### [⬇ Download (1-Click Windows)](https://github.com/UsefulRandomApps/aion-2-apps/releases/latest)

## Quick Start

1. Download **`Aion2_MinMax_Studio.zip`** from the [latest release](https://github.com/UsefulRandomApps/aion-2-apps/releases/latest).
2. Right-click the zip, choose **Extract All...**, and pick a folder. Don't run the app from inside the zip.
3. Double-click **`Aion2_MinMax_Studio.exe`**, or **`Launch_Aion2_MinMax.bat`** if you prefer the plain-text launcher.
   - If Windows SmartScreen says "Windows protected your PC" (the launcher isn't code-signed), click **More info**, then **Run anyway**.
4. Type a character name, pick the region, and click **Analyze**, or click **Import NotMeter Code (NMCHAR5.)** and paste a NotMeter share code.

## Features

- **All 8 Aion 2 classes**: Gladiator, Templar, Assassin, Ranger, Sorcerer, Spiritmaster, Cleric, and Chanter. Each one is compared with the top players of its own class.
- **Live PlayNC lookup + NotMeter `NMCHAR` share-code import**: pull a character from PlayNC's public armory data, or paste a NotMeter code (`NMCHAR1.` to `NMCHAR5.`) to add exact Soul Imprint %, Daevanion nodes, and more.
- **Build Goal checkboxes**: Max DPS, Tankiness / Survivability, PvE Hard Mode, and PvP. Any combination re-ranks the roadmap and stat priorities.
- **Current vs. Optimal gear and stat-roll comparisons**: see what you have now next to the target, with the **Where** and **How** to get each upgrade.
- **Expandable Daevanion boards**: all 7 boards start as Current vs. Optimal cards, and you can click one to expand its node grid after a NotMeter import.
- **Titles comparison**: collected titles vs. the collection target, plus your equipped Attack, Defense, and Etc titles with slot priority for your goal.
- **100% local and read-only**: the app runs on your PC, saves characters only in its own `profiles` folder, and never touches the game client or anti-cheat.

## Source

The app source is in [`aion-2-minmax-studio/`](aion-2-minmax-studio/). See its [README](aion-2-minmax-studio/README.md) for full details.

| Path | Purpose |
| --- | --- |
| `aion-2-minmax-studio/aion2_minmax.py` | The app (Python standard library only) |
| `aion-2-minmax-studio/ui/` | The app window interface, including the bundled Brotli decoder for NotMeter codes |
| `aion-2-minmax-studio/data/benchmarks.json` | Bundled per-class benchmarks, item catalog, and acquisition sources |
| `aion-2-minmax-studio/Launch_Aion2_MinMax.bat` | Plain-text launcher (uses the bundled runtime from the release zip) |
| `aion-2-minmax-studio/Build_Standalone_EXE.bat` | Optional PyInstaller build script |

The bundled Python runtime and the launcher `.exe` are included in the release zip, not in this repository.
