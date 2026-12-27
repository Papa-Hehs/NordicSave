# NordicSave

**God of War (2018) Save Conversion Tool**

Converts God of War (2018) saves between PS4 and PC, in both directions. Converted saves work with Continue and Load, not just New Game+. It also has an optional cheat menu, which works with or without converting.

Windows users can download the EXE prebuilt with python 3 from the [releases](https://github.com/Papa-Hehs/God-of-War-Save-Convert/releases) tab.

## You need

- Python 3.8 or newer ([python.org](https://www.python.org/downloads/))
- A **decrypted** PS4 save, called `memory.dat`. This app does not decrypt or re-encrypt saves.
- A PC save, called `game.sav`, from `%USERPROFILE%\Saved Games\God of War\<number>\` OPTIONAL IF YOU'RE CONVERTING PS4 TO PC

| Direction | Save to convert | Your own save on the other platform |
|---|---|---|
| PS4 to PC | `memory.dat` | `game.sav` (recommended) |
| PC to PS4 | `game.sav` | `memory.dat` (required) |

Your account details and settings are kept from the second file.

## Use it

1. **Back up the save you're about to replace.** On PC, also turn off Steam Cloud for the game.
2. Double-click `NordicSave.py`.
3. Press **1** for PS4 to PC or **2** for PC to PS4, then Enter. (**3** edits a save without converting it. See [Cheats](#cheats).)
4. Choose your files. If `memory.dat` or `game.sav` are next to the app, it offers to use them. You can also drag both files onto the app before choosing.
5. When it asks **Add cheats?**, press Enter for no, or type **y**.
6. Use the new file:
   - **PS4 to PC:** copy `converted_for_PC/game.sav` over the `game.sav` in your God of War save folder.
   - **PC to PS4:** import `converted_for_PS4/memory.dat` with the program you used to decrypt your save.
7. Load it, make a new save, and reload that before relying on it.

The new file **replaces every slot** in the save you copy it over. Your original files are never changed. Any slot the app doesn't recognize is skipped, with the reason shown.

## Cheats

Say **y** to **Add cheats?** after converting, or choose **3** from the main menu to edit a PC or decrypted PS4 save directly. An edited save goes into the `edited` folder.

Pick one slot or all of them, then set an amount for any item, or max everything listed. It covers Hacksilver, XP, and 17 crafting resources and realm currencies.

- **Only items already listed in your save can be changed.** Early saves may show just Hacksilver and XP. Adding items you haven't found isn't supported yet.
- Some resource names are best guesses based on the game's internal names.
- Keep a clean backup. Having unlimited resources can spoil the game's balance.

## Without the menu

```
python NordicSave.py --to-pc memory.dat game.sav
python NordicSave.py --to-ps4 game.sav memory.dat
```

| Option | What it does |
|---|---|
| `-o FILE` | Choose the output file |
| `--overwrite` | Replace an existing output file |
| `--keep-flag` | Don't change one unknown slot setting |

## Tested so far

**Both directions are confirmed working in game** by me, with saves from PS4 build `0x51B17D`, Steam build `0x48981E`.

Version 1.1 also converts Stone Falls, Veithurgard and 100% completion saves, which 1.0 skipped. Those pass every layout check but haven't been confirmed in game yet.

**Cheats:** changing Hacksilver is confirmed working in game on PC. The other items use the same method but haven't been individually confirmed.

New Game+ and other game versions are untested. If a slot is skipped or crashes, please report the app's output, the area you were in, and your game version.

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

The blocks that appear to hold gear and quest progress are copied unchanged.

Unofficial tool, not affiliated with Sony or Santa Monica Studio. Use at your own risk. Not responsible if you brick your save or get banned.
