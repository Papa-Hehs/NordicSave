#!/usr/bin/env python3
"""
GoW_Save_Converter: God of War (2018) saves, PS4 <-> PC, with a cheat menu

Double-click it and follow the menu, or drag your save files onto it.
Needs Python 3.8 or newer and nothing else. PS4 saves must already be decrypted.

Without the menu:
    python GoW_Save_Converter.py --to-pc  memory.dat [game.sav]
    python GoW_Save_Converter.py --to-ps4 game.sav memory.dat

Your original files are only ever read.
"""
import argparse
import os
import re
import struct
import sys
from collections import namedtuple

VERSION = "2.1 beta"

# ---- What differs between the platforms ------------------------------------
# Pool entry: slot, index, active, name[32], unknown, 64 unchanged bytes.
Platform = namedtuple(
    "Platform", "name filename signature level_version pool flag folder")
PS4 = Platform("PS4", "memory.dat", bytes.fromhex("11b2d08d"), 0x136,
               struct.Struct("<IHB32sB64s"), 7, "converted_for_PS4")
PC = Platform("PC", "game.sav", bytes.fromhex("57d41ad3"), 0x135,
              struct.Struct("<III32sI64s"), 1, "converted_for_PC")
PC_BUILD = 0x48981E       # used when no PC save is given

# ---- File layout (the same on both) ----------------------------------------
FILE_SIZE = 0x1FFFFE0
F_BUILD = 0x0C
SLOTS_START = 0x1040      # before this: file header, then game settings
SLOT_SIZE = 0x1998C8
SLOT_COUNT = 20

# ---- Offsets inside a slot -------------------------------------------------
S_BUILD, S_TITLE, S_TITLE_END, S_PLAYTIME = 0x0C, 0x10, 0x110, 0x114
S_WORLD_LEN, S_FLAG = 0x11C, 0x128          # the flag's meaning is unknown
S_BLOCKS = ((0x120, 0x400, 0x10400),        # gear and quest progress:
            (0x124, 0x10400, 0x30400))      # (length offset, start, end)
S_WORLD = 0x30400
WORLD_MAX = SLOT_SIZE - S_WORLD

# ---- Offsets inside the world data -----------------------------------------
# Level record: name[32], 00 01, u16 version, u16 size, data, trailer[136]
# A level with nothing saved yet is just: name[32], trailer[136]
LEVEL_TRAILER = 136
LAST_LEVEL_TO_POOLS = 72  # the last level has a shorter trailer
WORLD_FOOTER = 340        # unchanged data after the pool list
# A name ends at its first zero byte. Old text can be left over after that.
NAME = re.compile(rb"[A-Za-z][A-Za-z0-9_]*\0[\s\S]*")


class SaveError(Exception):
    """A problem to show to the user."""


class Cancelled(Exception):
    """The user backed out."""


def u16(data, offset):
    return struct.unpack_from("<H", data, offset)[0]


def u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def put32(data, offset, value):
    struct.pack_into("<I", data, offset, value)


# ---- World data ------------------------------------------------------------
def has_name(world, at):
    return (at >= 0 and at + 0x28 <= len(world)
            and NAME.fullmatch(world[at:at + 0x20]) is not None)


def is_level(world, at, version):
    return (has_name(world, at) and world[at + 0x20:at + 0x22] == b"\0\1"
            and u16(world, at + 0x22) == version)


def find_levels(world, version):
    """Return (offset of every level with saved data, start of the pools)."""
    marker = b"\0\1" + struct.pack("<H", version)
    at = world.find(marker)
    while at != -1 and not is_level(world, at - 0x20, version):
        at = world.find(marker, at + 1)
    if at == -1:
        raise SaveError("no level records found")
    at -= 0x20

    levels = []
    while True:
        if is_level(world, at, version):
            levels.append(at)
            size = u16(world, at + 0x24)
            end = at + 0x22 + size
            if not has_name(world, end + LEVEL_TRAILER):
                # Never seen, but a record over 64 KB would need a third byte.
                big = at + 0x22 + (size | world[at + 0x26] << 16)
                if has_name(world, big + LEVEL_TRAILER):
                    end = big
        else:
            end = at + 0x20
        if not has_name(world, end + LEVEL_TRAILER):
            return levels, end + LAST_LEVEL_TO_POOLS
        at = end + LEVEL_TRAILER


