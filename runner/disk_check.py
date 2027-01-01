"""What diskcheck finds and repairs on a disk of virtax as released. Needs root: sudo -E python3 runner/disk_check.py PROGRAM

A machine writes known blocks. Then bits of them are changed in the server's files, in the pool, and
in both at once. Each time diskcheck looks, the machine reads, diskcheck repairs with the storage
server and the worker stopped, and the machine reads again. Needs TRIAL and STORAGE_UNIT, as disk.py does.
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
import time

import cluster
from disk import BLOCKS, POOL, RUN, STORE, UNIT, block, flip, here, places, read, say

PROGRAM = sys.argv[1]
WORKER = "virtax-worker"


def diskcheck(*options: str) -> dict[str, object]:
    began = time.monotonic()
    done = subprocess.run([PROGRAM, "--json", *options, STORE, POOL], capture_output=True, text=True, check=False, timeout=600)
    if done.returncode == 2:
        return {"exit": 2, "said": done.stderr.strip()[:300]}
    *found, sums = map(json.loads, done.stdout.splitlines())
    return {"exit": done.returncode, "seconds": round(time.monotonic() - began, 2), **sums, "disks": sorted({one["disk"] for one in found})}


def screen(*options: str) -> list[str]:
    """What a person sees: the first lines and the last ones."""
    lines = subprocess.run([PROGRAM, *options, STORE, POOL], capture_output=True, text=True, check=False, timeout=600).stdout.splitlines()
    return lines if len(lines) < 12 else [*lines[:3], f"... {len(lines) - 9} lines ...", *lines[-6:]]


def main() -> None:
    boot = cluster.vx_json("disk", "from-image", cluster.IMAGE, "--name", f"check-{RUN}")["id"]
    data = cluster.vx_json("disk", "create", "1G", "--name", f"checked-{RUN}")["id"]
    cluster.vx("disk", "wait", boot), cluster.vx("disk", "wait", data)
    machine = cluster.vx_json("machine", "create", boot, "--name", f"check-{RUN}", "--memory", "256M", "--block", f"data={data}:/data", "--wait", "--", "sleep", "1000000")["id"]
    # In small writes, each with its own checksum, as a database would.
    cluster.put(machine, "/data/known", b"".join(block(number) for number in range(BLOCKS)))
    cluster.inside(machine, "cp /data/known /tmp/known && rm /data/known && sync && dd if=/tmp/known of=/data/known bs=4096 oflag=direct 2>&1 | tail -1")
    say("before any damage, the machine reads", read(machine, set()))
    say("while the machine writes, diskcheck says", busy(machine))
    time.sleep(20)  # for the push to the pool
    say("nothing damaged", diskcheck())
    say("repair under a running server", diskcheck("--repair"))

    chance = random.Random(2)
    numbers = chance.sample(range(BLOCKS), BLOCKS)
    for name, hit, copies in (("the server's copy", set(numbers[:500]), 1), ("the pool's copy", set(numbers[500:1000]), 2), ("both copies, in different bits", set(numbers[1000:1500]), 3)):
        # Found before either is damaged. A block that was written twice lies there twice.
        where = ({} if copies == 2 else here()) | ({} if copies == 1 else {POOL: places(POOL)})
        for path, blocks in where.items():
            for number in hit & blocks.keys():
                for at in blocks[number]:
                    flip(path, at, chance)
        say(f"500 blocks damaged in {name}", diskcheck())
        say("on the screen", screen())
        say("the machine reads", read(machine, hit))
        # The worker has the pool open too. Machines go on without either.
        subprocess.run(["systemctl", "stop", WORKER, UNIT], check=True)
        say("repaired", diskcheck("--repair") if copies > 1 else screen("--repair"))
        subprocess.run(["systemctl", "start", UNIT, WORKER], check=True)
        time.sleep(15)
        say("diskcheck again", diskcheck())
        say("the machine reads", read(machine, hit))
        say("whole in each", {"server": len(set().union(*here().values())), "pool": len(places(POOL))})


def busy(machine: str) -> dict[str, int]:
    """Checks again and again while the machine writes: none of it may be called damage."""
    writer = subprocess.Popen(["vx", "machine", "exec", machine, "--no-terminal", "--", "sh", "-c", "for i in 1 2 3 4 5 6; do dd if=/dev/urandom of=/data/busy bs=64k count=3000 conv=fsync; rm /data/busy; done"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    looks, called = 0, 0
    began = time.monotonic()
    while writer.poll() is None and time.monotonic() - began < 60:
        told = diskcheck()
        looks, called = looks + 1, called + (told["exit"] != 0)
    writer.wait(timeout=300)
    return {"looks": looks, "that called something damaged": called, "MiB checked in the last": int(told.get("bytes", 0)) >> 20}


main()
