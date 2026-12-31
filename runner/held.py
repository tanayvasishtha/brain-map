"""Says what each page of the source machine held, from what the guest told just before the capture."""
from __future__ import annotations

import bisect

PAGE = 4096
# Linux's own page flags: Documentation/admin-guide/mm/pagemap.rst
SLAB, BUDDY, LRU, ANON, TABLE = 1 << 7, 1 << 10, 1 << 5, 1 << 12, 1 << 26

SPRITES = {
    "TROO": "the imp", "POSS": "the zombie", "SPOS": "the shotgun guy", "SARG": "the demon", "PLAY": "the player",
    "SHTG": "the shotgun", "SHTF": "the shotgun's flash", "PISG": "the pistol", "PISF": "the pistol's flash",
    "PUNG": "the fist", "BLUD": "blood", "PUFF": "bullet smoke", "BAR1": "the barrel", "BEXP": "the exploding barrel",
    "CLIP": "a clip", "SHEL": "shotgun shells", "STIM": "a stimpack", "MEDI": "a medikit", "BON1": "a health bonus",
    "BON2": "an armour bonus", "BAL1": "a fireball",
}
LUMPS = {
    "COLORMAP": "the table that darkens colours", "DEMO1": "the recorded key presses", "REJECT": "the table of who can see whom",
    "PLAYPAL": "the colours", "STFGOD0": "a face for the status bar", "BLOCKMAP": "the grid for finding walls", "LINEDEFS": "the level's lines",
    "SIDEDEFS": "the level's wall sides", "THINGS": "where everyone starts", "STBAR": "the status bar",
}
LEVEL = {"corners": "corners", "walls": "wall pieces", "rooms": "rooms", "areas": "floor areas", "tree": "drawing order",
         "lines": "lines", "sides": "wall sides"}
VARIABLES = {
    "visplanes": "the list of floors and ceilings to draw", "drawsegs": "the list of walls to draw",
    "vissprites": "the list of sprites to draw", "openings": "the outlines sprites are cut to",
    "screenbuffer": "the screen", "states": "the table of what every creature does next",
    "mobjinfo": "the table of creatures", "finesine": "the sine table", "finetangent": "the tangent table",
    "tantoangle": "the angle table", "xtoviewangle": "the table of viewing angles", "zlight": "the table of light by distance",
    "viewangletox": "the table from angle to screen column", "distscale": "the table that straightens floors",
    "scalelight": "the table of light by size",
}


class Names:
    """Named stretches of addresses, and which of them fills most of a page."""

    def __init__(self, found: list[tuple[int, int, str]]):
        self.found = sorted(found)
        self.starts = [start for start, _, _ in self.found]
        self.longest = max((size for _, size, _ in self.found), default=0)

    def at(self, address: int) -> str | None:
        first = bisect.bisect_left(self.starts, address - self.longest)
        best, most = None, 0
        for start, size, name in self.found[first : bisect.bisect_left(self.starts, address + PAGE)]:
            shared = min(start + size, address + PAGE) - max(start, address)
            if shared > most:
                best, most = name, shared
        return best


def thing(kind: str, name: str) -> str:
    if kind == "cache":
        return "SQLite's own page cache"
    if kind == "sprite":
        return f"Picture of {SPRITES[name[:4]]}, {name}" if name[:4] in SPRITES else f"Sprite {name}"
    if kind == "level":
        return f"The level's {LEVEL[name]}"
    if kind in ("floor", "wall"):
        return f"{kind.capitalize()} picture {name}"
    if name.startswith("STCFN"):
        return f"Doom's {name}, a letter for messages"
    return f"Doom's {name}" + (f", {LUMPS[name]}" if name in LUMPS else "")


def symbols(text: str) -> tuple[Names, Names]:
    """The game's functions and variables, from `nm -S`."""
    code, data = [], []
    for line in text.splitlines():
        words = line.split()
        if len(words) == 4:
            where = code if words[2] in "tTwW" else data
            where.append((int(words[0], 16), int(words[1], 16), words[3]))
    return Names(code), Names(data)


def kernel(kallsyms: str, iomem: str) -> tuple[Names, int, int]:
    """Linux's functions at their physical addresses, and where the whole kernel lies."""
    spans = {}
    for line in iomem.splitlines():
        span, _, name = line.strip().partition(" : ")
        if name.startswith("Kernel "):
            spans[name] = tuple(int(part, 16) for part in span.split("-"))
    if not spans or max(start for start, _ in spans.values()) == 0:
        return Names([]), 0, 0
    low, high = min(start for start, _ in spans.values()), max(end for _, end in spans.values())
    rows = [line.split()[:3] for line in kallsyms.splitlines() if "[" not in line]
    where = {name: int(address, 16) for address, _, name in rows}
    base = where.get("_text", 0)
    if not base:
        return Names([]), low, high
    first, last = spans["Kernel code"]
    found = sorted((int(address, 16) - base + first, name) for address, kind, name in rows if kind in "tT")
    found = [(at, name) for at, name in found if first <= at <= last]  # start-up code lies outside, and is gone by now
    ends = [at for at, _ in found[1:]] + [last + 1]
    return Names([(at, min(end - at, PAGE * 16), name) for (at, name), end in zip(found, ends) if end > at]), low, high


def read(told: str, nm: str, kallsyms: str, iomem: str, program: str = "Doom") -> dict[int, list[str]]:
    """page number -> [owner, what it held]. Owners: game, linux, files, other, free."""
    code, data = symbols(nm)
    functions, low, high = kernel(kallsyms, iomem)
    mapped: dict[int, tuple[int, str, str]] = {}
    flags: dict[int, int] = {}
    files: dict[int, str] = {}
    things = []
    for line in told.splitlines():
        word, *rest = line.split()
        if word == "page" and len(rest) == 4 and (int(rest[0]) not in mapped or rest[2] == "game"):
            mapped[int(rest[0])] = (int(rest[1]), rest[2], rest[3])
        elif word == "thing" and len(rest) == 4:
            things.append((int(rest[0]), int(rest[1]), thing(rest[2], rest[3])))
        elif word == "file" and len(rest) == 3:
            files[int(rest[0])] = f"The database's log, page {rest[2]}" if rest[1] == "log" else f"The database file, page {rest[2]}"
        elif word == "flags" and len(rest) == 2:
            flags[int(rest[0])] = int(rest[1], 16)
    loaded = Names(things)

    def owner(page: int) -> list[str]:
        if page in files:
            return ["files", files[page]]
        if page in mapped:
            address, who, name = mapped[page]
            if who == "watcher":
                return ["other", "The process that watches the program"]
            if loaded.at(address):
                return ["game", loaded.at(address)]
            if code.at(address):
                return ["game", f"{program}'s code: {code.at(address)}"]
            if data.at(address):
                variable = data.at(address)
                return ["game", f"{program}'s variable {variable}" + (f", {VARIABLES[variable]}" if variable in VARIABLES else "")]
            return ["game", f"{program}'s stack" if name == "[stack]" else f"{program}'s own memory"]
        at = page * PAGE
        if low <= at <= high:
            name = functions.at(at)
            return ["linux", f"Linux's code: {name}" if name else "Linux's own data"]
        flag = flags.get(page, 0)
        if flag & TABLE:
            return ["linux", "A page table: where memory is"]
        if flag & SLAB:
            return ["linux", "Linux's small records"]
        if flag & BUDDY:
            return ["free", "Free memory"]
        if flag & ANON:
            return ["other", "Another program's memory"]
        if flag & LRU:
            return ["files", "A piece of a file"]
        return ["linux", "Linux's working memory"]

    return {page: owner(page) for page in flags}