def convert_world(world, source, target):
    if world[:4] == target.signature:
        raise SaveError("already in %s format" % target.name)
    if world[:4] != source.signature:
        raise SaveError("unknown world signature %s (made by another game "
                        "version?)" % world[:4].hex())
    levels, pools_start = find_levels(world, source.level_version)
    pools_end = len(world) - WORLD_FOOTER
    count, extra = divmod(pools_end - pools_start, source.pool.size)
    if count < 1 or extra:
        raise SaveError("the enemy/character list has an unexpected layout")

    out = bytearray(world[:pools_start])
    out[:4] = target.signature
    for at in levels:
        struct.pack_into("<H", out, at + 0x22, target.level_version)
    entries = source.pool.iter_unpack(world[pools_start:pools_end])
    for number, entry in enumerate(entries):
        if entry[1] != number or not NAME.fullmatch(entry[3]):
            raise SaveError("the enemy/character list has an unexpected layout")
        try:
            out += target.pool.pack(*entry)
        except struct.error:
            raise SaveError("a value does not fit the %s format" % target.name)
    out += world[pools_end:]
    if len(out) > WORLD_MAX:
        raise SaveError("the converted data does not fit in the slot")
    return bytes(out), len(levels), count


# ---- Whole file ------------------------------------------------------------
def slot_start(index):
    return SLOTS_START + index * SLOT_SIZE


def platform_of(data):
    """PS4, PC, or None if there are no save slots to tell from."""
    if len(data) == FILE_SIZE:
        for start in map(slot_start, range(SLOT_COUNT)):
            for platform in (PS4, PC):
                if (u32(data, start) and data[start + S_WORLD:][:4]
                        == platform.signature):
                    return platform
    return None


def check_file(data, platform):
    label = "The %s save" % platform.name
    if len(data) != FILE_SIZE:
        raise SaveError("%s is the wrong size. A decrypted God of War (2018) "
                        "save is exactly %s bytes."
                        % (label, format(FILE_SIZE, ",")))
    if (u32(data, 0x08), u32(data, 0x10), u32(data, 0x14),
            u32(data, 0x18)) != (4, 0xD0, SLOT_SIZE, FILE_SIZE):
        raise SaveError("%s has an unknown header. It may still be encrypted, "
                        "or be from a different game." % label)
    actual = platform_of(data)
    if actual not in (None, platform):
        raise SaveError("%s you chose is actually a %s save."
                        % (label, actual.name))
    return actual


