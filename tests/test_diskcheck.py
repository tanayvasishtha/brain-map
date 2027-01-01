"""Tests diskcheck on stores made here, byte by byte, with a checksum of their own: python3 tests/test_diskcheck.py [PROGRAM]"""
import functools
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BLOCK, SEGMENT = 4096, 64 << 20
TABLE = []
for value in range(256):
    for _ in range(8):
        value = value >> 1 ^ (0x82F63B78 if value & 1 else 0)
    TABLE.append(value)


def crc(data):
    value = 0xFFFFFFFF
    for byte in data:
        value = value >> 8 ^ TABLE[(value ^ byte) & 255]
    return value ^ 0xFFFFFFFF


def sealed(block):
    return bytes(block[:-4]) + crc(block[:-4]).to_bytes(4, "little")


def tag(name):
    value = 0xCBF29CE484222325
    for byte in name.encode():
        value = (value ^ byte) * 0x100000001B3 % 2**64
    return value


def record(name, seq, runs):
    """A batch as virtax writes it: a block that lists the runs, then their bytes."""
    block = bytearray(BLOCK)
    block[:8] = b"VXLB" + (1).to_bytes(2, "little") + len(runs).to_bytes(2, "little")
    block[8:16], block[16:24] = tag(name).to_bytes(8, "little"), seq.to_bytes(8, "little")
    data = b"".join(run for _, run in runs)
    data += bytes(-len(data) % BLOCK)
    block[24:28] = (len(data) // BLOCK).to_bytes(4, "little")
    for i, (sector, run) in enumerate(runs):
        at = 32 + 24 * i
        block[at : at + 20] = sector.to_bytes(8, "little") + (len(run) // 512).to_bytes(4, "little") + bytes([1, 0, 0, 0]) + crc(run).to_bytes(4, "little")
    return sealed(block) + data


def header(name, ordinal, at, kind=1):
    block = bytearray(BLOCK)
    block[:7] = b"VXSG" + (1).to_bytes(2, "little") + bytes([kind])
    block[8:12], block[16:24], block[24:32] = ordinal.to_bytes(4, "little"), SEGMENT.to_bytes(8, "little"), at.to_bytes(8, "little")
    block[32:40], block[40:42] = tag(name).to_bytes(8, "little"), len(name).to_bytes(2, "little")
    block[48 : 48 + len(name)] = name.encode()
    return sealed(block)


@functools.cache  # the checksum is slow in Python
def made(name, seq, first, second):
    return record(name, seq, [(seq * 1000, first), (seq * 1000 + 500, second)])


class Store:
    def __init__(self, folder, name="v:disk", batches=6):
        self.root, self.pool, self.name = Path(folder) / "storage", Path(folder) / "pool.img", name
        chance = random.Random(7)
        self.server = self.root / "layers" / name.replace(":", "%3a") / "0"
        self.server.parent.mkdir(parents=True)
        self.at, log = [], b""
        for seq in range(batches):
            self.at.append(BLOCK + len(log))
            log += made(name, seq, chance.randbytes(BLOCK * 4), chance.randbytes(1536))
        self.log = log
        self.write(self.server, 0, bytes(BLOCK) + log, SEGMENT)
        self.write(self.pool, SEGMENT, header(name, 0, SEGMENT) + log, SEGMENT * 4)
        self.before = self.both()

    @staticmethod
    def write(path, at, data, size=None):
        with open(path, "r+b" if path.exists() else "w+b") as file:
            if size:
                file.truncate(size)
            file.seek(at)
            file.write(data)

    def both(self):
        end = BLOCK + len(self.log)
        with open(self.server, "rb") as a, open(self.pool, "rb") as b:
            b.seek(SEGMENT + BLOCK)
            return a.read(end)[BLOCK:], b.read(len(self.log))

    def flip(self, copy, at, bit=1):
        path, at = (self.server, at) if copy == "server" else (self.pool, SEGMENT + at)
        with open(path, "r+b") as file:
            file.seek(at)
            old = file.read(1)[0]
            file.seek(at)
            file.write(bytes([old ^ bit]))

    def run(self, *options, env=None):
        done = subprocess.run([PROGRAM, "--json", *options, self.root, self.pool], capture_output=True, text=True, env={**os.environ, **(env or {})}, timeout=60)
        if "Sanitizer" in done.stderr:
            raise AssertionError(done.stderr)
        lines = [json.loads(line) for line in done.stdout.splitlines()]
        return done.returncode, lines[:-1], lines[-1] if lines else done.stderr


class Diskcheck(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = Store(self.folder.name)

    def repaired(self, count):
        """Repairs, and looks at every byte of both copies."""
        code, _, sums = self.store.run("--repair")
        self.assertEqual((code, sums["repaired"]), (0, count))
        self.assertEqual(self.store.both(), self.store.before)
        code, found, _ = self.store.run()
        self.assertEqual((code, found), (0, []))

    def test_clean(self):
        code, found, sums = self.store.run()
        self.assertEqual((code, found, sums["runs"], sums["not_written"]), (0, [], 12, 0))
        self.assertEqual(sums["bytes"], 6 * (4 * BLOCK + 1536))

    def test_without_the_processors_own_checksum(self):
        self.store.flip("server", self.store.at[2] + BLOCK + 99)
        self.assertEqual(self.store.run(env={"DISKCHECK_SLOW": "1"})[1], self.store.run()[1])

    def test_one_bit_in_the_server(self):
        self.store.flip("server", self.store.at[2] + BLOCK + 5000)
        code, found, sums = self.store.run()
        self.assertEqual((code, len(found), sums["damaged_server"], sums["right_by_copy"]), (1, 1, 1, 1))
        self.assertEqual((found[0]["copy"], found[0]["disk"], found[0]["disk_byte"]), ("server", "v:disk", 2000 * 512 + 5000))
        self.assertNotEqual(self.store.both(), self.store.before)  # it only reads
        self.repaired(1)

    def test_one_bit_in_the_pool(self):
        self.store.flip("pool", self.store.at[5] + BLOCK * 5 + 7)
        code, found, _ = self.store.run()
        self.assertEqual((code, found[0]["copy"], found[0]["disk_byte"]), (1, "pool", 5500 * 512 + 7))
        self.repaired(1)

    def test_both_copies_of_one_run(self):
        for at in (10, 5000, 9000):
            self.store.flip("server", self.store.at[1] + BLOCK + at)
        for at in (11, 5000 + 8, 16000):
            self.store.flip("pool", self.store.at[1] + BLOCK + at, 64)
        code, found, sums = self.store.run()
        self.assertEqual((code, [one["right"] for one in found], sums["lost"]), (1, ["both", "both"], 0))
        self.repaired(2)

    def test_the_same_byte_of_both_copies(self):
        self.store.flip("server", self.store.at[1] + BLOCK + 10, 1)
        self.store.flip("pool", self.store.at[1] + BLOCK + 10, 128)
        self.assertEqual([one["right"] for one in self.store.run()[1]], ["both", "both"])
        self.repaired(2)

    def test_two_ruined_stretches(self):
        for copy, at in (("server", 100), ("pool", 9000)):
            for i in range(600):
                self.store.flip(copy, self.store.at[1] + BLOCK + at + i, 255)
        self.repaired(2)

    def test_an_old_version_is_not_called_lost(self):
        name, log = self.store.name, self.store.log
        for path, base in ((self.store.server, 0), (self.store.pool, SEGMENT)):
            self.store.write(path, base + BLOCK + len(log), record(name, 6, [(1000, b"new!" * BLOCK)]))  # over all of batch 1's first run
        for copy in ("server", "pool"):
            self.store.flip(copy, self.store.at[1] + BLOCK + 10)
        code, found, sums = self.store.run()
        self.assertEqual((code, found, sums["lost"], sums["old"]), (0, [], 0, 2))
        for copy in ("server", "pool"):  # and one that is not written over
            self.store.flip(copy, self.store.at[1] + BLOCK * 5 + 10)
        code, _, sums = self.store.run()
        self.assertEqual((code, sums["lost"], sums["old"]), (1, 2, 2))

    def test_the_same_bit_of_both_copies_is_lost_and_left_alone(self):
        for copy in ("server", "pool"):
            self.store.flip(copy, self.store.at[1] + BLOCK + 10)
        before = self.store.both()
        code, _, sums = self.store.run("--repair")
        self.assertEqual((code, sums["lost"], sums["repaired"]), (1, 2, 0))
        self.assertEqual(self.store.both(), before)

    def test_more_places_than_the_checksum_can_tell_apart(self):
        for i in range(20):
            self.store.flip(("server", "pool")[i % 2], self.store.at[1] + BLOCK + 100 * i)
        before = self.store.both()
        self.assertEqual(self.store.run("--repair")[2]["lost"], 2)
        self.assertEqual(self.store.both(), before)

    def test_a_record_of_virtax_itself(self):
        self.store.flip("server", self.store.at[3] + 40)
        code, found, sums = self.store.run()
        self.assertEqual((code, found[0]["disk_byte"], sums["records"], sums["runs"]), (1, -1, 1, 12))
        self.repaired(1)

    def test_a_record_in_both_copies(self):
        self.store.flip("server", self.store.at[3] + 40)
        self.store.flip("pool", self.store.at[3] + 80)
        self.assertEqual([one["right"] for one in self.store.run()[1]], ["both", "both"])
        self.repaired(2)

    def test_what_follows_a_lost_record_is_still_checked(self):
        for copy in ("server", "pool"):
            self.store.flip(copy, self.store.at[3] + 40)
        self.store.flip("server", self.store.at[5] + BLOCK)
        code, found, sums = self.store.run()
        self.assertEqual((code, sums["lost"], sums["right_by_copy"], sums["runs"]), (1, 2, 1, 10))

    def test_a_copy_that_has_not_reached_the_pool(self):
        end = SEGMENT + self.store.at[4]
        with open(self.store.pool, "rb") as file:
            whole = file.read(end)
        self.store.pool.unlink()
        self.store.write(self.store.pool, 0, whole, SEGMENT * 4)
        code, found, sums = self.store.run()
        self.assertEqual((code, found), (0, []))
        self.assertGreater(sums["not_written"], 0)

    def test_old_bytes_of_another_disk_where_the_log_ends(self):
        self.store.write(self.store.pool, SEGMENT + self.store.at[5], record("other", 5, [(0, b"x" * BLOCK)]))
        self.assertEqual(self.store.run()[:2], (0, []))

    def test_a_place_that_was_given_back_is_not_taken_for_the_servers_copy(self):
        self.store.write(self.store.pool, SEGMENT * 2, header(self.store.name, 0, SEGMENT * 2) + record(self.store.name, 90, [(0, b"old" * 1024 + bytes(1024))]))
        self.assertEqual(self.store.run()[:2], (0, []))

    def test_only_the_pool_has_it(self):
        self.store.server.unlink()
        self.store.flip("pool", self.store.at[1] + BLOCK)
        code, found, sums = self.store.run("--repair")
        self.assertEqual((code, sums["runs"], sums["lost"], sums["repaired"]), (1, 12, 1, 0))

    def test_no_repair_under_a_running_server(self):
        self.store.flip("server", self.store.at[2] + BLOCK)
        before = self.store.both()
        with open(self.store.pool, "rb"):
            code, _, told = self.store.run("--repair")
        self.assertEqual(code, 2)
        self.assertIn("Nothing was written", told)
        self.assertEqual(self.store.both(), before)

    def test_random_damage_is_never_put_right_wrongly(self):
        chance = random.Random(3)
        for _ in range(12):
            for path, at, data in ((self.store.server, BLOCK, self.store.before[0]), (self.store.pool, SEGMENT + BLOCK, self.store.before[1])):
                self.store.write(path, at, data)
            for _ in range(chance.randrange(1, 14)):
                # Not in the filling behind the last run of a batch, which no checksum covers and nothing reads.
                at = chance.choice(self.store.at) + chance.randrange(BLOCK * 5 + 1536)
                self.store.flip(chance.choice(("server", "pool")), at, 1 << chance.randrange(8))
            damaged = self.store.both()
            _, found, _ = self.store.run("--repair")
            for now, was, old in zip(self.store.both(), self.store.before, damaged):
                for at in range(0, len(was), 512):
                    self.assertIn(now[at : at + 512], (was[at : at + 512], old[at : at + 512]))
            if all(one["right"] != "lost" for one in found):
                self.assertEqual(self.store.both(), self.store.before)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        PROGRAM = str(Path(sys.argv.pop(1)).resolve())
    else:
        built = tempfile.TemporaryDirectory()
        PROGRAM = built.name + "/diskcheck"
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread", str(ROOT / "diskcheck/diskcheck.c"), "-o", PROGRAM], check=True)
    unittest.main()
