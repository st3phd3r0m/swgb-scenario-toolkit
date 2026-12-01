# SWGB Scenario Toolkit

A small graphical editor (Python + GTK 3) for **Star Wars: Galactic Battlegrounds Saga** scenarios
(`.sc2`, and the older `.scx` format). It changes settings that the game's editor makes tedious,
or even impossible, to change, without touching the rest of the file.

Designed for Linux (with the game running through Steam/Proton), with or without the Expanding Fronts expansion.

## Features

**Disabled units**
- one checkbox per unit and per player (8 players), plus an "All" column;
- search by name;
- names as they appear in the game (read from the `language*.dll` files), with the internal name alongside;
- up to 60 disabled units per player in `.sc2`, 30 in `.scx`.

**Players**
- number of players, faction name, Human or Computer;
- AI: choose a `.per` script from the `Game/AI` folder, copied into the scenario;
- civilization, color;
- starting resources (Food, Carbon, Nova, Ore), maximum population, starting tech level.

**Diplomacy**
- Ally / Neutral / Enemy grid between players;
- allied victory;
- quick team setup.

**Victory**
- Standard, Conquest, Time Limit, Score, or Custom (holocrons, exploration, conquest).

**Safety**
- on the first save, a `.bak` copy of the original file is created next to it;
- the output file is read back and checked before it replaces the old one;
- opening then saving without changing anything produces a byte-for-byte identical file.

## Installation

Dependencies (Debian, Ubuntu, Zorin, Mint…):

```sh
sudo apt install python3-gi gir1.2-gtk-3.0 python3-pefile
```

`pefile` is optional: without it, units are shown with their internal name
and civilizations are not named.

Then:

```sh
git clone https://github.com/<user>/swgb-scenario-toolkit.git
cd swgb-scenario-toolkit
python3 swgb_scenario_toolkit.py                 # or: python3 swgb_scenario_toolkit.py path/to/scenario.sc2
```

### Game location

The program reads the game data (`Data/genie_x2.dat`, `genie_x1.dat` or `GENIE.DAT`,
the `language*.dll` files and the `AI` folder) from the `Game` folder that contains the scenario.
So preferably open a scenario located in `…/STAR WARS - Galactic Battlegrounds Saga/Game/Scenario/`.

For a scenario stored elsewhere, the program falls back to the folder set by
`DEFAULT_SCENARIO_DIR` at the top of `swgb_scenario_toolkit.py`: adjust it to your installation.

The first launch takes a few seconds; the extracted data is then cached
in `~/.cache/swgb-scenario-toolkit`.

### Menu shortcut (optional)

Create `~/.local/share/applications/swgb-scenario-toolkit.desktop`:

```ini
[Desktop Entry]
Type=Application
Name=SWGB Scenario Toolkit
Comment=Players and disabled units for Star Wars Galactic Battlegrounds scenarios
Exec=python3 /path/to/swgb_scenario_toolkit.py %f
Icon=applications-games
Terminal=false
Categories=Game;Utility;
```

## Known limitations

- Disabled buildings and technologies are not supported.
- Victory conditions defined through triggers are not supported.
- Tech level labels, color order and the time limit unit follow
  the conventions of Age of Empires II, whose engine SWGB uses; not all of them have been verified in game.
- Windows is not easily supported: GTK requires a heavy installation there (MSYS2).

Keep a copy of your important scenarios: the `.bak` is only created on the first save.

## How it works

A scenario is an uncompressed header followed by a body compressed with raw *deflate*.
The program decompresses the body, locates the sections (players, resources, diplomacy,
disabled items…) using their separators, edits the values in place, then recompresses it.
Unit IDs come from the game's `genie*.dat` file rather than a hard-coded list,
which makes it possible to follow units from expansions and mods.

## Disclaimer

Independent project, not affiliated with Lucasfilm, LucasArts, Disney or Ensemble Studios.
No game files are included: you must own the game.