def describe(data, start):
    title = data[start + S_TITLE:start + S_TITLE_END].split(b"\0")[0]
    minutes = u32(data, start + S_PLAYTIME) // 60
    return "%s [%dh%02dm]" % (title.decode("utf-8", "replace") or "(untitled)",
                              minutes // 60, minutes % 60)


def convert_slot(data, start, source, target, build, keep_flag):
    length = u32(data, start + S_WORLD_LEN)
    if length > WORLD_MAX:
        raise SaveError("bad world data length")
    world, levels, pools = convert_world(
        data[start + S_WORLD:start + S_WORLD + length], source, target)

    slot = bytearray(SLOT_SIZE)
    slot[:S_WORLD] = data[start:start + S_WORLD]
    if source is PC:
        # The PC game leaves old memory after each block. Do not pass it on.
        for length_at, begin, end in S_BLOCKS:
            used = begin + u32(slot, length_at)
            if used > end:
                raise SaveError("bad progress data length")
            slot[used:end] = bytes(end - used)
    slot[S_WORLD:S_WORLD + len(world)] = world
    put32(slot, S_BUILD, build)
    put32(slot, S_WORLD_LEN, len(world))
    if not keep_flag:
        put32(slot, S_FLAG, target.flag)
    return slot, levels, pools


def convert_save(data, own, source, target, keep_flag=False, log=print):
    """Convert `data`. `own` is the player's save on the target platform: its
    account details and settings are kept. It is optional when going to PC."""
    if check_file(data, source) is None:
        raise SaveError("The %s save has no save slots in it." % source.name)
    if own is not None:
        check_file(own, target)
        build = u32(own, F_BUILD)
    elif target is PC:
        build = PC_BUILD
    else:
        raise SaveError("A decrypted memory.dat from your own console is "
                        "needed too.")

    out = bytearray(FILE_SIZE)
    out[:SLOTS_START] = (data if own is None else own)[:SLOTS_START]
    put32(out, F_BUILD, build)
    converted = skipped = 0
    for index in range(SLOT_COUNT):
        start = slot_start(index)
        if not u32(data, start) or not u32(data, start + S_WORLD_LEN):
            continue
        try:
            slot, levels, pools = convert_slot(data, start, source, target,
                                               build, keep_flag)
        except SaveError as error:
            skipped += 1
            log("  Slot %2d  SKIPPED  %s: %s"
                % (index, describe(data, start), error))
            continue
        out[start:start + SLOT_SIZE] = slot
        converted += 1
        log("  Slot %2d  OK       %s (%d levels, %d pools)"
            % (index, describe(data, start), levels, pools))
    if not converted:
        raise SaveError("No slots could be converted, so nothing was written.")
    return bytes(out), converted, skipped


# ---- Cheats ----------------------------------------------------------------
# The game stores a hash of each item's internal name, never the name itself.
# Items are only listed once the player has found them, and only amounts of
# listed items are changed here. Adding new items is not supported.
CHEATS = (  # internal name, name to show, "max" amount
    ("HACKSILVER", "Hacksilver", 999999),
    ("ECONOMYXP", "XP", 999999),
    ("NIFLHEIMCURRENCY", "Niflheim currency (Mist Echoes)", 999999),
    ("ASGARDIANSTEEL", "Asgardian Steel", 999),
    ("PERFECTASGARDIANSTEEL", "Perfect Asgardian Steel", 999),
    ("PUREREALMESSENCE", "Pure Realm Essence", 999),
    ("ETERNALFROST", "Eternal Frost", 999),
    ("LEIPTRALLOY", "Leiptr Alloy", 999),
    ("DRAGONSCALE", "Dragon scale", 999),
    ("RUNEDUST", "Rune dust", 999),
    ("GOLEMLOOT", "Ancient (golem) loot", 999),
    ("TRAVELERLOOT", "Traveler loot", 999),
    ("COMMONMUSPELHEIMLOOT01", "Muspelheim loot, common", 999),
    ("RAREMUSPELHEIMLOOT01", "Muspelheim loot, rare 1", 999),
    ("RAREMUSPELHEIMLOOT02", "Muspelheim loot, rare 2", 999),
    ("RAREMUSPELHEIMLOOT03", "Muspelheim loot, rare 3", 999),
    ("NIFLHEIMRARELOOTB", "Niflheim loot, rare B", 999),
    ("NIFLHEIMRARELOOTC", "Niflheim loot, rare C", 999),
    ("NIFLHEIMRARELOOTD", "Niflheim loot, rare D", 999),
)
HIGHEST_AMOUNT = 9999999
INVENTORY_LEN, INVENTORY = S_BLOCKS[1][0], S_BLOCKS[1][1]
INVENTORY_MARK = bytes.fromhex("c6954800")


def name_hash(name):
    value = 0
    for byte in name.upper().encode("ascii"):
        value = (value + byte) & 0xFFFFFFFFFFFFFFFF
        value = (value + (value << 10)) & 0xFFFFFFFFFFFFFFFF
        value ^= value >> 6
    return struct.pack("<Q", value)


def used_slots(data):
    return [index for index in range(SLOT_COUNT)
            if u32(data, slot_start(index))
            and u32(data, slot_start(index) + S_WORLD_LEN)]


def find_amounts(data, index):
    """Return {item hash: file offset of its amount} for a slot."""
    begin = slot_start(index) + INVENTORY
    length = u32(data, slot_start(index) + INVENTORY_LEN)
    count = u32(data, begin + 0x11)
    if (data[begin + 0x0C:begin + 0x10] != INVENTORY_MARK
            or 0x1D + 16 * count > length
            or length > S_BLOCKS[1][2] - INVENTORY):
        raise SaveError("Slot %d has an unexpected inventory layout." % index)
    amounts = {}
    for item in range(begin + 0x1D, begin + 0x1D + 16 * count, 16):
        amounts[bytes(data[item:item + 8])] = item + 8
    if len(amounts) != count or name_hash("HACKSILVER") not in amounts:
        raise SaveError("Slot %d has an unexpected inventory layout." % index)
    return amounts


def set_amount(data, slots, name, amount):
    """Set an item in every given slot that has it. Returns how many did."""
    changed = 0
    for index in slots:
        offset = find_amounts(data, index).get(name_hash(name))
        if offset is not None:
            put32(data, offset, amount)
            changed += 1
    return changed


def choose_slots(data):
    slots = used_slots(data)
    print("\nWhich save?\n")
    for index in slots:
        print("  %2d. %s" % (index, describe(data, slot_start(index))))
    print("   A. All of them\n")
    while True:
        choice = input("Slot number or A: ").strip().lower()
        if choice == "a":
            return slots
        if choice.isdigit() and int(choice) in slots:
            return [int(choice)]
        print("Please type a slot number from the list, or A.")


def cheat_menu(data):
    """Let the user change amounts in `data`. Returns True if any changed."""
    slots = choose_slots(data)
    changed = False
    while True:
        rows = []
        for name, label, most in CHEATS:
            found = [find_amounts(data, index).get(name_hash(name))
                     for index in slots]
            values = sorted({u32(data, at) for at in found if at is not None})
            if values:
                rows.append((name, label, most, values))
        print("\n---------------- Cheats ----------------\n")
        for number, (_, label, _, values) in enumerate(rows, 1):
            amount = format(values[0], ",")
            if len(values) > 1:
                amount += " to " + format(values[-1], ",")
            print("  %2d. %-34s %s" % (number, label, amount))
        print("\n   M. Max everything listed")
        print("   D. Done\n")
        choice = input("Choose: ").strip().lower()
        if choice == "d":
            return changed
        if choice == "m":
            for name, _, most, values in rows:
                # Never lower something that is already above our maximum.
                for index in slots:
                    at = find_amounts(data, index).get(name_hash(name))
                    if at is not None and u32(data, at) < most:
                        put32(data, at, most)
                        changed = True
            continue
        if not choice.isdigit() or not 1 <= int(choice) <= len(rows):
            print("Please type a number from the list, M or D.")
            continue
        name, label, most, _ = rows[int(choice) - 1]
        text = input("%s: new amount, or M for %s: "
                     % (label, format(most, ","))).strip().lower()
        text = text.replace(",", "")
        amount = most if text == "m" else int(text) if text.isdigit() else -1
        if not 0 <= amount <= HIGHEST_AMOUNT:
            print("Not changed. Use a number from 0 to %s."
                  % format(HIGHEST_AMOUNT, ","))
            continue
        set_amount(data, slots, name, amount)
        changed = True


# ---- Choosing files --------------------------------------------------------
def read(path):
    with open(path, "rb") as handle:
        return handle.read(FILE_SIZE + 1)


def ask_yes(question, default):
    answer = input("%s [%s] " % (question, "Y/n" if default else "y/N"))
    return answer.strip().lower()[:1] == "y" if answer.strip() else default


def browse(title, platform):
    """Open a file window, or ask for a path if there is no window system."""
    options = {}
    pc_saves = os.path.join(os.path.expanduser("~"), "Saved Games",
                            "God of War")
    if platform is PC and os.path.isdir(pc_saves):
        options["initialdir"] = pc_saves
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
    except Exception:
        return input("%s: " % title).strip().strip('"')
    try:
        root.withdraw()
        root.attributes("-topmost", True)   # do not open behind the console
        return filedialog.askopenfilename(
            parent=root, title=title,
            filetypes=[("God of War saves", "*.dat *.sav"),
                       ("All files", "*")], **options)
    finally:
        root.destroy()


def choose(platform, title, interactive):
    """Offer the file next to this app, otherwise browse for one."""
    beside = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          platform.filename)
    if interactive and os.path.isfile(beside):
        if ask_yes("Found %s next to this app. Use it?" % platform.filename,
                   True):
            return beside
    print(title)
    return browse(title, platform)


