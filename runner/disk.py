"""What virtax says when a bit of a disk goes bad under it. Needs root: sudo -E python3 runner/disk.py

Writes known blocks to a disk from inside a machine, changes one bit in some of them in the
storage server's own files, and compares what the machine then reads. Needs TRIAL, a number of its own for each run on one
cluster, and STORAGE_UNIT, the systemd unit of the storage server. PATROL is how long damage in
the pool alone is given to be found. OUT is a file for what became
of every block: r right, w wrong, e refused with an error.
"""
from __future__ import annotations

import collections
import itertools
import json
import os
import random
import subprocess
import time
from pathlib import Path

import cluster

BLOCK = 4096
BLOCKS = 2000
HIT = 500
FEW = 100
STORE = Path("/var/lib/virtax/storage")
POOL = Path("/var/lib/virtax/pool.img")
RUN = os.environ["TRIAL"]  # each trial has its own blocks and names
MARK = f"BRAIN{RUN:>3}".encode()
UNIT = os.environ["STORAGE_UNIT"]
PATROL = float(os.environ.get("PATROL", 30))  # the most seconds to wait for the pool to be put right


def block(number: int) -> bytes:
    return MARK + number.to_bytes(8, "little") + random.Random(f"{RUN} {number}").randbytes(BLOCK - 16)


def places(path: Path) -> dict[int, list[int]]:
    """Where each known block lies whole in this file."""
    found: dict[int, list[int]] = collections.defaultdict(list)
    size, at = path.stat().st_size, 0
    with path.open("rb") as file:
        while at < size:
            try:
                start = os.lseek(file.fileno(), at, os.SEEK_DATA)
            except OSError:
                break
            end = os.lseek(file.fileno(), start, os.SEEK_HOLE)
            start -= start % BLOCK
            while start < end:
                data = os.pread(file.fileno(), min(16 << 20, end - start), start)
                if not data:
                    break
                here = data.find(MARK)
                while here >= 0:
                    number = int.from_bytes(data[here + 8 : here + 16], "little")
                    if here % 512 == 0 and number < BLOCKS and data[here : here + BLOCK] == block(number):
                        found[number].append(start + here)
                    here = data.find(MARK, here + 1)
                start += len(data)
            at = end
    return found


def flip(path: Path, at: int, chance: random.Random) -> None:
    with path.open("r+b", buffering=0) as file:
        where = at + 16 + chance.randrange(BLOCK - 16)
        old = os.pread(file.fileno(), 1, where)[0]
        os.pwrite(file.fileno(), bytes([old ^ (1 << chance.randrange(8))]), where)
        os.fsync(file.fileno())


def read(machine: str, hit: set[int]) -> dict[str, int]:
    """Reads the blocks again in the machine, past its own cache."""
    done = subprocess.run(
        ["vx", "machine", "exec", machine, "--no-terminal", "--", "sh", "-c",
         "sync; echo 3 > /proc/sys/vm/drop_caches; dd if=/data/known bs=4096 conv=noerror,sync"],
        capture_output=True, timeout=200, check=False)
    told = done.stderr.decode(errors="replace").count("error")
    seen: collections.Counter[str] = collections.Counter()
    became = ""
    for number in range(BLOCKS):
        got = done.stdout[number * BLOCK : (number + 1) * BLOCK]
        # dd puts zeros where a read failed, and the blocks themselves are never zeros.
        now = "right" if got == block(number) else "wrong" if any(got) else "error"
        became += now[0]
        seen[("damaged" if number in hit else "not damaged") + ": " + now] += 1
    reads.append(became)
    return {**seen, "errors told": told, "bytes": len(done.stdout)}


reads: list[str] = []


def say(what: str, value: object) -> None:
    print(json.dumps({what: value}), flush=True)


def here() -> dict[Path, dict[int, list[int]]]:
    """The storage server's own files with known blocks in them, and where."""
    return {path: where for path in STORE.rglob("*") if path.is_file() and (where := places(path))}


