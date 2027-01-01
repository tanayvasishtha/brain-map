"""What a change to the storage server costs. Needs root: sudo -E python3 runner/disk_cost.py

Times reads and writes from inside a machine: the first read after a restart of the storage
server, when it has to learn its checksums, later ones, and writes. TRIAL and STORAGE_UNIT as for disk.py.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import time
from pathlib import Path

import cluster

RUN, UNIT = os.environ["TRIAL"], os.environ["STORAGE_UNIT"]
ROUNDS = 7
BIG = "dd if=/data/big of=/dev/null bs=1M"
SMALL = "dd if=/data/small of=/dev/null bs=1M"  # the same read, of data that was written 4 KiB at a time


def main() -> None:
    boot = cluster.vx_json("disk", "from-image", cluster.IMAGE, "--name", f"cost-{RUN}")["id"]
    data = cluster.vx_json("disk", "create", "4G", "--name", f"cost-data-{RUN}")["id"]
    cluster.vx("disk", "wait", boot), cluster.vx("disk", "wait", data)
    machine = cluster.vx_json("machine", "create", boot, "--name", f"cost-{RUN}", "--memory", "256M", "--block", f"data={data}:/data", "--wait", "--", "sleep", "1000000")["id"]
    took: dict[str, list[float]] = {}

    def time_of(what: str, command: str, before: str = "true") -> None:
        # The machine's own clock: what it takes to start a command in it is left out. An error ends the run.
        said = cluster.inside(machine, f"set -e; {before}; sync; echo 3 > /proc/sys/vm/drop_caches; a=$(cut -d' ' -f1 /proc/uptime); {command}; b=$(cut -d' ' -f1 /proc/uptime); echo $a $b")
        began, ended = map(float, said.split()[-2:])
        took.setdefault(what, []).append(round(ended - began, 2))

    # Random, since zeros could be stored as none, and read into memory before the clock starts.
    # Each command in a machine has its own mounts, so this is done in the same one.
    cluster.inside(machine, "dd if=/dev/urandom of=/data/seed bs=1M count=64")
    load = "mkdir -p /r; mount -t tmpfs none /r; cat /data/seed > /r/64"
    try:
        cluster.inside(machine, f"set -e; {load}; dd if=/r/64 of=/data/try bs=4k count=8 oflag=direct")
        past = "oflag=direct"
    except cluster.VxError as error:
        # Each write then waits until it is on the disk, so that small ones stay small.
        print(f"no direct writes here, so the disk is mounted to write at once: {error}", flush=True)
        load += "; mount -o remount,sync /data"
        past = ""
    for _ in range(ROUNDS):
        time_of("write 512 MiB, 1 MiB at a time", f"for i in 0 1 2 3 4 5 6 7; do dd if=/r/64 of=/data/big bs=1M seek=$((i * 64)) conv=notrunc {past}; done", load)
        time_of("write 64 MiB, 4 KiB at a time", f"dd if=/r/64 of=/data/small bs=4k conv=notrunc {past}", load)
    time.sleep(20)
    for _ in range(ROUNDS):
        subprocess.run(["systemctl", "restart", UNIT], check=True)
        time.sleep(8)
        time_of("first read of 512 MiB after a restart", BIG)
        time_of("first read of 64 MiB of small writes after a restart", SMALL)
        time_of("later read of 512 MiB", BIG)
        time_of("later read of 64 MiB of small writes", SMALL)
    pid = subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", UNIT], capture_output=True, text=True, check=True).stdout.strip()
    memory = int(re.search(r"VmRSS:\s+(\d+)", Path(f"/proc/{pid}/status").read_text())[1])
    print(json.dumps({"median seconds": {what: statistics.median(times) for what, times in took.items()}, "all": took, "server's memory, KiB": memory}, indent=1), flush=True)
    cluster.remove(machine)


main()
