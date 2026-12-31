#!/usr/bin/env python3
"""Preview data for the page, without virtax: damages the game's own process.

    tests/preview.py GUEST WAD OUT

The page marks this data as a preview. It has no kernel in it, so nothing here
says anything about how Linux dies.
"""
import concurrent.futures
import json
import os
import pathlib
import random
import subprocess
import sys
import tempfile
import threading

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "runner"))
import clips  # noqa: E402

FRAME, BLOCK, DAMAGE, WARM, WATCH = clips.FRAME, 32 << 10, 256, 420, 70
MOST = 256  # blocks tried, spread evenly over the process


def writable(pid):
    for line in open(f"/proc/{pid}/maps"):
        span, rights, *rest = line.split()
        if "w" in rights and "s" not in rights and "[v" not in line:
            low, high = (int(end, 16) for end in span.split("-"))
            yield from ((at, min(BLOCK, high - at)) for at in range(low, high, BLOCK))


def run(guest, wad, target=None):
    with tempfile.TemporaryDirectory() as folder:
        pipe = os.path.join(folder, "p")
        os.mkfifo(pipe)
        game = subprocess.Popen(["setarch", "-R", guest, wad, pipe, "100000"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        with open(pipe, "rb") as out:
            for _ in range(WARM):
                out.read(FRAME)
            spots = list(writable(game.pid)) if target is None else None
            if target is not None:
                at, length = target
                at += random.Random(at).randrange(max(1, length - DAMAGE))
                with open(f"/proc/{game.pid}/mem", "r+b", buffering=0) as memory:
                    memory.seek(at)
                    memory.write(random.Random(at).randbytes(DAMAGE))
            # Damage can send the game round for ever: that is a dead game too.
            limit = threading.Timer(6, game.kill)
            limit.start()
            clip = {}
            for tic in range(WARM, WARM + WATCH):
                frame = out.read(FRAME)
                if len(frame) < FRAME:
                    break
                clip[tic] = frame
        limit.cancel()
        game.kill()
        said = game.stderr.read().decode("utf-8", "replace").strip()
        return clip, game.wait(), said, spots


def main():
    guest, wad, out = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3])
    (out / "clips").mkdir(parents=True, exist_ok=True)
    control, _, _, spots = run(guest, wad)
    spots = spots[:: max(1, len(spots) // MOST)][:MOST]
    (out / "clips/control.gz").write_bytes(clips.pack(control, {}))

    def one(numbered):
        index, spot = numbered
        clip, code, said, _ = run(guest, wad, spot)
        differs = next((tic for tic in clip if clip[tic] != control[tic]), None)
        outcome = "game" if len(clip) < WATCH else "same" if differs is None else "picture"
        if outcome != "same":
            (out / f"clips/{index}.gz").write_bytes(clips.pack(clip, control))
        last = said.splitlines()[-1][:160] if said else ""
        row = {"block": index, "at": index * BLOCK, "outcome": outcome, "differs": differs, "first": WARM, "heart": 2000,
                "frame": len(clip) * 1000 // 35, "signal": -code if code < 0 and code != -9 else 0, "said": last if outcome == "game" else ""}
        return row, clips.last(clip, control)

    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        done = list(pool.map(one, enumerate(spots)))
    rows = [row for row, _ in done]
    (out / "clips/wall.gz").write_bytes(clips.wall([last for row, last in done if row["outcome"] != "same"]))
    (out / "map.json").write_text(json.dumps({"sample": True, "memory": len(rows) * BLOCK, "block": BLOCK, "damage": DAMAGE, "run_ms": 2000, "touched": [], "blocks": rows}))
    print(len(rows), {kind: sum(row["outcome"] == kind for row in rows) for kind in ("same", "picture", "game")})


main()
