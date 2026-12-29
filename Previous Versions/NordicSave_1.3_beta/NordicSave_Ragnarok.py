"""
God of War Ragnarök saves, PS4 <-> PC. Used by NordicSave.py and
NordicSave_GUI.py, so keep the three files together.

A Ragnarök save is one file, GOWRSAVE<number>, with three blocks:
progress, gear and world. The PC game writes the same data as the PS4 game but
lines many records up on 8 bytes, so converting means walking every list and
adding or removing that padding, then correcting the sizes stored around it.
Anything that doesn't line up exactly raises SaveError instead of being guessed.
"""
import re
import struct
from collections import namedtuple


class SaveError(Exception):
    """A problem with a save, worded for the person using the app."""


Platform = namedtuple(
    "Platform", "name signature level_version build flag_size pool folder")
PS4 = Platform("PS4", bytes.fromhex("11b2d08d"), b"\x05\x06", 0x630DC4, 1,
               struct.Struct("<IHB48sB264s"), "converted_for_PS4")
PC = Platform("PC", bytes.fromhex("57d41ad3"), b"\x01\x01", 0x5D7318, 4,
              struct.Struct("<III48sI264s"), "converted_for_PC")

FILE_NAME = re.compile(r"GOWRSAVE\d+", re.IGNORECASE)

# ---- File layout (the same on both) ----------------------------------------
HEADER_START = struct.pack("<I", 8)          # at 0x08
SLOT_START = struct.pack("<I", 0x23)         # at 0x48
BUILDS = (0x0C, 0x4C)
TOTAL_LENGTH = 0x18
TITLE = slice(0x50, 0x190)
PLAYTIME = 0x190
LENGTHS = 0x198                              # world, progress, gear
PROGRESS, GEAR, WORLD = 0x440, 0x80440, 0xC0440
OLD_WORLD = 0x44440                          # in saves from older PS4 versions

SCRIPTS = bytes.fromhex("03000000" "09000000" "1bb5986f8b7c8d71")
LEVEL_END = b"U4SLBKRB"
LEVEL_NAME = re.compile(rb"[A-Za-z][A-Za-z0-9_]*\0[\s\S]*")
FOOTER = 148
SIZE_2018 = 0x1FFFFE0                        # to recognize the other game


def u16(data, at):
    return struct.unpack_from("<H", data, at)[0]


def u32(data, at):
    return struct.unpack_from("<I", data, at)[0]


# ---- Progress and gear -----------------------------------------------------
class Walker:
    """Copies a block piece by piece, adding or removing the PC's padding."""

    def __init__(self, data, source, target):
        self.data, self.at, self.out = data, 0, bytearray()
        self.from_pc, self.to_pc = source is PC, target is PC

    def need(self, size):
        if size < 0 or self.at + size > len(self.data):
            raise SaveError("Part of this save doesn't have the layout this "
                            "app knows.")

    def peek(self, layout, ahead=0):
        self.need(ahead + struct.calcsize(layout))
        return struct.unpack_from(layout, self.data, self.at + ahead)[0]

    def copy(self, size):
        self.need(size)
        self.out += self.data[self.at:self.at + size]
        self.at += size

    def padding(self, size):
        if self.from_pc:
            self.need(size)
            self.at += size
        if self.to_pc:
            self.out += bytes(size)

    def count(self):
        value = self.peek("<I")
        self.copy(4)
        return value

    def sized(self):
        return Sized(self)

    def finish(self):
        if self.at != len(self.data):
            raise SaveError("Part of this save has data this app doesn't "
                            "know.")
        return bytes(self.out)


class Sized:
    """A u16 size and that many bytes: checks the old size, writes the new."""

    def __init__(self, walker):
        self.walker = walker

    def __enter__(self):
        self.size = self.walker.peek("<H")
        self.walker.copy(2)
        self.start, self.out = self.walker.at, len(self.walker.out)

    def __exit__(self, kind, *_):
        if kind:
            return
        size = len(self.walker.out) - self.out
        if self.walker.at - self.start != self.size or size > 0xFFFF:
            raise SaveError("A list in this save isn't the size it says.")
        struct.pack_into("<H", self.walker.out, self.out - 2, size)