def sort_files(paths, source, target):
    """Work out which file is which, whatever order they were given in."""
    if len(paths) == 2:
        first, second = (platform_of(read(path)) for path in paths)
        if (first is target and second is not target
                or second is source and first is not source):
            paths = paths[::-1]
        return paths[0], paths[1]
    if len(paths) == 1:
        if platform_of(read(paths[0])) is target:
            return None, paths[0]
        return paths[0], None
    return None, None


# ---- Running a conversion --------------------------------------------------
def choose_output(args, inputs, folder, filename, interactive):
    output = args.output or os.path.join(
        os.path.dirname(os.path.abspath(inputs[0])), folder, filename)
    if os.path.exists(output):
        if any(os.path.samefile(path, output) for path in inputs if path):
            raise SaveError("The output would replace one of the files you "
                            "chose, so nothing was written.")
        if not args.overwrite:
            if not interactive:
                raise SaveError("%s already exists. Move it, or use "
                                "--overwrite." % output)
            print("\nThere is already a save here:\n  %s" % output)
            if not ask_yes("Replace it?", False):
                raise Cancelled
    return output


def write(output, data):
    os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
    with open(output, "wb") as handle:
        handle.write(data)


def run_edit(args):
    """Change amounts in a save without converting it."""
    path = args.files[0] if len(args.files) == 1 else None
    if not path:
        print("Choose the save to edit (game.sav, or a decrypted memory.dat)")
        path = browse("Choose the save to edit", PC)
    if not path:
        raise Cancelled
    data = bytearray(read(path))
    platform = platform_of(data)
    if platform is None:
        raise SaveError("This isn't a decrypted God of War (2018) save, or it "
                        "has no save slots in it.")
    check_file(data, platform)
    print("\nEditing: %s (%s save)" % (path, platform.name))
    if not cheat_menu(data):
        raise Cancelled
    output = choose_output(args, (path,), "edited", platform.filename, True)
    write(output, data)
    print("\nSaved to: %s\n" % output)
    print("Back up your current save before you replace it with this one.")


