import gzip
import pathlib
import random
import struct
import sys
import tempfile
import time
import unittest
import unittest.mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "runner"))
import brainmap  # noqa: E402
import classify  # noqa: E402
import clips  # noqa: E402
import cluster  # noqa: E402
import held  # noqa: E402

TEXT = "job b3-1\nfirst 7\nlast_heart_ms 1990\nlast_frame_ms 1980\ngame_over 0\nsignal 0\ncode 0\nmessage 6261640a\nframe 8 aa\nframe 9 bb\ntouched 1,5\n"
CONTROL = {8: "aa", 9: "bb"}


class Outcomes(unittest.TestCase):
    def report(self, **changes):
        report = classify.parse(TEXT)
        for name, value in changes.items():
            setattr(report, name, value)
        return report

    def of(self, alive=True, **changes):
        return classify.outcome(self.report(**changes), CONTROL, 2000, alive)

    def test_each_outcome(self):
        self.assertEqual(self.of(), classify.SAME)
        self.assertEqual(self.of(frames={8: "aa", 9: "cc"}), classify.PICTURE)
        self.assertEqual(self.of(game_over=1, last_frame_ms=100), classify.GAME)
        self.assertEqual(self.of(last_frame_ms=100), classify.GAME)
        self.assertEqual(self.of(last_heart_ms=100, last_frame_ms=100), classify.LINUX)
        self.assertEqual(self.of(alive=False, last_heart_ms=100), classify.MACHINE)
        self.assertEqual(self.of(alive=False), classify.SAME)  # it went off after the watch

    def test_a_tic_the_control_lacks_is_no_difference(self):
        self.assertEqual(self.of(frames={8: "aa", 99: "zz"}), classify.SAME)

    def test_a_few_frames_of_static_are_a_dead_games_reused_pages(self):
        control = {tic: "aa" for tic in range(8, 78)}
        few = self.report(frames={8: "zz", 9: "zz"})
        self.assertEqual(classify.outcome(few, control, 2000, True), classify.GAME)

    def test_a_cause_that_cannot_be_true_is_left_out(self):
        self.assertEqual(classify.cause(self.report(signal=11, code=0, message="starting up")), (11, ""))
        self.assertEqual(classify.cause(self.report(signal=0, code=1, message="hello\nR_InitTextures: bad")), (0, "R_InitTextures: bad"))
        self.assertEqual(classify.cause(self.report(signal=-3145672, code=1, message="x")), (0, ""))
        self.assertEqual(classify.cause(self.report(signal=0, code=1, message="\0\x02k")), (0, ""))

    def test_a_frame_one_watcher_missed_is_no_difference(self):
        self.assertTrue(classify.same_picture(self.report(), self.report(frames={8: "aa"})))
        self.assertFalse(classify.same_picture(self.report(), self.report(frames={8: "zz"})))

    def test_parse(self):
        report = self.report()
        self.assertEqual((report.job, report.message, report.touched, report.first), ("b3-1", "bad", [1, 5], 7))


class Bank(unittest.TestCase):
    def frame(self, *copies):
        return bytes(384) + b"".join(struct.pack("<qqq", *copy, 5) for copy in copies) + bytes(400)

    def test_two_copies_of_an_answer_outvote_a_damaged_one(self):
        clip = {1: self.frame((9, 8), (9, 8), (0, 1)), 2: self.frame((1, 1), (2, 2), (3, 3))}
        self.assertEqual(classify.answers(clip), {1: (9, 8, 5)})

    def test_wrong_money_is_told_from_a_damaged_screen_and_from_a_reported_error(self):
        right = {1: (9, 8), 2: (9, 8)}
        quiet = classify.Report()
        said = classify.Report(game_over=1, code=1, message="SQLite: database disk image is malformed")
        check = classify.Report(game_over=1, code=1, message="SQLite: *** in database main ***\nTree 2 page 36 cell 4: Rowid 92 out of order")
        crashed = classify.Report(game_over=1, signal=11)
        self.assertEqual(classify.money("picture", quiet, {1: (9, 8), 2: (7, 8)}, right), ("wrong", 2))
        self.assertEqual(classify.money("picture", quiet, {1: (9, 8)}, right), ("picture", None))
        self.assertEqual(classify.money("game", said, {1: (7, 8)}, right), ("noticed", 1))
        self.assertEqual(classify.money("game", check, {}, right), ("noticed", None))
        self.assertEqual(classify.money("game", crashed, {}, right), ("game", None))

    def test_a_changed_name_is_readable_whatever_is_in_it(self):
        frame = bytes(464) + struct.pack("<q40s", 7, b"cust\x01mer\xff 7") + bytes(300)
        self.assertEqual(classify.changed_name(frame), (7, "cust\\x01mer\\xff 7"))
        self.assertIsNone(classify.changed_name(bytes(800)))

    def test_places_in_a_page_do_not_overlap(self):
        for place in range(8):
            at = brainmap.spot(5 * 8 + place, 16, 8) - 5 * 4096
            self.assertTrue(place * 512 <= at <= place * 512 + 496)
        self.assertEqual(brainmap.spot(5, 4096), 5 * 4096)


class Steady(unittest.TestCase):
    def test_a_wrecked_counter_is_counted_on_from_the_frame_before(self):
        wild = 1 << 63
        self.assertEqual(classify.steady(7, [8, 10, wild, wild + 1, wild + 3]), {8: 8, 10: 10, wild: 11, wild + 1: 12, wild + 3: 14})
        self.assertEqual(classify.steady(700, [701, 3, 4]), {701: 701, 3: 702, 4: 703})


