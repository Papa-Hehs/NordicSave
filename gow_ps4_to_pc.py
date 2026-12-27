#!/usr/bin/env python3
"""
God of War (2018) PS4 -> PC save converter

Converts a DECRYPTED PS4 save (memory.dat) to a PC save (game.sav).
Needs Python 3.8 or newer and nothing else.

    python gow_ps4_to_pc.py                          use memory.dat next to this
                                                     file, or pick it in a window
    python gow_ps4_to_pc.py memory.dat [game.sav]    or drag both onto this file

The PS4 save can have any file name; memory.dat is just its original one.

PC_SAVE is any save your own PC game has made. It is optional but recommended:
your account details and settings are copied from it. Input files are only read.
"""
import argparse
import os
import re
import struct
import sys

VERSION = "1.1"
PS4_NAME, PC_NAME = "memory.dat", "game.sav"

# ---- File layout (the same on both platforms) ------------------------------
FILE_SIZE = 0x1FFFFE0
HEADER_SIZE = 0x40        # build number at 0x0C, account details at 0x1C-0x27
SLOTS_START = 0x1040      # 0x40-0x1040 holds the game settings
SLOT_SIZE = 0x1998C8
SLOT_COUNT = 20

# ---- Offsets inside a slot -------------------------------------------------
S_BUILD, S_TITLE, S_PLAYTIME = 0x0C, 0x10, 0x114
S_WORLD_LEN, S_FLAG = 0x11C, 0x128
S_WORLD = 0x30400
WORLD_MAX = SLOT_SIZE - S_WORLD

# ---- What differs between the platforms ------------------------------------
PC_BUILD = 0x48981E
PS4_SIGNATURE = bytes.fromhex("11b2d08d")
PC_SIGNATURE = bytes.fromhex("57d41ad3")
PS4_LEVEL_VERSION, PC_LEVEL_VERSION = 0x136, 0x135
PC_FLAG = 1               # meaning unknown: 7 in the PS4 saves seen, 1 on PC

# Level record: name[32], 00 01, u16 version, u16/u24 size, data, trailer
LEVEL_OVERHEAD = 170      # record length minus its size field
LAST_LEVEL_TO_POOLS = 0x22 + 72
# Pool entry, PS4: u32 slot, u16 index, u8 active, name[32], u8  x, 64 bytes
#             PC:  u32 slot, u32 index, u32 active, name[32], u32 x, 64 bytes
PS4_POOL_SIZE = 104
WORLD_FOOTER = 340        # unchanged data after the pool list

NAME = re.compile(rb"[A-Za-z][A-Za-z0-9_]*\0+")


class SaveError(Exception):
    pass


def u16(data, offset):
    return struct.unpack_from("<H", data, offset)[0]


def u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def slot_start(index):
    return SLOTS_START + index * SLOT_SIZE


def is_name(field):
    return len(field) == 32 and NAME.fullmatch(field) is not None


# ---- World data ------------------------------------------------------------
def is_level(world, at, version):
    return (at >= 0 and at + 0x28 <= len(world)
            and world[at + 0x20:at + 0x22] == b"\0\1"
            and u16(world, at + 0x22) == version
            and is_name(world[at:at + 32]))


def walk_levels(world, at, version):
    """Follow the chain of level records. Returns (offsets, start of pools)."""
    offsets = []
    while True:
        offsets.append(at)
        size = u16(world, at + 0x24)
        following = at + LEVEL_OVERHEAD + size
        if not is_level(world, following, version):
            # Never seen, but a record over 64 KB would need the third byte.
            big = size | world[at + 0x26] << 16
            if big != size:
                size, following = big, at + LEVEL_OVERHEAD + big
        if not is_level(world, following, version):
            return offsets, at + LAST_LEVEL_TO_POOLS + size
        at = following


def read_ps4_pools(world, start):
    """Return the pool entries, or None if this is not a valid pool list."""
    length = len(world) - WORLD_FOOTER - start
    if length <= 0 or length % PS4_POOL_SIZE:
        return None
    pools = [world[i:i + PS4_POOL_SIZE]
             for i in range(start, start + length, PS4_POOL_SIZE)]
    for index, pool in enumerate(pools):
        if u16(pool, 4) != index or not is_name(pool[7:39]):
            return None
    return pools


