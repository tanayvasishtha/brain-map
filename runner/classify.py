"""Decides what one damaged block did, from the host's report of one copy."""
from __future__ import annotations

from dataclasses import dataclass, field

# A live guest's heart beats every 10 ms. This much silence at the end is death.
SILENT_MS = 500

SAME, PICTURE, GAME, LINUX, MACHINE = "same", "picture", "game", "linux", "machine"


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


def parse(text: str) -> Report:
    report = Report()
    for line in text.splitlines():
        word, _, rest = line.partition(" ")
        if word == "frame":
            tic, digest = rest.split()
            report.frames[int(tic)] = digest
        elif word == "touched":
            report.touched = [int(page) for page in rest.split(",") if page]
        elif word == "message":
            report.message = bytes.fromhex(rest).decode("utf-8", "replace").strip("\0\n ")
        elif word == "job":
            report.job = rest
        else:
            setattr(report, word, int(rest))
    return report


def first_difference(report: Report, control: dict[int, str]) -> int | None:
    """The first tic whose frame is not the control's. Tics the control lacks say nothing."""
    return next((tic for tic in sorted(report.frames) if control.get(tic, report.frames[tic]) != report.frames[tic]), None)


def outcome(report: Report, control: dict[int, str], run_ms: int, machine_alive: bool) -> str:
    if not machine_alive:
        return MACHINE
    if run_ms - report.last_heart_ms > SILENT_MS:
        return LINUX
    if report.game_over == 1 or run_ms - report.last_frame_ms > SILENT_MS:
        return GAME
    return SAME if first_difference(report, control) is None else PICTURE
