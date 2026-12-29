# NordicSave

**God of War Save Conversion Tool, for God of War (2018) and God of War Ragnarök (experimental).**

Converts God of War saves between PS4 and PC, in both directions. The app asks which game you're using first. The sections below are for the 2018 game, and [Ragnarök](#ragnarök-experimental) has its own.

For the 2018 game, converted saves work with Continue and Load, not just New Game+. It also has an optional cheat menu, which works with or without converting.

**[Download the latest release](https://github.com/Papa-Hehs/God-of-War-Save-Convert/releases).** It includes EXEs for Windows that don't need Python.

## You need

- Python 3.8 or newer ([python.org](https://www.python.org/downloads/)), only if you're running the `.py` files instead of an EXE
- A **decrypted** PS4 save, called `memory.dat`. This app does not decrypt or re-encrypt saves.
- A PC save, called `game.sav`, from `%USERPROFILE%\Saved Games\God of War\<number>\`. This is **optional but recommended** if you're converting PS4 to PC.

| Direction | Save to convert | Your own save on the other platform |
|---|---|---|
| PS4 to PC | `memory.dat` | `game.sav` (recommended) |
| PC to PS4 | `game.sav` | `memory.dat` (required) |

Your account details and settings are kept from the second file.

## Use the window version

1. **Back up the save you're about to replace.** On PC, also turn off Steam Cloud for the game.
2. Open `NordicSave_GUI.exe`, or `NordicSave_GUI.py` with `NordicSave.py` and `NordicSave_Ragnarok.py` in the same folder.
3. Choose your game, then **PS4 to PC**, **PC to PS4** or **Edit a save**.
4. Drop your files into the boxes, or choose them. **Use my live PC save** finds the PC game's current save for you.
5. Make any changes you want, or leave them alone, then press **Convert** or **Save changes**.
6. Press **Open folder** and use the new file as shown at the bottom of the window.

Each new file goes into its own dated folder in `Documents\NordicSave`. The window opens in Microsoft Edge or Chrome, or your normal browser if it finds neither. Everything stays on your computer.

## Use the menu version

1. **Back up the save you're about to replace.** On PC, also turn off Steam Cloud for the game.
2. Open `NordicSave.exe`, or `NordicSave.py` with `NordicSave_Ragnarok.py` in the same folder.
3. Press **1** for God of War (2018), then **1** for PS4 to PC or **2** for PC to PS4, then Enter. (**3** edits a save without converting it. See [Cheats](#cheats).)
4. Choose your files. If `memory.dat` or `game.sav` are next to the app, it offers to use them. You can also drag both files onto the app before choosing.
5. When it asks **Add cheats?**, press Enter for no, or type **y**.
6. Use the new file:
   - **PS4 to PC:** copy `converted_for_PC/game.sav` over the `game.sav` in your God of War save folder.
   - **PC to PS4:** import `converted_for_PS4/memory.dat` with the program you used to decrypt your save.
7. Load it, make a new save, and reload that before relying on it.

The new file **replaces every slot** in the save you copy it over. Your original files are never changed. Any slot the app doesn't recognize is skipped, with the reason shown.

## Cheats

In the window version, cheats are under **Changes**. In the menu version, type **y** at **Add cheats?** after converting, then press Enter, or choose **3** from the main menu to edit a PC or decrypted PS4 save directly. An edited save goes into the `edited` folder.

Pick one slot or all of them, then set an amount for any item, or max everything listed. It covers Hacksilver, XP, and 37 crafting resources and realm currencies.

- **26 of those resources can be added** to a save that hasn't found them yet. They're marked **Not found yet**. The rest can only be changed once your save has them. Armor, weapons and skills can't be added.
- **Difficulty can be changed**, including to and from Give Me God of War, which the game itself doesn't allow.
- The game limits some resources: Chaos Flame stops at 4, Frozen Flame and Dragon Tear at 5, and Ivaldi's Rusted Armor at 9.
- Keep a clean backup of your save.

## Ragnarök (experimental)

**Converted Ragnarök saves haven't been loaded in game yet.** Keep a backup of every save, and please report what happens.

Ragnarök keeps each save in its own file, called `GOWRSAVE` and a number, so you can convert as many as you like at once.

1. Back up your saves on both platforms. On PC, also turn off Steam Cloud for the game.
2. Get your PS4 saves ready: load each one in the **fully updated** PS4 game, save again, then decrypt it. Saves from older game versions are skipped.
3. Open NordicSave, choose **God of War Ragnarök**, then **PS4 to PC** or **PC to PS4**.
4. Choose your saves, or a folder with saves in it, and convert.
5. Use the new files. A save with the same number gets replaced.
   - **PS4 to PC:** copy them to `%USERPROFILE%\Saved Games\God of War Ragnarök\<number>\`.
   - **PC to PS4:** import each one into the save with the same number, using the program you decrypted it with.

Not supported yet: Valhalla saves, PS5 saves, and cheats. `userpreferences` holds your settings and isn't converted.

## Without the menu

```
python NordicSave.py --to-pc memory.dat game.sav
python NordicSave.py --to-ps4 game.sav memory.dat
python NordicSave.py --ragnarok --to-pc GOWRSAVE10
python NordicSave.py --ragnarok --to-ps4 "folder of saves"
```

| Option | What it does |
|---|---|
| `--ragnarok` | The saves are from Ragnarök. Give any number of files or folders |
| `-o FILE` | Choose the output file, or the output folder for Ragnarök |
| `--overwrite` | Replace an existing output file |
| `--keep-flag` | Don't change one unknown slot setting |

## Tested so far

**Both directions are confirmed working in game** by me, with saves from PS4 build `0x51B17D`, Steam build `0x48981E`.

**Cheats:** changing Hacksilver and XP, adding resources, and changing difficulty are confirmed working in game on PC.

**Conversion checks:** 1.2 converts all 1,006 save slots it was checked against, from the first troll to 100% completion, including GMGOW saves and an older PS4 game version (build `0x375F70`) that 1.1 skipped. Most of those haven't been loaded in game yet.

**Ragnarök:** 55 saves (50 from PC build `0x5D7318`, 5 from PS4 build `0x630DC4`) convert in both directions with no save data lost. Nothing has been tested in game yet.

New Game+ and other game versions are untested. If a slot is skipped or crashes, please report the app's output, the area you were in, and your game version (PS4 or Steam, APP VERSION ID).

## What it changes (2018)

| Data | PS4 | PC |
|---|---|---|
| World data signature | `11 B2 D0 8D` | `57 D4 1A D3` |
| Level record version | `0x136`, or `0x135` in older game versions | `0x135` |
| Enemy/character pool entry | 104 bytes | 112 bytes |
| Pool index | `u16` | `u32` |
| Pool active flag | `u8` | `u32` |
| Pool field after the name | `u8` | `u32` |
| Build number (header and slots) | `0x51B17D` | `0x48981E` |
| Unknown slot setting at `+0x128` | `7` | `1` |

The blocks that appear to hold gear and quest progress are copied unchanged.

Unofficial tool, not affiliated with Sony or Santa Monica Studio. Use at your own risk. Not responsible if you brick your save or get banned.