class Clips(unittest.TestCase):
    def test_a_clip_comes_back_whole(self):
        control = {1: bytes([3]) * clips.FRAME}
        clip = {1: bytes([5]) * clips.FRAME, 2: bytes([9]) * clips.FRAME}
        self.assertEqual(clips.unpack(clips.pack(clip, control), control), clip)

    def test_a_woven_clip_comes_back_whole(self):
        for count in (1, 2, 9, 12):
            clip = {7 + tic: random.Random(tic).randbytes(clips.FRAME) for tic in range(count)}
            self.assertEqual(clips.unweave(clips.weave(clip)), clip)

    def test_the_wall_holds_each_picture_once(self):
        one, other = bytes([1]) * clips.FRAME, bytes([2]) * clips.FRAME
        packed = gzip.decompress(clips.wall([one, other, one]))
        self.assertEqual(packed, bytes([0, 0, 1, 0, 0, 0]) + clips.small(one) + clips.small(other))

    def test_a_tile_keeps_every_fourth_pixel(self):
        frame = bytes(768) + bytes(column % 256 for _ in range(200) for column in range(320))
        tile = clips.small(frame)
        self.assertEqual((len(tile), list(tile[768:772])), (768 + 80 * 50, [0, 4, 8, 12]))

    def test_raw_frames(self):
        raw = (4).to_bytes(8, "little") + bytes(clips.FRAME)
        self.assertEqual(list(clips.frames(raw)), [4])
        with self.assertRaises(ValueError):
            clips.frames(raw[:-1])


class Held(unittest.TestCase):
    NM = "0000000000401000 0000000000001800 T R_DrawColumn\n0000000000572000 0000000000014c00 B visplanes\n"
    IOMEM = "00100000-07ffffff : System RAM\n  01000000-01001fff : Kernel code\n  01002000-01002fff : Kernel data\n"
    KALLSYMS = "ffffffff81000000 T _text\nffffffff81001000 T schedule\nffffffff81002000 t setup_once\nffffffffc0000000 t other\t[module]\n"
    TOLD = """page 5 4198400 game /guest
page 6 5709824 game /guest
page 7 9000960 game [heap]
page 8 9400320 game [heap]
page 9 4198400 watcher /guest
page 5 4198400 watcher /guest
thing 9001000 3000 sprite SHTGA0
flags 5 0
flags 6 0
flags 7 0
flags 8 0
flags 9 0
flags 10 400
flags 11 80
flags 4097 0
flags 4098 0
"""

    def test_each_page_is_named_by_what_fills_most_of_it(self):
        found = held.read(self.TOLD, self.NM, self.KALLSYMS, self.IOMEM)
        self.assertEqual(found[5], ["game", "Doom's code: R_DrawColumn"])
        self.assertEqual(found[6], ["game", "Doom's variable visplanes, the list of floors and ceilings to draw"])
        self.assertEqual(found[7], ["game", "Picture of the shotgun, SHTGA0"])
        self.assertEqual(found[8], ["game", "Doom's own memory"])
        self.assertEqual(found[9][0], "other")
        self.assertEqual(found[10], ["free", "Free memory"])
        self.assertEqual(found[11], ["linux", "Linux's small records"])
        self.assertEqual(found[4097], ["linux", "Linux's code: schedule"])
        self.assertEqual(found[4098], ["linux", "Linux's own data"])


class Cluster(unittest.TestCase):
    def test_json_is_asked_of_vx_and_not_of_the_machines_command(self):
        with unittest.mock.patch.object(cluster, "vx", return_value="{}") as vx:
            cluster.vx_json("machine", "create", "d", "--", "sleep", "9")
            cluster.vx_json("machine", "get", "m")
        self.assertEqual([call.args for call in vx.call_args_list],
                         [("machine", "create", "d", "--json", "--", "sleep", "9"), ("machine", "get", "m", "--json")])


class Copies(unittest.TestCase):
    STATE = {"program": "doom", "point": "p", "disk": "d", "header": 0, "damage": 4096, "places": 1, "control": CONTROL}

    def run_one(self, name, digest, block):
        """One job, with a vmm that has already answered it."""
        with tempfile.TemporaryDirectory() as root, unittest.mock.patch.object(brainmap, "ROOT", pathlib.Path(root)), \
                unittest.mock.patch.multiple(cluster, copy=lambda *_: "m", phase=lambda _: "running", remove=lambda _: None):
            for part in ("jobs", "claimed", "done"):
                (pathlib.Path(root) / part).mkdir()
            (pathlib.Path(root) / "done" / "m.txt").write_text(TEXT.replace("b3-1", name).replace("bb", digest))
            (pathlib.Path(root) / "done" / "m.frames").write_bytes(b"".join(tic.to_bytes(8, "little") + bytes(clips.FRAME) for tic in (8, 9)))
            return brainmap.job(self.STATE, block)

    def test_only_a_recording_someone_will_watch_is_kept(self):
        same, changed, control = self.run_one("b3-1", "bb", 3), self.run_one("b3-1", "cc", 3), self.run_one("control-1", "bb", None)
        self.assertEqual([one["outcome"] for one in (same, changed, control)], ["same", "picture", "same"])
        self.assertEqual([len(one["clip"]) for one in (same, changed, control)], [0, 2, 2])

    def test_it_gives_up_when_every_copy_is_lost(self):
        def lose(*_):
            time.sleep(0.005)
            raise cluster.VxError("no room")

        with unittest.mock.patch.object(brainmap, "job", side_effect=lose) as job, unittest.mock.patch("sys.stderr"):
            self.assertEqual(brainmap.many({}, list(range(5000))), [])
        self.assertLess(job.call_count, 5000)


if __name__ == "__main__":
    unittest.main()
