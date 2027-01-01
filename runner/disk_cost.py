"""What a change to the storage server costs. Needs root: sudo -E python3 runner/disk_cost.py PLAIN CHANGED

PLAIN and CHANGED are two builds of virtax-worker from the same source, without and with the change.
They take turns on one cluster, one disk and the same files, and disk_cost.c times them from inside
a machine. STORAGE_UNIT is the storage server's unit, which must start /usr/local/bin/virtax-storage-trial.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cluster

UNIT, OUT = os.environ["STORAGE_UNIT"], os.environ["OUT"]
SERVER = Path("/usr/local/bin/virtax-storage-trial")
ROUNDS = 8
BUILDS = dict(zip(("virtax 0.1.30", "with the change"), sys.argv[1:3], strict=True))
STEPS = (
    ("first read of 512 MiB after a start, s", "read /data/big 512"),
    ("first read of 64 MiB of 4 KiB writes after a start, s", "read /data/small 64"),
    ("read 512 MiB, s", "read /data/big 512"),
    ("read 64 MiB of 4 KiB writes, s", "read /data/small 64"),
    ("4 KiB reads at random from the 512 MiB, µs", "pick /data/big 20000"),
    ("4 KiB reads at random from the 4 KiB writes, µs", "pick /data/small 20000"),
    ("write 512 MiB, s", "write /data/big 512"),
    ("4 KiB writes at random, µs", "put /data/small 5000"),
)


def start(build: str) -> None:
    new = SERVER.with_suffix(".new")
    shutil.copyfile(build, new)
    new.chmod(0o755)
    new.rename(SERVER)  # the old one may be running
    subprocess.run(["systemctl", "restart", UNIT], check=True)
    time.sleep(8)
    pid = subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", UNIT], capture_output=True, text=True, check=True).stdout.strip()
    if Path(f"/proc/{pid}/exe").resolve() != SERVER:
        sys.exit(f"{UNIT} does not run {SERVER}")


def memory() -> int:
    pid = subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", UNIT], capture_output=True, text=True, check=True).stdout.strip()
    return int(re.search(r"VmRSS:\s+(\d+)", Path(f"/proc/{pid}/status").read_text())[1])


def main() -> None:
    boot = cluster.vx_json("disk", "from-image", cluster.IMAGE, "--name", "cost")["id"]
    data = cluster.vx_json("disk", "create", "4G", "--name", "cost-data")["id"]
    cluster.vx("disk", "wait", boot), cluster.vx("disk", "wait", data)
    machine = cluster.vx_json("machine", "create", boot, "--name", "cost", "--memory", "256M", "--block", f"data={data}:/data", "--wait", "--", "sleep", "1000000")["id"]
    with tempfile.TemporaryDirectory() as place:
        tool = Path(place, "cost")
        subprocess.run(["cc", "-O2", "-static", "-o", tool, Path(__file__).with_suffix(".c")], check=True)
        cluster.put(machine, "/data/cost", tool.read_bytes())
    took: dict[str, dict[str, list[list[float]]]] = {build: {} for build in BUILDS}
    kept: dict[str, list[int]] = {build: [] for build in BUILDS}
    # The small file is laid out by 4 KiB writes: as many at random as it has blocks would miss a third.
    cluster.inside(machine, "set -e; chmod +x /data/cost; /data/cost write /data/big 512; dd if=/dev/urandom of=/data/seed bs=1M count=64; dd if=/data/seed of=/data/small bs=4k oflag=direct; sync")
    time.sleep(20)
    for turn in range(ROUNDS):
        for name in list(BUILDS) if turn % 2 == 0 else reversed(BUILDS):
            start(BUILDS[name])
            for what, command in STEPS:
                said = [float(number) for number in cluster.inside(machine, f"/data/cost {command}").split()]
                took[name].setdefault(what, []).append(said)
            kept[name].append(memory())
            time.sleep(5)  # what was written goes to the pool
    medians = {name: {what: [round(statistics.median(column), 4) for column in zip(*rows)] for what, rows in all_.items()} for name, all_ in took.items()}
    for what, _ in STEPS:
        print(what, *(f"{name}: {' / '.join(map(str, medians[name][what]))}" for name in BUILDS), sep="  ", flush=True)
    Path(OUT).write_text(json.dumps({"rounds": ROUNDS, "medians": medians, "all": took, "server's memory, KiB": kept}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    cluster.remove(machine)


main()
