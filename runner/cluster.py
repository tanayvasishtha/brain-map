"""The few virtax operations Brain Map needs, through the vx command."""
from __future__ import annotations

import json
import subprocess

IMAGE = "docker.io/library/busybox:1.37"


class VxError(RuntimeError):
    pass


def vx(*words: str, stdin: bytes | None = None, timeout: float = 120) -> str:
    done = subprocess.run(["vx", *words], input=stdin, capture_output=True, timeout=timeout, check=False)
    if done.returncode:
        raise VxError(f"vx {' '.join(words[:3])}: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout.decode()


def vx_json(*words: str) -> dict:
    # Before any "--": what follows it is the machine's own command.
    end = words.index("--") if "--" in words else len(words)
    return json.loads(vx(*words[:end], "--json", *words[end:]))


def boot(memory: str) -> str:
    """The one machine that boots. All the others are copies of it."""
    disk = vx_json("disk", "from-image", IMAGE, "--name", "brain-map-source")["id"]
    vx("disk", "wait", disk)
    made = vx_json("machine", "create", disk, "--name", "brain-map-source", "--memory", memory, "--wait", "--", "sleep", "1000000")
    return made["id"]


def put(machine: str, path: str, data: bytes) -> None:
    vx("machine", "exec", machine, "--input", "--", "sh", "-c", f"cat > {path} && chmod 755 {path}", stdin=data, timeout=300)


def inside(machine: str, command: str) -> str:
    return vx("machine", "exec", machine, "--no-terminal", "--", "sh", "-c", command)


def capture(machine: str) -> tuple[str, str]:
    point = vx_json("machine", "capture", machine, "--name", "brain-map")["id"]
    vx("point", "wait", point)
    disks = vx_json("point", "get", point)["disks"]
    return point, next(disk["disk"] for disk in disks if disk["name"] == "boot")


def copy(point: str, disk: str, name: str) -> str:
    own = vx_json("disk", "copy", disk, "--name", name)["id"]
    vx("disk", "wait", own)
    return vx_json("machine", "create", own, "--point", point, "--name", name)["id"]


def phase(machine: str) -> str:
    return vx_json("machine", "get", machine)["phase"]


def remove(machine: str) -> None:
    try:
        vx("machine", "stop", machine, "--force", "--wait")
    except VxError:
        pass  # a copy that ended by itself is stopped already; remove says if it is not
    vx("machine", "remove", machine, "--disks", "boot")
