"""Clips: each frame XORed with the control's frame of the same tic, then gzipped.

A copy that barely changed is nearly all zeros, so thousands of clips fit in a repository.
Layout before gzip: frame count (u32), then per frame the tic (u32) and 64,768 bytes
(256 RGB colours, then 320 x 200 colour numbers).
"""
from __future__ import annotations

import gzip
import struct

FRAME = 768 + 320 * 200
RECORD = 8 + FRAME
BLANK = bytes(FRAME)


def frames(raw: bytes) -> dict[int, bytes]:
    if len(raw) % RECORD:
        raise ValueError(f"{len(raw)} bytes is not a whole number of frames")
    return {
        int.from_bytes(raw[at : at + 8], "little"): raw[at + 8 : at + RECORD] for at in range(0, len(raw), RECORD)
    }


def xor(left: bytes, right: bytes) -> bytes:
    return (int.from_bytes(left, "little") ^ int.from_bytes(right, "little")).to_bytes(FRAME, "little")


def pack(clip: dict[int, bytes], control: dict[int, bytes]) -> bytes:
    parts = [struct.pack("<I", len(clip))]
    for tic, frame in sorted(clip.items()):
        parts += [struct.pack("<I", tic), xor(frame, control.get(tic, BLANK))]
    return gzip.compress(b"".join(parts), 6, mtime=0)


def unpack(packed: bytes, control: dict[int, bytes]) -> dict[int, bytes]:
    data = gzip.decompress(packed)
    (count,) = struct.unpack_from("<I", data)
    clip = {}
    for index in range(count):
        at = 4 + index * (4 + FRAME)
        (tic,) = struct.unpack_from("<I", data, at)
        clip[tic] = xor(data[at + 4 : at + 4 + FRAME], control.get(tic, BLANK))
    return clip


def small(frame: bytes) -> bytes:
    """A frame at a quarter of its size, 80 x 50, with its colours: a tile of the wall."""
    pixels = frame[768:]
    return frame[:768] + b"".join(pixels[row * 320 : row * 320 + 320 : 4] for row in range(0, 200, 4))


def wall(last_frames: list[bytes]) -> bytes:
    """The last frame of every copy that changed, in the map's order."""
    return gzip.compress(b"".join(small(frame) for frame in last_frames), 6, mtime=0)


def last(clip: dict[int, bytes], control: dict[int, bytes]) -> bytes:
    """What a copy showed at its end. One that never drew still shows the captured screen."""
    return clip[max(clip)] if clip else control[min(control)]
