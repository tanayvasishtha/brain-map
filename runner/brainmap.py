#!/usr/bin/env python3
"""Brain Map's runner.

  brainmap.py start  GUEST WAD         boot the source, let the demo play, capture it
  brainmap.py gate                     the go or no-go test: 20 controls, 200 random blocks
  brainmap.py map                      damage every block once
  brainmap.py again  BLOCK             one block again, from the same instant
"""
from __future__ import annotations

import argparse
import concurrent.futures
import itertools
import json
import pathlib
import random
import statistics
import sys
import time

import classify
import clips
import cluster

ROOT = pathlib.Path("/run/brainmap")
MEMORY = 128 << 20
BLOCK = 32 << 10
BLOCKS = MEMORY // BLOCK
DAMAGE = 256  # bytes wrecked in each block. More kills the game nearly every time, and shows less.
RUN_MS = 2000
WARM_UP_S = 14  # well past the screen wipe, with monsters on screen
AT_ONCE = 6

serial = itertools.count(int(time.time() * 1000))


def block_of(name: str) -> int | None:
    return int(name[1:].split("-")[0]) if name.startswith("b") else None


def spot(block: int) -> int:
    """Where in the block the damage goes: always the same place for the same block."""
    return block * BLOCK + random.Random(block).randrange(BLOCK - DAMAGE)


def ask(state: dict, block: int | None, touched: bool) -> None:
    """Leaves one job for the next copy that starts, whichever it is."""
    number = next(serial)
    name = f"{'control' if block is None else f'b{block}'}-{number}"
    at, length = (0, 0) if block is None else (spot(block), DAMAGE)
    words = (name, state["header"], at, length, 1 if block is None else block + 1, RUN_MS, 1, int(touched))
    waiting = ROOT / "jobs" / f"{number:020d}"
    hidden = waiting.with_name(f".{waiting.name}")
    hidden.write_text(" ".join(map(str, words)))
    hidden.rename(waiting)  # a vmm never sees half a job


def job(state: dict, block: int | None, touched: bool = False) -> dict:
    """Starts one copy and returns what it did. The copy may have claimed
    another thread's block: the answer says which one it was."""
    ask(state, block, touched)
    began = time.monotonic()
    machine = cluster.copy(state["point"], state["disk"], f"copy-{next(serial)}")
    report_file, frames_file = ROOT / "done" / f"{machine}.txt", ROOT / "done" / f"{machine}.frames"
    claimed = ROOT / "claimed" / machine
    try:
        asked_phase = time.monotonic()
        while not report_file.exists():
            time.sleep(0.02)
            if time.monotonic() - asked_phase > 3:
                asked_phase = time.monotonic()
                if cluster.phase(machine) in ("stopped", "failed") or time.monotonic() - began > 60:
                    # Its vmm is gone, and the watch with it. The claim still says which block did it.
                    name = claimed.read_text().split()[0]
                    return {"block": block_of(name), "outcome": classify.MACHINE, "report": classify.Report(job=name),
                            "clip": {}, "seconds": time.monotonic() - began}
        report = classify.parse(report_file.read_text())
        clip = clips.frames(frames_file.read_bytes())
        numbers = classify.steady(report.first, list(clip))
        clip = {numbers[tic]: frame for tic, frame in clip.items()}
        report.frames = {numbers[tic]: digest for tic, digest in report.frames.items()}
        alive = cluster.phase(machine) == "running"
        return {
            "block": block_of(report.job),
            "outcome": classify.outcome(report, state.get("control", {}), RUN_MS, alive),
            "report": report,
            "clip": clip,
            "seconds": time.monotonic() - began,
        }
    finally:
        for file in (report_file, frames_file, claimed):
            file.unlink(missing_ok=True)
        cluster.remove(machine)


def many(state: dict, blocks: list[int | None], **options) -> list[dict]:
    results = []
    with concurrent.futures.ThreadPoolExecutor(AT_ONCE) as pool:
        waiting = [pool.submit(job, state, block, **options) for block in blocks]
        for done in concurrent.futures.as_completed(waiting):
            try:
                results.append(done.result())
            except (cluster.VxError, OSError, ValueError) as error:
                print(f"skipped: {error}", file=sys.stderr)
            if len(results) % 50 == 0:
                print(f"{len(results)}/{len(blocks)}", file=sys.stderr)
    return results