def loadouts(walk):
    for _ in range(walk.count()):
        walk.copy(4)
        for _ in range(walk.count()):
            walk.copy(12)
            walk.padding(4)
    for _ in range(walk.count()):
        plain, nested = walk.peek("<B", 8), walk.peek("<B", 9)
        walk.copy(10)
        walk.padding(6)
        walk.copy(16 * plain)
        for _ in range(nested):
            parts = walk.peek("<B")
            walk.copy(1)
            for _ in range(parts):
                walk.copy(13)
                walk.padding(3)


def positions(walk, amount):
    for _ in range(amount):
        walk.copy(33)
        walk.padding(15)


def convert_progress(data, source, target):
    walk = Walker(data, source, target)
    walk.copy(0x8400)
    walk.copy(24 * walk.count())
    walk.copy(4 + walk.peek("<I"))
    with walk.sized():
        for _ in range(walk.count()):
            parts = walk.peek("<I", 16)
            walk.copy(20)
            walk.padding(4)
            for _ in range(parts):
                walk.copy(6)
                walk.padding(2)
        walk.copy(8 * walk.count())
        loadouts(walk)
    walk.copy(4 + walk.peek("<I"))          # resources
    with walk.sized():
        for _ in range(2 * walk.count()):
            walk.copy(12)
            walk.padding(4)
    with walk.sized():
        walk.copy(12)
        for _ in range(walk.count()):
            parts = walk.peek("<I", 8)
            walk.copy(12)
            walk.padding(4)
            for _ in range(parts):
                walk.copy(12)
                walk.padding(4)
    walk.copy(2 + walk.peek("<H"))
    with walk.sized():                      # where you are
        walk.copy(17)
        walk.padding(7)
        amount, names = walk.peek("<B", 3), walk.peek("<H", 4)
        walk.copy(6)
        positions(walk, amount)
        walk.copy(8 * names)
    walk.copy(4 + walk.peek("<I"))
    walk.copy(1)
    walk.copy(4 + walk.peek("<I"))
    return walk.finish()


def convert_gear(data, source, target):
    walk = Walker(data, source, target)
    walk.copy(6)
    for _ in range(walk.count()):
        walk.copy(4)
        walk.padding(4)
        walk.copy(8)
    loadouts(walk)
    # A fixed table. Its size field also counts 9 bytes around the entries.
    size, entries = walk.peek("<H"), walk.peek("<I", 6)
    for platform, entry in ((source, 20), (target, 20)):
        entry += 4 if platform is PC else 0
        total = entries * entry + 9
        if platform is source and size != total & 0xFFFF:
            raise SaveError("The gear table in this save isn't the size it "
                            "says.")
    start = len(walk.out)
    walk.copy(10)
    struct.pack_into("<H", walk.out, start, total & 0xFFFF)
    for _ in range(entries):
        walk.copy(20)
        walk.padding(4)
    walk.copy(3)
    for _ in range(walk.count()):
        parts = walk.peek("<I", 8)
        walk.copy(12)
        walk.padding(4)
        for _ in range(parts):
            names = walk.peek("<I", 8)
            walk.copy(13)
            walk.padding(3)
            walk.copy(8 * names)
    with walk.sized():
        walk.copy(1 + 8 * walk.peek("<B"))
    with walk.sized():
        positions(walk, walk.count())
    walk.copy(2 + walk.peek("<H"))
    return walk.finish()


