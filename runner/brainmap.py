#!/usr/bin/env python3
"""Brain Map's runner.

  brainmap.py start  GUEST [FILE]      boot the source, let the program run, capture it
  brainmap.py gate                     the go or no-go test: 20 controls, then samples of
                                       pages at four sizes of damage, and unused pages
  brainmap.py map    [COUNT]           damage every page the machine uses, once, or a sample
  brainmap.py again  PAGE              one page again, from the same instant
  brainmap.py guard  [COUNT]           every page in use twice, with the guard and without it

--damage BYTES wrecks less than a whole page, and --places N wrecks each page in N places,
one copy for each.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import itertools
import json
import pathlib
import random
import statistics
import subprocess
import sys
import time

import classify
import clips
import cluster
import held

ROOT = pathlib.Path("/run/brainmap")
MEMORY = 128 << 20
PAGE = 4096
RUN_MS = 2000
WARM_UP_S = 14  # well past the screen wipe, with monsters on screen
AT_ONCE = 6
GIVE_UP = 60  # copies lost in a row: the server is not well, and asking on will not help

serial = itertools.count(int(time.time() * 1000))


def block_of(name: str) -> int | None:
    return int(name[1:].split("-")[0]) if name.startswith("b") else None


def spot(block: int, damage: int, places: int = 1) -> int:
    """Where a block's damage goes: always the same place for the same block. A page has
    `places` blocks, each with a stretch of its own."""
    page, place = divmod(block, places)
    stretch = PAGE // places
    return page * PAGE + place * stretch + random.Random(block).randrange(stretch - damage + 1)


def ask(state: dict, block: int | None, touched: bool) -> None:
    """Leaves one job for the next copy that starts, whichever it is."""
    number = next(serial)
    name = f"{'control' if block is None else f'b{block}'}-{number}"
    at, length = (0, 0) if block is None else (spot(block, state["damage"], state["places"]), state["damage"])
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
                gone = cluster.phase(machine) in ("stopped", "failed")
                if not gone and time.monotonic() - began > 60:
                    raise TimeoutError(f"{machine} runs and was not watched")  # says nothing about the damage
                if gone:
                    # Its vmm is gone, and the watch with it. The claim still says which block did it.
                    name = claimed.read_text().split()[0]
                    return {"block": block_of(name), "outcome": classify.MACHINE, "wrong": None, "report": classify.Report(job=name),
                            "clip": {}, "seconds": time.monotonic() - began}
        report = classify.parse(report_file.read_text())
        clip = clips.frames(frames_file.read_bytes())
        numbers = classify.steady(report.first, list(clip))
        clip = {numbers[tic]: frame for tic, frame in clip.items()}
        report.frames = {numbers[tic]: digest for tic, digest in report.frames.items()}
        alive = cluster.phase(machine) == "running"
        kind, wrong = classify.outcome(report, state.get("control", {}), RUN_MS, alive), None
        if state["program"] == "bank":
            kind, wrong = classify.money(kind, report, classify.answers(clip), state.get("right", {}))
        block = block_of(report.job)
        if block is not None and kind == classify.SAME and wrong is None:
            clip = {}  # 4 MB that nobody will watch: thousands of them fill the server
        return {
            "block": block,
            "outcome": kind,
            "wrong": wrong,
            "report": report,
            "clip": clip,
            "seconds": time.monotonic() - began,
        }
    finally:
        for file in (report_file, frames_file, claimed):
            file.unlink(missing_ok=True)
        cluster.remove(machine)


def many(state: dict, blocks: list[int | None], **options) -> list[dict]:
    results, lost = [], 0
    with concurrent.futures.ThreadPoolExecutor(state.get("at_once", AT_ONCE)) as pool:
        waiting = [pool.submit(job, state, block, **options) for block in blocks]
        for done in concurrent.futures.as_completed(waiting):
            try:
                results.append(done.result())
                lost = 0
            except (cluster.VxError, OSError, ValueError, subprocess.TimeoutExpired) as error:
                print(f"skipped: {error}", file=sys.stderr)
                lost += 1
                if lost == GIVE_UP:
                    print(f"gave up: {lost} copies in a row were lost", file=sys.stderr)
                    pool.shutdown(wait=False, cancel_futures=True)
                    break
                continue
            if len(results) % 50 == 0:
                print(f"{len(results)}/{len(blocks)}", file=sys.stderr)
    return results


def start(guest: str, wad: str | None = None) -> dict:
    for part in ("jobs", "claimed", "done"):
        (ROOT / part).mkdir(parents=True, exist_ok=True)
    source = cluster.boot("128M")
    cluster.put(source, "/guest", pathlib.Path(guest).read_bytes())
    if wad:
        cluster.put(source, "/freedoom1.wad", pathlib.Path(wad).read_bytes())
    cluster.inside(source, f"setsid /guest {'/freedoom1.wad' if wad else ''} > /said 2>&1 < /dev/null & sleep 1")
    _, address, program = cluster.inside(source, "cat /said").split()[:3]
    header = int(address, 16)
    if header == 0:
        sys.exit("the guest may not read physical addresses: it needs CAP_SYS_ADMIN")
    names = [subprocess.run(["nm", "-S", guest], capture_output=True, text=True, check=True).stdout,
             cluster.inside(source, "cat /proc/kallsyms || true"), cluster.inside(source, "cat /proc/iomem")]
    cluster.inside(source, "mkfifo /held")
    time.sleep(WARM_UP_S)
    # The game is the child of the process that watches it. It answers between two frames.
    told = cluster.inside(source, "kill -USR1 $(pgrep -P $(pgrep -o guest)) && cat /held")
    point, disk = cluster.capture(source)
    cluster.remove(source)
    return {"point": point, "disk": disk, "header": header, "program": program,
            "held": held.read(told, *names, NAMES[program])}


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


NAMES = {"doom": "Doom", "bank": "The bank"}


def summary(results: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for one in results:
        counts[one["outcome"]] = counts.get(one["outcome"], 0) + 1
    return counts


def by_owner(state: dict, results: list[dict]) -> dict:
    """The outcomes again, for the game's pages, Linux's and the rest."""
    parts: dict[str, list[dict]] = {}
    for one in results:
        parts.setdefault(state["held"].get(str(one["block"] // state["places"]), ["unknown"])[0], []).append(one)
    return {owner: summary(some) for owner, some in sorted(parts.items())}


def save(state: dict, results: list[dict], frames: dict[int, bytes], touched: list[int], out: pathlib.Path) -> None:
    (out / "clips").mkdir(parents=True, exist_ok=True)
    (out / "clips" / "control.gz").write_bytes(clips.pack(frames, {}))
    rows, last = [], []
    for one in sorted(results, key=lambda one: one["block"]):
        report = one["report"]
        if one["outcome"] != classify.SAME:
            (out / "clips" / f"{one['block']}.gz").write_bytes(clips.pack(one["clip"], frames))
            last.append(clips.last(one["clip"], frames))
        signal, said = classify.cause(report)
        owner, what = state["held"].get(str(one["block"] // state["places"]), ["", ""])
        row = {
            "block": one["block"],
            "at": spot(one["block"], state["damage"], state["places"]),
            "owner": owner,
            "held": what,
            "outcome": one["outcome"],
            "wrong": one["wrong"],
            "differs": classify.first_difference(report, state["control"]),
            "first": report.first,
            "heart": report.last_heart_ms,
            "frame": report.last_frame_ms,
            "signal": signal,
            "said": said,
        }
        if one["wrong"] is not None:  # its last wrong answer, and what was right
            given = classify.answers(one["clip"])
            last_tic = max(tic for tic in given if tic in state["right"] and given[tic] != state["right"][tic])
            row["sums"] = [given[last_tic][0], state["right"][last_tic][0]]
            row["off"] = [name for name, one, other in zip(("money", "accounts", "names"), given[last_tic], state["right"][last_tic]) if one != other]
            if "names" in row["off"] and (who := classify.changed_name(one["clip"][last_tic])):
                row["who"] = who
        rows.append(row)
    (out / "clips" / "wall.gz").write_bytes(clips.wall(last))
    page = {
        "sample": False, "program": state["program"], "places": state["places"], "memory": MEMORY, "used": len(touched), "damage": state["damage"], "run_ms": RUN_MS, "blocks": rows,
    }
    (out / "map.json").write_text(json.dumps(page, separators=(",", ":")))


def gate(state: dict, touched: list[int]) -> dict:
    """What each size of damage does to pages in use, and that unused pages do not matter."""
    chance = random.Random(1)
    some = sorted(chance.sample(touched, 120))
    unused = sorted(chance.sample(sorted(set(range(MEMORY // PAGE)) - set(touched)), 100))
    found = {str(size): summary(every(state | {"damage": size}, some)) for size in (1, 16, 256, 4096)}
    return found | {"unused, 4096": summary(every(state | {"damage": 4096}, unused))}


def repeated(state: dict, results: list[dict], count: int) -> dict:
    """Some pages again. How many end the same way, and how many draw the same frames throughout?"""
    first = {one["block"]: one for one in random.Random(2).sample(results, min(count, len(results)))}
    second = every(state, list(first))
    pairs = [(first[one["block"]], one) for one in second]
    return {
        "pages": len(pairs),
        "same_outcome": sum(one["outcome"] == other["outcome"] for one, other in pairs),
        "same_picture": sum(classify.same_picture(one["report"], other["report"]) for one, other in pairs),
        "differed": [
            {"page": one["block"], "outcomes": [one["outcome"], other["outcome"]],
             "tics": [len(one["report"].frames), len(other["report"].frames)],
             "from": classify.first_difference(one["report"], other["report"].frames)}
            for one, other in pairs
            if one["outcome"] != other["outcome"] or not classify.same_picture(one["report"], other["report"])
        ],
    }


def guard(state: dict, on: bool, touched: list[int] = (), rest_us: int = 0) -> None:
    """Turns the guard on or off for machines that start from now on."""
    # Renamed into place: a vmm asks for the one while it starts, and reads the other.
    for name, text in (("hot", " ".join(map(str, touched))), ("guard", str(rest_us))):
        if on:
            (ROOT / f".{name}").write_text(text)
            (ROOT / f".{name}").rename(ROOT / name)
        else:
            (ROOT / name).unlink(missing_ok=True)
    many(state, [None] * 2 * AT_ONCE)  # uses up the vmms that virtax made ahead


def guarded(state: dict, touched: list[int], chosen: list[int], frames: dict[int, bytes], out: pathlib.Path) -> dict:
    """Every page with the guard and without, from one capture. First whether the guard leaves undamaged copies alone."""
    fewer = state | {"at_once": 3}  # each guard keeps a processor busy
    guard(fewer, True, touched)
    left = many(fewer, [None] * 40)
    alone = {
        "ran": len(left),
        "put_right": sum(len(one["report"].mended) for one in left),
        "same": sum(one["outcome"] == classify.SAME for one in left),
        "had_a_guard": sum(bool(one["report"].guard) for one in left),
        "guarded": statistics.median(one["report"].guard[0] for one in left),
        "passes_a_second": round(statistics.median(one["report"].guard[1] for one in left) * 1000 / RUN_MS),
        "unsure": statistics.median(one["report"].guard[2] for one in left),
        "late": sum(one["report"].guard[3] for one in left),
        "put_off": sum(one["report"].guard[4] for one in left),
    }
    print(json.dumps({"undamaged": alone}), flush=True)
    with_guard = {one["block"]: one for one in every(fewer, chosen)}
    guard(state, False)
    without = {one["block"]: one for one in every(state, chosen)}
    rows, moved = [], {}
    for block in sorted(with_guard.keys() & without.keys()):
        one, other = with_guard[block], without[block]
        owner, what = state["held"].get(str(block // state["places"]), ["", ""])
        found = [when for at, when in one["report"].mended if at // PAGE == block // state["places"]]
        elsewhere = len(one["report"].mended) - len(found)
        rows.append({"block": block, "guard": bool(one["report"].guard), "owner": owner, "held": what, "without": other["outcome"], "with": one["outcome"], "after_us": found[0] if found else None,
                     "let_go": {None: "", True: "unsure", False: "written"}[one["report"].let_go.get(block // state["places"])], "heart": one["report"].last_heart_ms, "passes": (one["report"].guard + [0, 0])[1], "elsewhere": elsewhere, "late": (one["report"].guard + [0] * 5)[3], "put_off": (one["report"].guard + [0] * 5)[4]})
        pair = f"{other['outcome']} > {one['outcome']}"
        moved[pair] = moved.get(pair, 0) + 1
    times = sorted(row["after_us"] for row in rows if row["after_us"] is not None)
    parts: dict[str, dict[str, int]] = {}
    for row in rows:
        part = parts.setdefault(f"{row['owner']}: {row['held'].split(':')[0]}", {"pages": 0, "hurt": 0, "hurt_with_guard": 0})
        part["pages"] += 1
        part["hurt"] += row["without"] != classify.SAME
        part["hurt_with_guard"] += row["with"] != classify.SAME
    (out / "clips").mkdir(parents=True, exist_ok=True)
    (out / "clips" / "control.gz").write_bytes(clips.pack(frames, {}))
    for row in rows:
        for name, ran in (("without", without), ("with", with_guard)):
            if row[name] != classify.SAME:  # the others drew what the control drew
                (out / "clips" / f"{row['block']}-{name}.gz").write_bytes(clips.pack(ran[row["block"]]["clip"], frames))
    (out / "guard.json").write_text(json.dumps({"undamaged": alone, "pages": rows}, separators=(",", ":")))
    return {"without": summary(list(without.values())), "with": summary(list(with_guard.values())), "moved": moved,
            "put_right": len(times), "after_us": {"median": times[len(times) // 2], "99th": times[len(times) * 99 // 100], "last": times[-1]} if times else {},
            "put_right_elsewhere": sum(row["elsewhere"] for row in rows), "late": sum(row["late"] for row in rows), "put_off": sum(row["put_off"] for row in rows), "parts": dict(sorted(parts.items(), key=lambda part: -part[1]["hurt"])[:30])}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["start", "gate", "map", "again", "guard"])
    parser.add_argument("rest", nargs="*")
    parser.add_argument("--damage", type=int, default=PAGE)
    parser.add_argument("--places", type=int, default=1)
    parser.add_argument("--state", type=pathlib.Path, default=pathlib.Path("state.json"))
    parser.add_argument("--out", type=pathlib.Path, default=pathlib.Path("web/data"))
    given = parser.parse_args()

    if given.what == "start":
        given.state.write_text(json.dumps(start(*given.rest)))
        return
    if PAGE % given.places or not 0 < given.damage <= PAGE // given.places:
        parser.error("the places must divide a page evenly, and the damage must fit in one")
    state = json.loads(given.state.read_text()) | {"damage": given.damage, "places": given.places}
    began = time.monotonic()
    for name in ("guard", "hot"):
        (ROOT / name).unlink(missing_ok=True)
    agreed, frames, touched, same = controls(state, 20 if given.what == "gate" else 5)
    state |= {"control": agreed, "right": classify.answers(frames)}
    known = {"controls_identical": same, "tics_agreed": len(agreed), "pages_used": len(touched), "pages": MEMORY // PAGE}
    if given.what == "gate":
        print(json.dumps(known | {"outcomes": gate(state, touched)}, indent=2))
        if not same:
            sys.exit("gate: the controls are not identical")
        return
    chosen = [page * given.places + place for page in touched for place in range(given.places)]
    if given.what == "again":
        chosen = [int(page) for page in given.rest]
    elif given.rest:
        chosen = sorted(random.Random(3).sample(chosen, int(given.rest[0])))
    if given.what == "guard":
        print(json.dumps(known | {"guard": guarded(state, touched, chosen, frames, given.out)}, indent=2))
        return
    results = every(state, chosen)
    print(json.dumps(known | {
        "outcomes": summary(results), "by_owner": by_owner(state, results), "ran": len(results), "asked": len(chosen), "damage": given.damage, "places": given.places,
        "wrong_first": sum(one["wrong"] is not None for one in results),
        "median_seconds_each": round(statistics.median(one["seconds"] for one in results), 2),
        "total_seconds": round(time.monotonic() - began),
    }, indent=2), flush=True)
    save(state, results, frames, touched, given.out)
    if given.what == "map":
        print(json.dumps({"repeated": repeated(state, results, 100)}, indent=2))


if __name__ == "__main__":
    main()