def convert_world(world):
    if world[:4] == PC_SIGNATURE:
        raise SaveError("already in PC format")
    if world[:4] != PS4_SIGNATURE:
        raise SaveError("unknown world signature %s (made by another game "
                        "version?)" % world[:4].hex())

    marker = b"\0\1" + struct.pack("<H", PS4_LEVEL_VERSION)
    found = world.find(marker)
    while found != -1:
        if is_level(world, found - 0x20, PS4_LEVEL_VERSION):
            break
        found = world.find(marker, found + 1)
    if found == -1:
        raise SaveError("no level records found")
    levels, pools_start = walk_levels(world, found - 0x20, PS4_LEVEL_VERSION)

    pools = read_ps4_pools(world, pools_start)
    if pools is None:
        raise SaveError("the enemy/character list has an unexpected layout")

    out = bytearray(world[:pools_start])
    out[:4] = PC_SIGNATURE
    for at in levels:
        struct.pack_into("<H", out, at + 0x22, PC_LEVEL_VERSION)
    for pool in pools:
        slot, index, active = struct.unpack_from("<IHB", pool)
        out += struct.pack("<III", slot, index, active)
        out += pool[7:39]
        out += struct.pack("<I", pool[39])
        out += pool[40:]
    out += world[-WORLD_FOOTER:]

    if len(out) != len(world) + 8 * len(pools):
        raise SaveError("internal check failed: wrong converted size")
    if len(out) > WORLD_MAX:
        raise SaveError("converted data does not fit in the slot")
    return bytes(out), len(levels), len(pools)


# ---- Whole file ------------------------------------------------------------
def check_file(data, label):
    if len(data) != FILE_SIZE:
        raise SaveError("%s is %s bytes, expected %s. Is it a decrypted God of "
                        "War (2018) save?" % (label, format(len(data), ","),
                                              format(FILE_SIZE, ",")))
    if (u32(data, 0x08), u32(data, 0x10), u32(data, 0x14),
            u32(data, 0x18)) != (4, 0xD0, SLOT_SIZE, FILE_SIZE):
        raise SaveError("%s has an unknown header. It may still be encrypted, "
                        "or be from a different game." % label)


def slot_world(data, index):
    """World data of a slot, or None if the slot is empty."""
    start = slot_start(index)
    length = u32(data, start + S_WORLD_LEN)
    if u32(data, start) == 0 or length == 0:
        return None
    if length > WORLD_MAX:
        raise SaveError("bad world data length")
    return data[start + S_WORLD:start + S_WORLD + length]


