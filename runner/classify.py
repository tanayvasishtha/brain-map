"""Decides what one damaged block did, from the host's report of one copy."""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

# A live guest's heart beats every 10 ms. This much silence at the end is death.
SILENT_MS = 500
# The watcher can miss a frame or a few on a busy server, never this many.
MOST_SKIPPED = 70

SAME, PICTURE, GAME, LINUX, MACHINE = "same", "picture", "game", "linux", "machine"
# For a program that also gives an answer: a wrong one, and an error it reported itself.
WRONG, NOTICED = "wrong", "noticed"


@dataclass
class Report:
    job: str = ""
    first: int = 0
    last_heart_ms: int = 0
    last_frame_ms: int = 0
    game_over: int = 0
    signal: int = 0
    code: int = 0
    message: str = ""
    frames: dict[int, str] = field(default_factory=dict)
    touched: list[int] = field(default_factory=list)
    # From the guard: pages guarded, passes, changes it was not sure of; and each page it put right, with the time in microseconds.
    guard: list[int] = field(default_factory=list)
    mended: list[tuple[int, int]] = field(default_factory=list)
    # Pages it stopped guarding: True where it could not tell who wrote them.
    let_go: dict[int, bool] = field(default_factory=dict)


def parse(text: str) -> Report:
    report = Report()
    for line in text.splitlines():
        word, _, rest = line.partition(" ")
        if word == "frame":
            tic, digest = rest.split()
            report.frames[int(tic)] = digest
        elif word == "touched":
            report.touched = [int(page) for page in rest.split(",") if page]
        elif word == "guard":
            report.guard = [int(number) for number in rest.split()]
        elif word == "mended":
            at, when = rest.split()
            report.mended.append((int(at), int(when)))
        elif word == "letgo":
            at, unsure = rest.split()
            report.let_go.setdefault(int(at) // 4096, unsure == "1")
        elif word == "message":
            report.message = bytes.fromhex(rest).decode("utf-8", "replace").strip("\0\n ")
        elif word == "job":
            report.job = rest
        else:
            setattr(report, word, int(rest))
    return report


def steady(first: int, drawn: list[int]) -> dict[int, int]:
    """Gives every drawn tic a number that follows from the one before. The damage can hit
    the guest's frame counter, which then jumps, while the game itself draws on."""
    numbers: dict[int, int] = {}
    before, number = first, first
    for tic in drawn:
        number += tic - before if 0 < tic - before <= MOST_SKIPPED else 1
        numbers[tic], before = number, tic
    return numbers


def cause(report: Report) -> tuple[int, str]:
    """The signal that killed the game, or what it said when it gave up. The damage can
    hit the words themselves: what cannot be true is left out."""
    if 0 < report.signal < 32:
        return report.signal, ""
    lines = report.message.splitlines()
    if report.signal == 0 and 0 < report.code < 256 and lines and lines[-1].isascii() and lines[-1].isprintable():
        return 0, lines[-1][:160]
    return 0, ""


def same_picture(one: Report, other: Report) -> bool:
    """The same frames, on every tic that both watchers caught."""
    return all(other.frames.get(tic, digest) == digest for tic, digest in one.frames.items())


def first_difference(report: Report, control: dict[int, str]) -> int | None:
    """The first tic whose frame is not the control's. Tics the control lacks say nothing."""
    return next((tic for tic in sorted(report.frames) if control.get(tic, report.frames[tic]) != report.frames[tic]), None)


def answers(clip: dict[int, bytes]) -> dict[int, tuple[int, ...]]:
    """The numbers the bank wrote next to its colours, three times over: all the money,
    which accounts it is in, and whose they are. A frame on which
    no two copies agree has a damaged screen, and says nothing of the bank."""
    found = {}
    for tic, frame in clip.items():
        copies = [struct.unpack_from("<qqq", frame, 384 + at * 24) for at in range(3)]
        best = max(copies, key=copies.count)
        if copies.count(best) > 1:
            found[tic] = best
    return found


def changed_name(frame: bytes) -> tuple[int, str] | None:
    """The first account whose owner is not who it was, as the bank read it."""
    account, text = struct.unpack_from("<q40s", frame, 464)
    text = text.split(b"\0")[0].decode("utf-8", "backslashreplace")
    return (account, "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in text)) if account else None


def money(kind: str, report: Report, given: dict[int, tuple[int, ...]], right: dict[int, tuple[int, ...]]) -> tuple[str, int | None]:
    """The outcome for a bank, and the first tic with a wrong answer. An answer is wrong
    when the undamaged banks gave another one on the same tic."""
    first = next((tic for tic in sorted(given) if tic in right and given[tic] != right[tic]), None)
    if kind == PICTURE and first is not None:
        return WRONG, first
    # What its integrity check finds takes two lines, and only the first says who speaks.
    told = cause(report)[1] and any(line.startswith("SQLite: ") for line in report.message.splitlines())
    if kind == GAME and report.game_over == 1 and told:
        return NOTICED, first
    return kind, first


def outcome(report: Report, control: dict[int, str], run_ms: int, machine_alive: bool) -> str:
    """What happened while it was watched. What virtax says of the machine is asked a moment
    later, so it counts only for a machine that had already gone silent."""
    if run_ms - report.last_heart_ms > SILENT_MS:
        return LINUX if machine_alive else MACHINE
    if report.game_over == 1 or run_ms - report.last_frame_ms > SILENT_MS:
        return GAME
    # A dead game's pages are used again, and look like a few frames of static.
    if len(report.frames) < len(control) / 2:
        return GAME
    return SAME if first_difference(report, control) is None else PICTURE
