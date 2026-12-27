# God of War (2018) PS4 to PC save converter

Converts a **decrypted** PS4 save (`memory.dat`) to a PC save (`game.sav`), so the PC version can load it with Continue or Load, not just New Game+.

## You need

- Python 3.8 or newer ([python.org](https://www.python.org/downloads/))
- Your PS4 save, already decrypted. The original file is called `memory.dat`. A renamed copy works too. This tool does not decrypt saves.
- OPTIONAL but Recommended: any `game.sav` made by your own copy of the PC game. Your account details and settings are copied from it. Not needed but it's helpful

## Use it

1. **Back up your PC save**, and turn off Steam Cloud for the game.
2. Put `memory.dat` and a copy of your PC `game.sav` in the same folder as `gow_ps4_to_pc.py`, then double-click the tool. If it can't find a file there, it asks you to choose it. You can also drag both files onto it, or run:

   ```
   python gow_ps4_to_pc.py memory.dat game.sav
   ```

3. Copy the new `converted/game.sav` to `%USERPROFILE%\Saved Games\God of War\<number>\game.sav`.
4. Load it, play past a checkpoint, make a new save, and reload that before relying on it.

The tool never changes your original files. It skips any slot it doesn't recognize and tells you why.

| Option | What it does |
|---|---|
| `-o FILE` | Choose the output file |
| `--overwrite` | Replace an existing output file |
| `--keep-flag` | Keep the PS4 value of one unknown slot setting (see below). Try this if a converted save won't load. |

## Tested so far

Developed from my personal PS4 saves (build `0x51B17D`, 11 slots, all in The River Pass) and compared with PC saves from build `0x48981E`. Later areas, New Game+ and other game versions are untested. If a slot is skipped or crashes, please report the tool's output, the area you were in and your game version.

## What it changes

| Data | PS4 | PC |
|---|---|---|
| World data signature | `11 B2 D0 8D` | `57 D4 1A D3` |
| Level record version | `0x136` | `0x135` |
| Enemy/character pool entry | 104 bytes | 112 bytes |
| Pool index | `u16` | `u32` |
| Pool active flag | `u8` | `u32` |
| Pool field after the name | `u8` | `u32` |
| Build number (header and slots) | `0x51B17D` | `0x48981E` |
| Unknown slot setting at `+0x128` | `7` | `1` |

The pool entry size is the likely cause of the crash: the PC game reads the PS4 list out of alignment. The blocks that appear to hold gear and quest progress are copied unchanged.

Unofficial fan tool, not affiliated with Sony or Santa Monica Studio. Use at your own risk.