def describe(data, index):
    start = slot_start(index)
    title = data[start + S_TITLE:start + 0x110].split(b"\0")[0]
    minutes = u32(data, start + S_PLAYTIME) // 60
    return "%s [%dh%02dm]" % (title.decode("utf-8", "replace") or "(untitled)",
                              minutes // 60, minutes % 60)


def platform_of(data):
    """'ps4', 'pc', or None if there are no slots to tell from."""
    for index in range(SLOT_COUNT):
        start = slot_start(index)
        if len(data) == FILE_SIZE and u32(data, start):
            signature = data[start + S_WORLD:start + S_WORLD + 4]
            if signature == PS4_SIGNATURE:
                return "ps4"
            if signature == PC_SIGNATURE:
                return "pc"
    return None


def convert_save(ps4, pc=None, keep_flag=False, log=print):
    check_file(ps4, "The PS4 save")
    if platform_of(ps4) == "pc":
        raise SaveError("The PS4 save is already in PC format.")
    build = PC_BUILD
    out = bytearray(FILE_SIZE)
    if pc is None:
        out[:SLOTS_START] = ps4[:SLOTS_START]
    else:
        check_file(pc, "The PC save")
        if platform_of(pc) == "ps4":
            raise SaveError("The PC save you chose is a PS4 save.")
        build = u32(pc, 0x0C)
        out[:SLOTS_START] = pc[:SLOTS_START]
    struct.pack_into("<I", out, 0x0C, build)

    converted = failed = 0
    for index in range(SLOT_COUNT):
        try:
            world = slot_world(ps4, index)
            if world is None:
                continue
            new_world, levels, pools = convert_world(world)
        except SaveError as error:
            failed += 1
            log("  Slot %2d  SKIPPED  %s: %s"
                % (index, describe(ps4, index), error))
            continue
        start = slot_start(index)
        out[start:start + S_WORLD] = ps4[start:start + S_WORLD]
        struct.pack_into("<I", out, start + S_BUILD, build)
        struct.pack_into("<I", out, start + S_WORLD_LEN, len(new_world))
        if not keep_flag:
            struct.pack_into("<I", out, start + S_FLAG, PC_FLAG)
        at = start + S_WORLD
        out[at:at + len(new_world)] = new_world
        converted += 1
        log("  Slot %2d  OK       %s (%d levels, %d pools)"
            % (index, describe(ps4, index), levels, pools))
    if not converted:
        raise SaveError("No slots could be converted, so nothing was written.")
    return bytes(out), converted, failed


# ---- Command line ----------------------------------------------------------
def read(path):
    with open(path, "rb") as handle:
        return handle.read(FILE_SIZE + 1)


def find_beside_tool():
    """memory.dat and a PC game.sav sitting in the same folder as this tool."""
    folder = os.path.dirname(os.path.abspath(__file__))
    ps4, pc = os.path.join(folder, PS4_NAME), os.path.join(folder, PC_NAME)
    if not os.path.isfile(ps4):
        return None, None
    if not os.path.isfile(pc) or platform_of(read(pc)) == "ps4":
        pc = None
    return ps4, pc


def pick_files(ps4=None):
    """Ask for the PC save, and for the PS4 save unless it is already known."""
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        if not ps4:
            ps4 = filedialog.askopenfilename(
                title="Choose your DECRYPTED PS4 save (memory.dat)",
                filetypes=[("PS4 save", "*.dat *.sav"), ("All files", "*")])
        pc = ps4 and filedialog.askopenfilename(
            title="Choose your own PC game.sav (Cancel to skip)",
            filetypes=[("PC save", "*.sav"), ("All files", "*")])
        root.destroy()
    except Exception:  # no tkinter or no display
        if not ps4:
            ps4 = input("Decrypted PS4 save (memory.dat): ").strip().strip('"')
        pc = input("Your PC game.sav (Enter to skip): ").strip().strip('"')
    if not ps4:
        raise SaveError("No PS4 save chosen.")
    return ps4, pc or None


def run(args):
    ps4_path, pc_path = args.ps4_save, args.pc_save
    if ps4_path is None:
        ps4_path, pc_path = find_beside_tool()
        if pc_path is None:
            ps4_path, pc_path = pick_files(ps4_path)
    ps4 = read(ps4_path)
    pc = read(pc_path) if pc_path else None
    # Dragging two files gives no control over their order.
    if pc is not None and platform_of(pc) == "ps4" and platform_of(ps4) != "ps4":
        ps4_path, pc_path, ps4, pc = pc_path, ps4_path, pc, ps4

    output = args.output or os.path.join(
        os.path.dirname(os.path.abspath(ps4_path)), "converted", PC_NAME)
    for path in filter(None, (ps4_path, pc_path)):
        if os.path.exists(output) and os.path.samefile(path, output):
            raise SaveError("The output would replace an input file. "
                            "Choose another with -o.")
    if os.path.exists(output) and not args.overwrite:
        raise SaveError("%s already exists. Move it, or use --overwrite."
                        % output)

    print("PS4 save: %s" % ps4_path)
    print("PC save:  %s\n" % (pc_path or "none (PS4 settings will be kept)"))
    data, converted, failed = convert_save(ps4, pc, args.keep_flag)
    os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
    with open(output, "wb") as handle:
        handle.write(data)
    print("\nConverted %d slot(s), skipped %d.\nSaved to: %s"
          % (converted, failed, output))
    print("\nBack up your PC save and turn off Steam Cloud for the game, then "
          "copy this\nfile to: %USERPROFILE%\\Saved Games\\God of War\\"
          "<number>\\game.sav")


def main():
    parser = argparse.ArgumentParser(
        description="Convert a decrypted God of War (2018) PS4 save to PC.")
    parser.add_argument("ps4_save", nargs="?", help="decrypted PS4 save, normally memory.dat")
    parser.add_argument("pc_save", nargs="?",
                        help="a save made by your own PC game (recommended)")
    parser.add_argument("-o", "--output",
                        help="output file (default: converted/game.sav next to "
                             "the PS4 save)")
    parser.add_argument("--overwrite", action="store_true",
                        help="replace an existing output file")
    parser.add_argument("--keep-flag", action="store_true",
                        help="keep the PS4 value of the unknown slot setting")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    code = 0
    try:
        run(args)
    except (SaveError, OSError) as error:
        print("\nERROR: %s" % error)
        code = 1
    except (EOFError, KeyboardInterrupt):
        code = 1
    # Keep the window open when started by double-click or drag and drop.
    if os.name == "nt" and len(sys.argv) <= 3 and sys.stdin.isatty():
        input("\nPress Enter to close.")
    return code


if __name__ == "__main__":
    sys.exit(main())