def start(guest: str, wad: str) -> dict:
    for part in ("jobs", "claimed", "done"):
        (ROOT / part).mkdir(parents=True, exist_ok=True)
    source = cluster.boot("128M")
    cluster.put(source, "/guest", pathlib.Path(guest).read_bytes())
    cluster.put(source, "/freedoom1.wad", pathlib.Path(wad).read_bytes())
    cluster.inside(source, "setsid /guest /freedoom1.wad > /said 2>&1 < /dev/null & sleep 1")
    header = int(cluster.inside(source, "cat /said").split()[1], 16)
    if header == 0:
        sys.exit("the guest may not read physical addresses: it needs CAP_SYS_ADMIN")
    time.sleep(WARM_UP_S)
    point, disk = cluster.capture(source)
    cluster.remove(source)
    return {"point": point, "disk": disk, "header": header}


def every(state: dict, blocks: list[int]) -> list[dict]:
    """All of `blocks`, asking up to twice more for those whose copy could not be made."""
    found: dict[int, dict] = {}
    for _ in range(3):
        missing = [block for block in blocks if block not in found]
        if not missing:
            break
        for left in (ROOT / "jobs").iterdir():
            left.unlink()
        found.update({one["block"]: one for one in many(state, missing)})
    return list(found.values())


def controls(state: dict, count: int) -> tuple[dict[int, str], dict[int, bytes], list[int], bool]:
    """Undamaged copies. Tics on which they disagree are left out of every comparison."""
    ran = many(state, [None] * count, touched=True)
    if len(ran) < count:
        sys.exit(f"only {len(ran)} of {count} controls ran")
    seen: dict[int, set[str]] = {}
    frames: dict[int, bytes] = {}
    for one in ran:
        for tic, digest in one["report"].frames.items():
            seen.setdefault(tic, set()).add(digest)
        frames.update(one["clip"])
    agreed = {tic: next(iter(found)) for tic, found in seen.items() if len(found) == 1}
    touched = sorted({page for one in ran for page in one["report"].touched})
    return agreed, {tic: frames[tic] for tic in agreed}, touched, len(agreed) == len(seen)


def summary(results: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for one in results:
        counts[one["outcome"]] = counts.get(one["outcome"], 0) + 1
    return counts


def save(state: dict, results: list[dict], frames: dict[int, bytes], touched: list[int], out: pathlib.Path) -> None:
    (out / "clips").mkdir(parents=True, exist_ok=True)
    (out / "clips" / "control.gz").write_bytes(clips.pack(frames, {}))
    rows, last = [], []
    for one in sorted(results, key=lambda one: one["block"]):
        report = one["report"]
        if one["outcome"] != classify.SAME:
            (out / "clips" / f"{one['block']}.gz").write_bytes(clips.pack(one["clip"], frames))
            last.append(clips.last(one["clip"], frames))
        rows.append({
            "block": one["block"],
            "at": spot(one["block"]),
            "outcome": one["outcome"],
            "differs": classify.first_difference(report, state["control"]),
            "first": report.first,
            "heart": report.last_heart_ms,
            "frame": report.last_frame_ms,
            "signal": report.signal,
            "said": report.message.splitlines()[-1][:160] if report.message else "",
        })
    (out / "clips" / "wall.gz").write_bytes(clips.wall(last))
    page = {
        "sample": False, "memory": MEMORY, "block": BLOCK, "damage": DAMAGE, "run_ms": RUN_MS,
        "touched": sorted({number * 4096 // BLOCK for number in touched}), "blocks": rows,
    }
    (out / "map.json").write_text(json.dumps(page, separators=(",", ":")))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["start", "gate", "map", "again"])
    parser.add_argument("rest", nargs="*")
    parser.add_argument("--state", type=pathlib.Path, default=pathlib.Path("state.json"))
    parser.add_argument("--out", type=pathlib.Path, default=pathlib.Path("web/data"))
    given = parser.parse_args()

    if given.what == "start":
        given.state.write_text(json.dumps(start(*given.rest)))
        return
    state = json.loads(given.state.read_text())
    began = time.monotonic()
    agreed, frames, touched, same = controls(state, 20 if given.what == "gate" else 5)
    state["control"] = agreed
    if given.what == "gate":
        chosen = random.Random(1).sample(range(BLOCKS), 200)
    elif given.what == "again":
        chosen = [int(given.rest[0])]
    else:
        chosen = list(range(BLOCKS))
    poking = time.monotonic()
    results = every(state, chosen)
    print(json.dumps({
        "controls_identical": same, "tics_agreed": len(agreed), "outcomes": summary(results), "ran": len(results),
        "asked": len(chosen), "pokes_per_second": round(len(results) / (time.monotonic() - poking), 2),
        "median_seconds_each": round(statistics.median(one["seconds"] for one in results), 2) if results else None,
        "touched_pages": len(touched), "pages": MEMORY // 4096, "total_seconds": round(time.monotonic() - began),
    }, indent=2), flush=True)
    save(state, results, frames, touched, given.out)
    if given.what == "gate" and not same:
        sys.exit("gate: the controls are not identical")


if __name__ == "__main__":
    main()