# ---- World -----------------------------------------------------------------
def find_scripts(data, at, end, amount, source, last_at_end=True):
    """Find where each script record ends.

    A record is: id (8), id (8), u32, a flag, its data, then the length of that
    data. The flag is one byte, padded to four on PC. Because the length comes
    last, every possible end is tried until all the records fit.
    Returns (record start, data start, data end) for each.
    """
    def ends(start, left):
        first = start + 20 + source.flag_size
        if first + 4 > end or data[start + 20] > 1:
            return
        for stop in range(first, end - 3):
            if data[stop + 3] or u32(data, stop) != stop - first:
                continue
            if (left == 1 and not last_at_end
                    or (stop + 4 == end) == (left == 1)):
                yield start, first, stop

    if not amount:
        return [] if at == end else None
    found, tries = [], [ends(at, amount)]
    while tries:
        record = next(tries[-1], None)
        if record is None:
            tries.pop()
            if found:
                found.pop()
            continue
        found.append(record)
        if len(found) == amount:
            return found
        tries.append(ends(record[2] + 4, amount - len(found)))
    return None


def rebuild_scripts(data, records, target):
    padding = bytes(target.flag_size - 1)
    return b"".join(data[start:start + 21] + padding + data[first:stop + 4]
                    for start, first, stop in records)


def convert_level(data, source, target):
    """One level's data: a stream of bits, then scripts, then two markers.

    The stream can end partway through a byte, which shifts everything after it
    by a few bits, so it's slid into place first and slid back at the end.
    """
    value = int.from_bytes(data, "big")
    matches = []
    for shift in range(8):
        slid = (value >> shift).to_bytes(len(data), "big") if shift else data
        marker = slid.rfind(LEVEL_END)
        if marker >= 0:
            matches.append((shift, slid, marker))
    if len(matches) != 1:
        raise SaveError("The data of a level couldn't be read.")
    shift, slid, marker = matches[0]
    size = u32(slid, marker - 4)
    start = marker - size
    if (start < 4 or struct.unpack_from(">I", slid, start - 4)[0] != size
            or u32(slid, start) != 3):
        raise SaveError("The scripts of a level couldn't be read.")
    records = find_scripts(slid, start + 8, marker - 4, u32(slid, start + 4),
                           source)
    if records is None:
        raise SaveError("The scripts of a level couldn't be read.")
    if not records:
        return data
    scripts = slid[start:start + 8] + rebuild_scripts(slid, records, target)
    size = len(scripts) + 4
    slid = (slid[:start - 4] + struct.pack(">I", size) + scripts
            + struct.pack("<I", size) + slid[marker:])
    if not shift:
        return slid
    whole = 1 << 8 * len(slid)
    lost = value & ((1 << shift) - 1)
    return ((int.from_bytes(slid, "big") << shift) % whole
            | lost).to_bytes(len(slid), "big")


def is_level(world, at):
    return (at + 208 <= len(world)
            and LEVEL_NAME.fullmatch(world[at:at + 48]) is not None)


def convert_world(world, source, target):
    if world[:4] != source.signature:
        raise SaveError("The world data in this save isn't %s data."
                        % source.name)
    # Player: only its nine script records and the two sizes around them.
    start = world.find(SCRIPTS)
    if start < 4:
        raise SaveError("The player's scripts couldn't be found.")
    size = u32(world, start - 4)
    end = start + size
    records = find_scripts(world, start + 8, end, 9, source, False)
    if not records:
        raise SaveError("The player's scripts couldn't be read.")
    after = records[-1][2] + 4
    inner = after + 4 + 12 * u32(world, after)
    if inner + 4 > end or u32(world, inner) != inner + 4 - start:
        raise SaveError("The player's scripts aren't the size they say.")
    scripts = world[start:start + 8] + rebuild_scripts(world, records, target)
    change = len(scripts) - (after - start)
    at = end + 4 + u16(world, end) + 148
    out = [target.signature, world[4:start - 4],
           struct.pack("<I", size + change), scripts, world[after:inner],
           struct.pack("<I", u32(world, inner) + change),
           world[inner + 4:at]]

    if not is_level(world, at):
        raise SaveError("The levels in this save couldn't be found.")
    while is_level(world, at):
        if world[at + 0x3C:at + 0x3E] == b"\0\1":
            size = u16(world, at + 0x44)
            stop = at + 0x46 + size
            data = convert_level(world[at + 0x46:stop], source, target)
            if len(data) > 0xFFFF:
                raise SaveError("A level is too big for the %s version."
                                % target.name)
            out += [world[at:at + 0x3E], target.level_version,
                    world[at + 0x40:at + 0x44], struct.pack("<H", len(data)),
                    data, world[stop:stop + 140]]
            at = stop + 140
        else:
            out.append(world[at:at + 208])
            at += 208
    out.append(world[at:at + 120])
    at += 120

    amount, rest = divmod(len(world) - FOOTER - at, source.pool.size)
    if amount < 0 or rest:
        raise SaveError("The enemy and character lists couldn't be read.")
    for _ in range(amount):
        slot, index, active, name, kind, data = source.pool.unpack_from(
            world, at)
        # On PC only the first byte of the last two flags is real.
        out.append(target.pool.pack(slot, index, active & 0xFF, name,
                                    kind & 0xFF, data))
        at += source.pool.size
    out.append(world[at:])
    return b"".join(out)


