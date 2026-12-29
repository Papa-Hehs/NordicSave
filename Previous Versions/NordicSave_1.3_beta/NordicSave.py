#!/usr/bin/env python3
"""
NordicSave: God of War saves, PS4 <-> PC
God of War (2018), with a cheat menu, and God of War Ragnarök (experimental)

Double-click it and follow the menu, or drag your save files onto it.
Needs Python 3.8 or newer and nothing else. PS4 saves must already be decrypted.

Without the menu:
    python NordicSave.py --to-pc  memory.dat [game.sav]
    python NordicSave.py --to-ps4 game.sav memory.dat
    python NordicSave.py --ragnarok --to-pc  GOWRSAVE10 [more saves or folders]
    python NordicSave.py --ragnarok --to-ps4 GOWRSAVE10 [more saves or folders]

Keep NordicSave_Ragnarok.py next to this file. Your original files are only ever read.
"""
import argparse
import os
import re
import struct
import sys
from collections import namedtuple

import NordicSave_Ragnarok as ragnarok
from NordicSave_Ragnarok import SaveError

VERSION = "1.3 beta"

# ---- What differs between the platforms ------------------------------------
# Pool entry: slot, index, active, name[32], unknown, 64 unchanged bytes.
Platform = namedtuple(
    "Platform", "name filename signature level_versions pool flag folder")
# level_versions: every one that platform can load, newest first. Older PS4 game
# versions use the same one as PC.
PS4 = Platform("PS4", "memory.dat", bytes.fromhex("11b2d08d"), (0x136, 0x135),
               struct.Struct("<IHB32sB64s"), 7, "converted_for_PS4")
