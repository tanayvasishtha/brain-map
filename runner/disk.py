"""What virtax says when a bit of a disk goes bad under it. Needs root: sudo -E python3 runner/disk.py

Writes known blocks to a disk from inside a machine, changes one bit in some of them in the
storage server's own files, and compares what the machine then reads.
"""
from __future__ import annotations

import collections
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
STORE = Path("/var/lib/virtax/storage")
POOL = Path("/var/lib/virtax/pool.img")
MARK = b"BRAINMAP"


def block(number: int) -> bytes:
    return MARK + number.to_bytes(8, "little") + random.Random(number).randbytes(BLOCK - 16)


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
    for number in range(BLOCKS):
        got = done.stdout[number * BLOCK : (number + 1) * BLOCK]
        side = "hit" if number in hit else "not hit"
        seen[f"{side}: " + ("right" if got == block(number) else "zeros" if not any(got) else "wrong")] += 1
    return {**seen, "errors told": told, "bytes": len(done.stdout)}


def say(what: str, value: object) -> None:
    print(json.dumps({what: value}), flush=True)


def main() -> None:
    boot = cluster.vx_json("disk", "from-image", cluster.IMAGE, "--name", "trial")["id"]
    data = cluster.vx_json("disk", "create", "1G", "--name", "known")["id"]
    cluster.vx("disk", "wait", boot), cluster.vx("disk", "wait", data)
    machine = cluster.vx_json("machine", "create", boot, "--name", "trial", "--memory", "256M", "--block", f"data={data}:/data", "--wait", "--", "sleep", "1000000")["id"]
    say("mounted", cluster.inside(machine, "mount | grep /data"))
    cluster.put(machine, "/data/known", b"".join(block(number) for number in range(BLOCKS)))
    say("before any damage", read(machine, set()))
    time.sleep(20)  # for the push to the pool

    found = {path: where for path in STORE.rglob("*") if path.is_file() and (where := places(path))}
    say("files with known blocks", {str(path): len(where) for path, where in found.items()})
    pooled = places(POOL)
    say("in the pool", len(pooled))

    chance = random.Random(1)
    hit = set(chance.sample(range(BLOCKS), HIT))
    for path, where in found.items():
        for number in hit & where.keys():
            for at in where[number]:
                flip(path, at, chance)
    say("the worker's copy is damaged", read(machine, hit))
    say("whole in the pool", len(places(POOL)))

    point = cluster.vx_json("machine", "capture", machine, "--name", "trial")["id"]
    cluster.vx("point", "wait", point)
    disks = {disk["name"]: disk["disk"] for disk in cluster.vx_json("point", "get", point)["disks"]}
    say("disks of the point", disks)
    own = {name: cluster.vx_json("disk", "copy", disk, "--name", f"again-{name}")["id"] for name, disk in disks.items()}
    for disk in own.values():
        cluster.vx("disk", "wait", disk)
    more = [word for name, disk in own.items() if name != "boot" for word in ("--block", f"{name}={disk}:/data")]
    try:
        other = cluster.vx_json("machine", "create", own["boot"], "--point", point, "--name", "again", *more)["id"]
        time.sleep(5)
        say("a new machine from the point", read(other, hit))
    except cluster.VxError as error:
        say("a new machine from the point", str(error))


main()
