[![Download Aion 2 Min-Max Studio v1.4.0 for Windows](https://img.shields.io/badge/%E2%AC%87%EF%B8%8F_Download_Aion_2_Min--Max_Studio_v1.4.0-1--Click%2C_No_Install-2ea44f?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/UsefulRandomApps/aion-2-apps/releases/download/v1.4.0/Aion2_MinMax_Studio.zip)
[![Latest Release](https://img.shields.io/badge/Latest_Release-v1.4.0-0969da?style=for-the-badge&logo=github&logoColor=white)](https://github.com/UsefulRandomApps/aion-2-apps/releases/latest)

# [⬇️ Download Aion 2 Min-Max Studio v1.4.0 for Windows (1-Click, No Install)](https://github.com/UsefulRandomApps/aion-2-apps/releases/download/v1.4.0/Aion2_MinMax_Studio.zip)

> *Always grab the newest version anytime at [Releases → Latest](https://github.com/UsefulRandomApps/aion-2-apps/releases/latest/download/Aion2_MinMax_Studio.zip).*
>
> **Note:** v1.4.0 is a major new release with new rotation and skill optimizers. There may still be a few rough edges — if you spot a bug or unexpected recommendation, please open an issue on [GitHub Issues](https://github.com/UsefulRandomApps/aion-2-apps/issues).

## How to Run

1. **Click Download above.** It saves `Aion2_MinMax_Studio.zip` to your PC.
2. **Right-click the `.zip` → Extract All.** Pick a folder like your Desktop. Don't run the app from inside the zip.
3. **Double-click `Launch_Aion2_MinMax.bat`.** No Python install or setup needed — the official Python 3.12 runtime is bundled inside `runtime/`.

---

## What's New in v1.4.0

- **Rotations Tab (Current vs. Change):** Compare your imported hotbar and macro layout side-by-side against a simulated Change setup, with live DPS, Burst, Buff Uptime, and Tankiness deltas.
- **Held Multi-Chain Macro Simulator & Optimizer (`Find Optimal Setup`):** Simulates held LMB auto-attack weaving + multi-key macro chains, keeps 0-CD fillers at the bottom of the last macro key, and searches chain priority, macro sequence, and specialties across all 8 classes.
- **Skills & Abilities Current vs. Optimized View:** Ranks Active, Passive, and Stigma upgrades by modeled DPS & Tankiness gain per level with **Offensive / Balanced / Defensive** pathing and clickable specialization pills.
- **Cross-Skill Specialization Modeling:** Models cross-skill cooldown reductions, proc triggers, resets, and passive amplifiers (plus reset-on-kill in AoE/trash fights) and downweights MP-regen options unless your rotation actually hits an MP bottleneck.
- **Smart Macro vs. Manual Classification:** Keeps dashes/gap-closers, on-use limited blocks/shields/immunities, proc-reset skills (`Between Procs`), and stagger/exhaust-window-only skills on Manual keys while allowing high-uptime spec-boosted buffs/shields to stay in the macro.
- **`.exe`-Free Windows Package:** Launched via `Launch_Aion2_MinMax.bat` using the signed official Python runtime (removes the unsigned wrapper `.exe` that triggered Windows Defender false positives).

---

# Aion 2 Apps

Lightweight, 1-click local tools for **Aion 2**. Every Windows tool here runs locally with no servers or accounts required — unzip and double-click.

## Aion 2 Min-Max Studio

A small local Windows app that analyzes any Aion 2 Global character and builds a personal min-max roadmap: **what to pursue first, and where and how to get it**.

After the app opens, type a character name, pick the region, and click **Analyze**, or click **Import NotMeter Code (NMCHAR5.)** and paste a NotMeter share code.

## Core Features

- **All 8 Aion 2 classes:** Gladiator, Templar, Assassin, Ranger, Sorcerer, Spiritmaster, Cleric, and Chanter.
- **Live PlayNC lookup + NotMeter `NMCHAR` share-code import:** Pull a character from PlayNC's public armory data, or paste a NotMeter code (`NMCHAR1.` to `NMCHAR5.`) to include Soul Imprint %, Daevanion boards, QuickBar layout, and skill specializations.
- **Build Goal checkboxes:** Max DPS, Tankiness / Survivability, PvE Hard Mode, PvP, and Dungeon Gear Only (F2P) — any combination recalculates recommendations live.
- **Current vs. Optimal gear, stones, titles & expandable Daevanion boards:** Clear **Pursue First** callouts with **Where** and **How** to get each upgrade.
- **1-click in-app auto-updater:** Checks public GitHub releases automatically when opened and updates app files in place with one click.
- **Persistent saved characters:** Saved in `%LOCALAPPDATA%\Aion2_MinMax_Studio\profiles` so your characters and settings survive app updates.