def restart() -> None:
    subprocess.run(["systemctl", "restart", UNIT], check=True)
    time.sleep(15)


def main() -> None:
    boot = cluster.vx_json("disk", "from-image", cluster.IMAGE, "--name", f"trial-{RUN}")["id"]
    data = cluster.vx_json("disk", "create", "1G", "--name", f"known-{RUN}")["id"]
    cluster.vx("disk", "wait", boot), cluster.vx("disk", "wait", data)
    machine = cluster.vx_json("machine", "create", boot, "--name", f"trial-{RUN}", "--memory", "256M", "--block", f"data={data}:/data", "--wait", "--", "sleep", "1000000")["id"]
    say("mounted", cluster.inside(machine, "mount | grep /data"))
    cluster.put(machine, "/data/known", b"".join(block(number) for number in range(BLOCKS)))
    say("before any damage", read(machine, set()))
    time.sleep(20)  # for the push to the pool

    chance = random.Random(1)
    numbers = iter(chance.sample(range(BLOCKS), BLOCKS))
    first, second, pooled, both = (set(itertools.islice(numbers, size)) for size in (HIT, HIT, HIT // 2, FEW))

    def whole() -> dict[str, int]:
        return {"server": len(set().union(*here().values())), "pool": len(places(POOL))}

    def damage(files: dict[Path, dict[int, list[int]]], hit: set[int]) -> None:
        for path, blocks in files.items():
            for number in hit & blocks.keys():
                for at in blocks[number]:
                    flip(path, at, chance)

    say("whole before any damage", whole())
    damage(here(), first)
    say("read", read(machine, first))
    say("whole after the read", whole())

    restart()
    damage(here(), second)
    say("read after a restart and more damage", read(machine, first | second))
    say("whole after the read", whole())

    # Damage in the pool alone is not seen by any read. Then, later, the server's copy goes too.
    damage({POOL: places(POOL)}, pooled)
    began = time.monotonic()
    while time.monotonic() - began < PATROL and len(places(POOL)) < BLOCKS:
        time.sleep(10)
    seconds, kept = round(time.monotonic() - began), places(POOL)
    say("whole some minutes after damage to the pool's copy", {**whole(), "seconds": seconds})
    damage(here(), pooled)
    say("read after the server's copy was damaged too", read(machine, first | second | pooled))

    point = cluster.vx_json("machine", "capture", machine, "--name", f"trial-{RUN}")["id"]
    cluster.vx("point", "wait", point)
    disks = {disk["name"]: disk["disk"] for disk in cluster.vx_json("point", "get", point)["disks"]}
    own = {name: cluster.vx_json("disk", "copy", disk, "--name", f"again-{RUN}-{name}")["id"] for name, disk in disks.items()}
    for disk in own.values():
        cluster.vx("disk", "wait", disk)
    other = cluster.vx_json("machine", "create", own["boot"], "--point", point, "--name", f"again-{RUN}", "--block", f"data={own['data']}:/data")["id"]
    time.sleep(5)
    say("read by a new machine from the point", read(other, first | second | pooled))

    damage(here(), both)
    damage({POOL: places(POOL)}, both)
    say("read with both copies damaged at once", read(machine, first | second | pooled | both))
    if out := os.environ.get("OUT"):
        names = ["before", "damaged", "restarted", "patrolled", "copied", "both"]
        hits = {"first": sorted(first), "second": sorted(second), "pool": sorted(pooled), "both": sorted(both)}
        Path(out).write_text(json.dumps({"hits": hits, "reads": dict(zip(names, reads, strict=True)),
            # Whether the pool had each block whole before the server's copy of it was damaged.
            "pool": "".join("r" if number in kept else "w" for number in range(BLOCKS)), "seconds": seconds}))


if __name__ == "__main__":
    main()