PC = Platform("PC", "game.sav", bytes.fromhex("57d41ad3"), (0x135,),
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


def level_version_of(world, platform):
    for version in platform.level_versions:
        try:
            find_levels(world, version)
            return version
        except SaveError:
            pass
    raise SaveError("no level records found (made by another game version?)")


def convert_world(world, source, target, target_version=None):
    if world[:4] == target.signature:
        raise SaveError("already in %s format" % target.name)
    if world[:4] != source.signature:
        raise SaveError("unknown world signature %s (made by another game "
                        "version?)" % world[:4].hex())
    levels, pools_start = find_levels(world, level_version_of(world, source))
    pools_end = len(world) - WORLD_FOOTER
    count, extra = divmod(pools_end - pools_start, source.pool.size)
    if count < 1 or extra:
        raise SaveError("the enemy/character list has an unexpected layout")

    out = bytearray(world[:pools_start])
    out[:4] = target.signature
    for at in levels:
        struct.pack_into("<H", out, at + 0x22,
                         target_version or target.level_versions[0])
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
    if ragnarok.is_ragnarok(data):
        raise SaveError("This is a God of War Ragnarök save. Go back and "
                        "choose Ragnarök first.")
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


def game_version(own, target):
    """Return (build, level version) used by the game that made `own`."""
    starts = [slot_start(index) for index in range(SLOT_COUNT)
              if u32(own, slot_start(index))
              and u32(own, slot_start(index) + S_WORLD_LEN)]
    if not starts:
        return u32(own, F_BUILD), target.level_versions[0]
    # The file header keeps the version that first created the file, so go by
    # the newest save instead.
    start = max(starts, key=lambda at: u32(own, at))
    length = u32(own, start + S_WORLD_LEN)
    world = own[start + S_WORLD:start + S_WORLD + length]
    return u32(own, start + S_BUILD), level_version_of(world, target)


def convert_slot(data, start, source, target, build, keep_flag,
                 target_version=None):
    length = u32(data, start + S_WORLD_LEN)
    if length > WORLD_MAX:
        raise SaveError("bad world data length")
    world, levels, pools = convert_world(
        data[start + S_WORLD:start + S_WORLD + length], source, target,
        target_version)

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
    version = None
    if own is not None:
        check_file(own, target)
        build, version = game_version(own, target)
    elif target is PC:
        build = PC_BUILD
    else:
        raise SaveError("A decrypted memory.dat from your own console is "
                        "needed too.")

    out = bytearray(FILE_SIZE)
    out[:SLOTS_START] = (data if own is None else own)[:SLOTS_START]
    if own is None:
        put32(out, F_BUILD, build)
    converted = skipped = 0
    for index in range(SLOT_COUNT):
        start = slot_start(index)
        if not u32(data, start) or not u32(data, start + S_WORLD_LEN):
            continue
        try:
            slot, levels, pools = convert_slot(data, start, source, target,
                                               build, keep_flag, version)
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
# Items are only listed once the player has found them. Some resources can also
# be added to a save that doesn't have them yet.
# An internal name starting with # is a hash whose name isn't known.
CHEATS = (  # internal name, name to show, "max" amount, can be added
    ("HACKSILVER", "Hacksilver", 999999, False),
    ("ECONOMYXP", "XP", 999999, False),
    ("#4fe77dd1948e3d8e", "Soft Svartalfheim Steel", 999, True),
    ("#fb088c3fea99cdf9", "Solid Svartalfheim Steel", 999, True),
    ("#337bfcfb3702d3fe", "Hardened Svartalfheim Steel", 999, True),
    ("BOATLOOT", "Aegir's Gold", 999, True),
    ("#cb1d354180871b19", "World Serpent Scale Fragment", 999, True),
    ("#d419354180871b19", "World Serpent Scale", 999, True),
    ("#4a6d4af7e1ab5efe", "Dust of Realms", 999, True),
    ("RUNEDUST", "Enchanted Dust", 999, True),
    ("#edb4476e71735cc3", "Frozen Flame", 5, False),
    ("ETERNALFROST", "Eternal Frost", 999, True),
    ("#620152a93e74457a", "Glacial Catalyst", 999, True),
    ("#f581a75e12b05129", "Unyielding Cinders", 999, True),
    ("UNSTABLEORE", "Unstable Ore", 999, True),
    ("OBLIVIONSTONE", "Oblivion Stone", 999, True),
    ("PUREREALMESSENCE", "Pure Essence of Realms", 999, True),
    ("PRISTINERUNEDUST", "Pristine Dust of the Realm", 999, True),
    ("PRISTINEORE", "Pristine Ore of the Realm", 999, True),
    ("PRISTINESCALES", "Pristine Scales of the Realm", 999, True),
    ("COMMONMUSPELHEIMLOOT01", "Smoldering Ember", 999, True),
    ("RAREMUSPELHEIMLOOT01", "Crest of Flame", 999, True),
    ("RAREMUSPELHEIMLOOT02", "Greater Crest of Flame", 999, True),
    ("RAREMUSPELHEIMLOOT03", "Crest of Surtr", 999, True),
    ("NIFLHEIMCURRENCY", "Mist Echoes", 999999, True),
    ("NIFLHEIMRARELOOTB", "Niflheim Alloy", 999, True),
    ("NIFLHEIMRARELOOTC", "Haze Weave", 999, True),
    ("NIFLHEIMRARELOOTD", "Aesirbane", 999, True),
    ("#42c18c7cf2f1cbf9", "Ivaldi's Rusted Armor", 9, True),
    ("#888de11a0da6cfdc", "Chaos Flame", 4, False),
    ("DRAGONSCALE", "Dragon Tear", 5, False),
    ("LEIPTRALLOY", "Leiptr Alloy", 999, False),
    ("ASGARDIANSTEEL", "Asgardian Steel", 999, False),
    ("PERFECTASGARDIANSTEEL", "Perfect Asgardian Steel", 999, False),
    ("GOLEMLOOT", "Ancient's Rubble", 999, False),
    ("#a0b61b936085580f", "Ancient's Heart", 999, False),
    ("TRAVELERLOOT", "Traveler's Grisly Trophy", 999, False),
    ("#da0183d7a35f3534", "Traveler's Armor Shard", 999, False),
    ("UB_TOKEN", "Corrupted Remnant", 999, False),
)
# The game keeps every item in one fixed order. These are the hashes of the
# first items in it, up to the last one that can be added here.
ITEM_ORDER = bytes.fromhex(
    "8a9a9b831cf67c9cc65f86131000000019682628084aea3874a0ea5ce2ecf857"
    "9e5240d27406e85a23822d3bdc66efeb30862d3bdc66efeb419a2d3bdc66efeb"
    "569e2d3bdc66efeb67922d3bdc66efeb74962d3bdc66efeb85eb2d3bdc66efeb"
    "8aef2d3bdc66efebffae6fd160fbd7e9e971165c164c2606da0183d7a35f3534"
    "192f9fbde664a1d1a0b61b936085580ff54355fa3ab3c7ffabb9d040f075775a"
    "babdd040f075775a8db1d040f075775a9cb5d040f075775a6f4ad040f075775a"
    "7e4ed040f075775a188cef8bfe1e82f5ebb0ef8bfe1e82f5fab4ef8bfe1e82f5"
    "cdb8ef8bfe1e82f5dcbcef8bfe1e82f5afa0ef8bfe1e82f53ff4b9dbd9f07b2f"
    "20f0b9dbd9f07b2f51ecb9dbd9f07b2f42e8b9dbd9f07b2f73e4b9dbd9f07b2f"
    "64e0b9dbd9f07b2f95dcb9dbd9f07b2f86d8b9dbd9f07b2fb7d4b9dbd9f07b2f"
    "ae9e85e029a5431f51111430a99eda6b40151430a99eda6b37091430a99eda6b"
    "260d1430a99eda6b15011430a99eda6b04051430a99eda6b0cff1530a99eda6b"
    "1dfb1530a99eda6b2ef71530a99eda6bd77d5b2664160cd5e9e716bd0cc5466c"
    "f8e316bd0cc5466c8fff16bd0cc5466c9efb16bd0cc5466cadf716bd0cc5466c"
    "bcf316bd0cc5466c43cf16bd0cc5466c61c716bd0cc5466c5a8dd51ce1934785"
    "d9243cc54231d753e8283cc54231d753fb2c3cc54231d75385343cc54231d753"
    "b4383cc54231d753a73c3cc54231d75356c33cc54231d75341c73cc54231d753"
    "3fb3ee3cf5d64d921de71aa32d0c79f7cc1b3e5c878842b3623486f325b97a3a"
    "418f903c792c6b9c6d92a12b3dc4a4276a13db1c163c952df3cbc3d285bfb35d"
    "12ab24bf8c1915f99ef19674bba14e4ca9fd9674bba14e4cb8f99674bba14e4c"
    "4b849674bba14e4cc1c73f707a31255c9a2546eff57b36e5863d6e7a894d04bc"
    "4fe77dd1948e3d8efb088c3fea99cdf9337bfcfb3702d3feedb4476e71735cc3"
    "2c2ee7258eccbc165d32e7258eccbc167236e7258eccbc16888de11a0da6cfdc"
    "a7feb898659f86bbb6fab898659f86bb45c6b898659f86bb54c2b898659f86bb"
    "e563b049bab288db68fe54101d9e9f5d4a6d4af7e1ab5efecb1d354180871b19"
    "d419354180871b19ac739c21d3a7ae21494454d0cd61efb0c5a343bfee8a9121"
    "f581a75e12b05129fcc6b87b4c8e41dc04be0462249e0a4a4d2c6b433e5ab2ff"
    "a9af08c297618440620152a93e74457af09a7e73afaaf298b5afc7502b0020f2"
    "1ca69e73cb0383626dba9e73cb0383627ebe9e73cb038362a77f6d97ed4cf464"
    "b67b6d97ed4cf46445476d97ed4cf46454436d97ed4cf464634f6d97ed4cf464"
    "a3ce6e0f87ffc5ba2e64f43320665d843d60f43320665d84cc9ff43320665d84"
    "42c18c7cf2f1cbf96d326716a5d804ff2d53d4c7e8c08a0b0ae62c2440540261"
    "1f983c124694f828cd91c4975e6a48a3a8e93c8f4e499c126b80848f5fe35279"
    "a79b11843bd21c83a43b29e255098efc3bb0256e5dd3a4554d3bbab0d87d5d4a")
ITEM_ORDER = [ITEM_ORDER[at:at + 8] for at in range(0, len(ITEM_ORDER), 8)]
HIGHEST_AMOUNT = 9999999
DIFFICULTIES = ("Give Me a Story", "Give Me a Balanced Experience",
                "Give Me a Challenge", "Give Me God of War")
S_DIFFICULTY = 0x110      # also kept in the third byte of the inventory
INVENTORY_LEN, INVENTORY = S_BLOCKS[1][0], S_BLOCKS[1][1]
INVENTORY_MARK = bytes.fromhex("c6954800")


def name_hash(name):
    if name.startswith("#"):
        return bytes.fromhex(name[1:])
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


def get_difficulty(data, index):
    """0 to 3, or None if this slot doesn't look as expected."""
    start = slot_start(index)
    value = u32(data, start + S_DIFFICULTY)
    if value < len(DIFFICULTIES) and data[start + INVENTORY + 2] == value:
        return value
    return None


def set_difficulty(data, slots, value):
    """Returns how many slots were changed."""
    changed = 0
    for index in slots:
        if get_difficulty(data, index) not in (None, value):
            put32(data, slot_start(index) + S_DIFFICULTY, value)
            data[slot_start(index) + INVENTORY + 2] = value
            changed += 1
    return changed


def can_add(name):
    return any(item[0] == name and item[3] for item in CHEATS)


def add_item(data, index, name, amount):
    """Add an item that a slot doesn't have, the way the game does it."""
    begin = slot_start(index) + INVENTORY
    length = u32(data, slot_start(index) + INVENTORY_LEN)
    count = u32(data, begin + 0x11)
    amounts = find_amounts(data, index)
    wanted = name_hash(name)
    place = {item: number for number, item in enumerate(ITEM_ORDER)}
    known = [place.get(item, len(place)) for item in amounts]
    if (wanted in amounts or known != sorted(known)
            or length + 16 > S_BLOCKS[1][2] - INVENTORY):
        raise SaveError("Items can't be added to slot %d." % index)
    at = begin + 0x1D + 16 * sum(number < place[wanted] for number in known)
    end = begin + length
    data[at:end + 16] = (wanted + struct.pack("<II", amount, count)
                         + bytes(data[at:end]))
    put32(data, begin + 0x05, u32(data, begin + 0x05) + 16)
    put32(data, begin + 0x11, count + 1)
    put32(data, slot_start(index) + INVENTORY_LEN, length + 16)


def set_amount(data, slots, name, amount):
    """Set an item in the given slots, adding it where that's supported.
    Returns how many slots were changed."""
    changed = 0
    for index in slots:
        offset = find_amounts(data, index).get(name_hash(name))
        if offset is not None:
            put32(data, offset, amount)
        elif can_add(name) and amount:
            add_item(data, index, name, amount)
        else:
            continue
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


def difficulty_menu(data, slots):
    print("\nChange the difficulty to:\n")
    for number, name in enumerate(DIFFICULTIES, 1):
        print("   %d. %s" % (number, name))
    choice = input("\nChoose, or press Enter to leave it: ").strip()
    if choice in ("1", "2", "3", "4"):
        return bool(set_difficulty(data, slots, int(choice) - 1))
    return False


def cheat_menu(data):
    """Let the user change amounts in `data`. Returns True if any changed."""
    slots = choose_slots(data)
    changed = False
    while True:
        rows = []
        for name, label, most, addable in CHEATS:
            found = [find_amounts(data, index).get(name_hash(name))
                     for index in slots]
            values = sorted({u32(data, at) for at in found if at is not None})
            if values or addable:
                rows.append((name, label, most, values))
        print("\n---------------- Cheats ----------------\n")
        for number, (_, label, _, values) in enumerate(rows, 1):
            amount = format(values[0], ",") if values else "not found yet"
            if len(values) > 1:
                amount += " to " + format(values[-1], ",")
            print("  %2d. %-34s %s" % (number, label, amount))
        levels = sorted({get_difficulty(data, index) for index in slots}
                        - {None})
        if levels:
            print("\n   F. Difficulty: %s"
                  % ", ".join(DIFFICULTIES[level] for level in levels))
        print("%s   M. Max everything you already have"
              % ("" if levels else "\n"))
        print("   D. Done\n")
        choice = input("Choose: ").strip().lower()
        if choice == "d":
            return changed
        if choice == "f" and levels:
            changed = difficulty_menu(data, slots) or changed
            continue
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
            print("Please type a number or letter from the list.")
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


def app_folder():
    # In an EXE, __file__ is in a temporary folder, so use the EXE's own path.
    frozen = getattr(sys, "frozen", False)
    return os.path.dirname(os.path.abspath(
        sys.executable if frozen else __file__))


def choose(platform, title, interactive):
    """Offer the file next to this app, otherwise browse for one."""
    beside = os.path.join(app_folder(), platform.filename)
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


# ---- Ragnarök --------------------------------------------------------------
def browse_ragnarok(title, platform):
    """Choose any number of saves, or type a path if there are no windows."""
    options = {}
    pc_saves = os.path.join(os.path.expanduser("~"), "Saved Games",
                            "God of War Ragnarök")
    if platform is ragnarok.PC and os.path.isdir(pc_saves):
        options["initialdir"] = pc_saves
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
    except Exception:
        path = input("Path of a save, or a folder of saves: ")
        return [path.strip().strip('"')] if path.strip() else []
    try:
        root.withdraw()
        root.attributes("-topmost", True)
        return list(filedialog.askopenfilenames(
            parent=root, title=title,
            filetypes=[("Ragnarök saves", "GOWRSAVE*"), ("All files", "*")],
            **options))
    finally:
        root.destroy()


def browse_folder(title):
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
    except Exception:
        return input("Path of the folder: ").strip().strip('"')
    try:
        root.withdraw()
        root.attributes("-topmost", True)
        return filedialog.askdirectory(parent=root, title=title)
    finally:
        root.destroy()


def find_ragnarok_saves(paths):
    """The saves in these files and folders, in number order."""
    found = []
    for path in paths:
        if os.path.isdir(path):
            for folder, _, names in os.walk(path):
                found += [os.path.join(folder, name) for name in names
                          if ragnarok.FILE_NAME.fullmatch(name)]
        else:
            found.append(path)
    return sorted(dict.fromkeys(found), key=lambda path: (
        int(re.sub(r"\D", "", os.path.basename(path)) or 0), path))


def run_ragnarok(target, args, interactive):
    source = ragnarok.PC if target is ragnarok.PS4 else ragnarok.PS4
    paths = args.files
    if not paths:
        if not interactive:
            raise SaveError("Give at least one GOWRSAVE file or a folder.")
        title = ("Choose the %s saves to convert (%sGOWRSAVE files)"
                 % (source.name,
                    "decrypted " if source is ragnarok.PS4 else ""))
        print("  1. Choose one or more saves")
        print("  2. Choose a folder and convert every save in it\n")
        if input("Press 1 or 2, then Enter: ").strip() == "2":
            folder = browse_folder(title)
            paths = [folder] if folder else []
        else:
            paths = browse_ragnarok(title, source)
        if not paths:
            raise Cancelled
    saves = find_ragnarok_saves(paths)
    if not saves:
        raise SaveError("There are no GOWRSAVE files in there.")
    names = [os.path.basename(path).upper() for path in saves]
    if len(set(names)) != len(names):
        raise SaveError("Two of these saves have the same name, so one would "
                        "replace the other. Convert them separately.")

    first = os.path.abspath(paths[0])
    folder = args.output or os.path.join(
        os.path.dirname(first), "Ragnarok_" + target.folder)
    print("\nConverting %d save(s) to %s\n" % (len(saves), target.name))
    ready, skipped = [], 0
    for path in saves:
        name = os.path.basename(path)
        try:
            data = read(path)
            new = ragnarok.convert(data, target)
        except (SaveError, OSError) as error:
            print("  %s: SKIPPED. %s" % (name, error))
            skipped += 1
            continue
        print("  %s: %s [%s]" % ((name,) + ragnarok.describe(data)))
        ready.append((os.path.join(folder, name), new))
    if not ready:
        raise SaveError("None of these saves could be converted.")
    existing = [path for path, _ in ready if os.path.exists(path)]
    if any(os.path.samefile(old, path) for old in existing for path in saves):
        raise SaveError("The output would replace one of the files you "
                        "chose, so nothing was written.")
    if existing and not args.overwrite:
        if not interactive:
            raise SaveError("%s already exists. Move it, or use --overwrite."
                            % existing[0])
        print("\n%d of these saves are already in:\n  %s"
              % (len(existing), folder))
        if not ask_yes("Replace them?", False):
            raise Cancelled
    for path, new in ready:
        write(path, new)

    print("\nConverted %d save(s), skipped %d." % (len(ready), skipped))
    print("Saved to: %s\n" % os.path.abspath(folder))
    if target is ragnarok.PC:
        print("Next: back up your PC saves, turn off Steam Cloud for the "
              "game, then copy\nthe new files to: %USERPROFILE%\\Saved Games"
              "\\God of War Ragnarök\\<number>")
    else:
        print("Next: back up your console saves, then import each file into "
              "the save with the\nsame number, using the program you "
              "decrypted it with.")
    print("A save with the same number gets replaced. Ragnarök support is "
          "experimental.")


def attempt(action, *details):
    try:
        action(*details)
        return 0
    except Cancelled:
        print("\nCancelled. Nothing was written.")
    except (SaveError, OSError) as error:
        print("\nERROR: %s" % error)
    return 1


def heading(game):
    print("\n========================================")
    print("  NordicSave %s" % VERSION)
    if game:
        print("  " + game)
    print("========================================\n")


def pick(question, options):
    """Show a numbered menu until one of its keys is typed."""
    while True:
        print(question + "\n")
        for key, label in options:
            print("  %s. %s" % (key, label))
        keys = [key for key, _ in options]
        listed = ", ".join(keys[:-1]) + " or " + keys[-1]
        choice = input("\nPress %s, then Enter: " % listed).strip().upper()
        if choice in keys:
            print()
            return choice
        print("\nPlease type %s.\n" % listed)


def menu(args):
    while True:
        heading(None)
        game = pick("Which game is your save from?", (
            ("1", "God of War (2018)"),
            ("2", "God of War Ragnarök (experimental)"), ("Q", "Quit")))
        if game == "Q" or not (menu_2018 if game == "1"
                               else menu_ragnarok)(args):
            return


def menu_2018(args):
    """Returns True to go back to the game choice, False to quit."""
    while True:
        heading("God of War (2018)")
        choice = pick("What would you like to do?", (
            ("1", "PS4 to PC"), ("2", "PC to PS4"),
            ("3", "Edit a save without converting it (cheats)"),
            ("B", "Back"), ("Q", "Quit")))
        if choice in "BQ":
            return choice == "B"
        if len(args.files) > 2:
            print("Only two files can be used here, so choose them again.\n")
            args.files = []
        if choice == "1":
            attempt(run, PS4, PC, args, True)
        elif choice == "2":
            attempt(run, PC, PS4, args, True)
        else:
            attempt(run_edit, args)
        args.files = []     # dragged files are only for the first conversion
        input("\nPress Enter to go back to the menu.")


def menu_ragnarok(args):
    while True:
        heading("God of War Ragnarök (experimental)")
        choice = pick("What would you like to do?", (
            ("1", "PS4 to PC"), ("2", "PC to PS4"),
            ("B", "Back"), ("Q", "Quit")))
        if choice in "BQ":
            return choice == "B"
        attempt(run_ragnarok, ragnarok.PC if choice == "1" else ragnarok.PS4,
                args, True)
        args.files = []
        input("\nPress Enter to go back to the menu.")


def main():
    parser = argparse.ArgumentParser(
        description="Convert God of War saves between PS4 and PC. "
                    "Run it without options for a menu.")
    parser.add_argument("files", nargs="*",
                        help="the save to convert and your own save on the "
                             "other platform, in either order. With "
                             "--ragnarok: any number of saves or folders")
    parser.add_argument("--ragnarok", action="store_true",
                        help="these are God of War Ragnarök saves")
    direction = parser.add_mutually_exclusive_group()
    direction.add_argument("--to-pc", action="store_true",
                           help="convert PS4 to PC without the menu")
    direction.add_argument("--to-ps4", action="store_true",
                           help="convert PC to PS4 without the menu")
    parser.add_argument("-o", "--output", help="choose the output file (with --ragnarok, the "
                             "output folder)")
    parser.add_argument("--overwrite", action="store_true",
                        help="replace an existing output file")
    parser.add_argument("--keep-flag", action="store_true",
                        help="do not change the one unknown slot setting")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    if len(args.files) > 2 and not args.ragnarok and (args.to_pc
                                                      or args.to_ps4):
        parser.error("give at most two files")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        if args.ragnarok and (args.to_pc or args.to_ps4):
            return attempt(run_ragnarok, ragnarok.PC if args.to_pc
                           else ragnarok.PS4, args, False)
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