# ---- Whole saves -----------------------------------------------------------
def is_ragnarok(data):
    return (len(data) > PROGRESS and data[8:12] == HEADER_START
            and data[0x48:0x4C] == SLOT_START)


def platform_of(data):
    """PS4, PC or None."""
    for at in (WORLD, OLD_WORLD):
        for platform in (PS4, PC):
            if is_ragnarok(data) and data[at:at + 4] == platform.signature:
                return platform
    return None


def check(data):
    """Return the platform, or explain what is wrong with the file."""
    if len(data) == SIZE_2018:
        raise SaveError("This is a God of War (2018) save. Go back and choose "
                        "that game first.")
    if not is_ragnarok(data):
        raise SaveError("This isn't a decrypted God of War Ragnarök save. "
                        "Those are called GOWRSAVE and a number.")
    platform = platform_of(data)
    if data[WORLD:WORLD + 4] not in (PS4.signature, PC.signature):
        raise SaveError(OLD_SAVE)
    if WORLD + u32(data, LENGTHS) > len(data):
        raise SaveError("This save is cut short. Copy or decrypt it again.")
    return platform


OLD_SAVE = ("This save was made by an older version of the game. Load it in "
            "the fully updated game, save again, then convert the new save.")


def describe(data):
    """Title and time played."""
    title = data[TITLE].split(b"\0")[0].decode("utf-8", "replace")
    minutes = u32(data, PLAYTIME) // 60
    return title or "Untitled save", "%dh %02dm" % divmod(minutes, 60)


def convert(data, target):
    """Convert one save. Returns the new file."""
    source = check(data)
    if source is target:
        raise SaveError("This is already a %s save." % target.name)
    if data[TITLE].startswith(b"Valhalla"):
        raise SaveError("Valhalla saves can't be converted yet.")
    world, progress, gear = struct.unpack_from("<3I", data, LENGTHS)
    try:
        progress = convert_progress(data[PROGRESS:PROGRESS + progress],
                                    source, target)
        gear = convert_gear(data[GEAR:GEAR + gear], source, target)
        world = convert_world(data[WORLD:WORLD + world], source, target)
    except (SaveError, struct.error, IndexError) as error:
        if source is PS4 and u32(data, BUILDS[1]) < PS4.build:
            raise SaveError(OLD_SAVE) from error
        if isinstance(error, SaveError):
            raise
        raise SaveError("This save couldn't be read.") from error
    if len(progress) > GEAR - PROGRESS or len(gear) > WORLD - GEAR:
        raise SaveError("This save is too big for the %s version."
                        % target.name)
    header = bytearray(data[:PROGRESS])
    for at in BUILDS:
        struct.pack_into("<I", header, at, target.build)
    struct.pack_into("<I", header, TOTAL_LENGTH,
                     len(world) + len(progress) + len(gear))
    struct.pack_into("<3I", header, LENGTHS, len(world), len(progress),
                     len(gear))
    return (bytes(header) + progress.ljust(GEAR - PROGRESS, b"\0")
            + gear.ljust(WORLD - GEAR, b"\0") + world)