def run(source, target, args, interactive):
    source_path, own_path = sort_files(args.files, source, target)
    if not source_path:
        source_path = choose(
            source, "Choose the %s save to convert (%s%s)"
            % (source.name, "decrypted " if source is PS4 else "",
               source.filename), interactive)
        if not source_path:
            raise Cancelled
    if not own_path:
        own_path = choose(
            target, "Choose your own %s save (%s)"
            % (target.name, "decrypted memory.dat" if target is PS4
               else "game.sav, Cancel to skip"), interactive)
        if not own_path and target is PS4:
            raise Cancelled

    output = choose_output(args, (source_path, own_path), target.folder,
                           target.filename, interactive)
    print("\nConverting:    %s" % source_path)
    print("Settings from: %s\n" % (own_path or source_path))
    data, converted, skipped = convert_save(
        read(source_path), read(own_path) if own_path else None,
        source, target, args.keep_flag)
    if interactive:
        print("\nConverted %d slot(s), skipped %d.\n" % (converted, skipped))
        if ask_yes("Add cheats?", False):
            data = bytearray(data)
            cheat_menu(data)
    write(output, data)

    print("\nConverted %d slot(s), skipped %d." % (converted, skipped))
    print("Saved to: %s\n" % output)
    if target is PC:
        print("Next: back up your PC save, turn off Steam Cloud for the game, "
              "then copy\nthat file to: %USERPROFILE%\\Saved Games\\God of War"
              "\\<number>\\game.sav")
    else:
        print("Next: back up your console save, then import that file with "
              "the program you\nused to decrypt it. It replaces every slot in "
              "your console save.")


def attempt(action, *details):
    try:
        action(*details)
        return 0
    except Cancelled:
        print("\nCancelled. Nothing was written.")
    except (SaveError, OSError) as error:
        print("\nERROR: %s" % error)
    return 1


def menu(args):
    while True:
        print("\n========================================")
        print("  GoW_Save_Converter %s" % VERSION)
        print("  God of War (2018)")
        print("========================================\n")
        print("What would you like to do?\n")
        print("  1. PS4 to PC")
        print("  2. PC to PS4")
        print("  3. Edit a save without converting it (cheats)")
        print("  Q. Quit\n")
        choice = input("Press 1, 2, 3 or Q, then Enter: ").strip().lower()
        if choice == "q":
            return
        if choice not in ("1", "2", "3"):
            print("\nPlease type 1, 2, 3 or Q.")
            continue
        print()
        if choice == "1":
            attempt(run, PS4, PC, args, True)
        elif choice == "2":
            attempt(run, PC, PS4, args, True)
        else:
            attempt(run_edit, args)
        args.files = []     # dragged files are only for the first conversion
        input("\nPress Enter to go back to the menu.")


def main():
    parser = argparse.ArgumentParser(
        description="Convert God of War (2018) saves between PS4 and PC. "
                    "Run it without options for a menu.")
    parser.add_argument("files", nargs="*",
                        help="the save to convert and your own save on the "
                             "other platform, in either order")
    direction = parser.add_mutually_exclusive_group()
    direction.add_argument("--to-pc", action="store_true",
                           help="convert PS4 to PC without the menu")
    direction.add_argument("--to-ps4", action="store_true",
                           help="convert PC to PS4 without the menu")
    parser.add_argument("-o", "--output", help="choose the output file")
    parser.add_argument("--overwrite", action="store_true",
                        help="replace an existing output file")
    parser.add_argument("--keep-flag", action="store_true",
                        help="do not change the one unknown slot setting")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    if len(args.files) > 2:
        parser.error("give at most two files")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        if args.to_pc:
            return attempt(run, PS4, PC, args, False)
        if args.to_ps4:
            return attempt(run, PC, PS4, args, False)
        menu(args)
    except (EOFError, KeyboardInterrupt):
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
