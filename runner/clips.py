"""Clips: each frame XORed with the control's frame of the same tic, then gzipped.

A copy that barely changed is nearly all zeros, so thousands of clips fit in a repository.
Layout before gzip: frame count (u32), then per frame the tic (u32) and 64,768 bytes
(256 RGB colours, then 320 x 200 colour numbers).

The control has nothing to be compared with, so it is woven instead: see `weave`.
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


def groups(count: int) -> list[range]:
    """The first frame alone, so that a page can show it at once, and then eight at a time."""
    return [range(1)][:count] + [range(at, min(at + 8, count)) for at in range(1, count, 8)]


def weave(clip: dict[int, bytes]) -> bytes:
    """A whole clip, with the same column of neighbouring frames side by side.

    gzip looks back 32 KiB and a frame is 64,000 bytes, so frame after frame it never finds
    what they share. After the frame count (u32), each group holds its tics (u32), then its
    colours, then for each of 320 columns that column of every frame.
    """
    tics = sorted(clip)
    parts = [struct.pack("<I", len(tics))]
    for group in groups(len(tics)):
        some = [clip[tics[index]] for index in group]
        parts += [struct.pack("<I", tics[index]) for index in group]
        parts += [frame[:768] for frame in some]
        parts += [frame[768 + column :: 320] for column in range(320) for frame in some]
    return gzip.compress(b"".join(parts), 9, mtime=0)


def unweave(packed: bytes) -> dict[int, bytes]:
    data = gzip.decompress(packed)
    (count,) = struct.unpack_from("<I", data)
    clip, at = {}, 4
    for group in groups(count):
        many = len(group)
        pixels = at + many * (4 + 768)
        for place in range(many):
            (tic,) = struct.unpack_from("<I", data, at + place * 4)
            frame = bytearray(FRAME)
            start = at + many * 4 + place * 768
            frame[:768] = data[start : start + 768]
            for column in range(320):
                start = pixels + (column * many + place) * 200
                frame[768 + column :: 320] = data[start : start + 200]
            clip[tic] = bytes(frame)
        at = pixels + many * 64000
    return clip


def small(frame: bytes) -> bytes:
    """A frame at a quarter of its size, 80 x 50, with its colours: a tile of the wall."""
    pixels = frame[768:]
    return frame[:768] + b"".join(pixels[row * 320 : row * 320 + 320 : 4] for row in range(0, 200, 4))


def wall(last_frames: list[bytes]) -> bytes:
    """The last frame of every copy that changed. Many ended on the same picture, so each picture
    is in it once: first the picture's number (u16) for every copy in the map's order, then the pictures."""
    places: dict[bytes, int] = {}
    numbers = [places.setdefault(small(frame), len(places)) for frame in last_frames]
    return gzip.compress(struct.pack(f"<{len(numbers)}H", *numbers) + b"".join(places), 9, mtime=0)


def last(clip: dict[int, bytes], control: dict[int, bytes]) -> bytes:
    """What a copy showed at its end. One that never drew still shows the captured screen."""
    return clip[max(clip)] if clip else control[min(control)]
