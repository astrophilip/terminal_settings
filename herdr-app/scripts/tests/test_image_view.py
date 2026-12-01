"""Tests for image-view.py; the pty tests need chafa.

Run: python3 -m unittest discover -s herdr-app/scripts/tests -p 'test_image_view.py'
"""
import fcntl
import importlib.util
import json
import os
import select
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
import zlib
from unittest import mock

VIEWER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "image-view.py")
_spec = importlib.util.spec_from_file_location("image_view", VIEWER)
iv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(iv)


class ParseInput(unittest.TestCase):
    def P(self, buf):
        return iv.parse_input(buf)

    def test_q_quits(self):
        self.assertEqual(self.P(b"q"), ([("quit",)], b""))
        self.assertEqual(self.P(b"Q"), ([("quit",)], b""))

    def test_other_keys_ignored(self):
        self.assertEqual(self.P(b"j "), ([], b""))

    def test_x_removes(self):
        self.assertEqual(self.P(b"x"), ([("remove",)], b""))
        self.assertEqual(self.P(b"X"), ([("remove",)], b""))

    def test_kitty_keyboard_keys(self):
        self.assertEqual(self.P(b"\x1b[120u"), ([("remove",)], b""))
        self.assertEqual(self.P(b"\x1b[88u"), ([("remove",)], b""))
        self.assertEqual(self.P(b"\x1b[113u"), ([("quit",)], b""))
        self.assertEqual(self.P(b"\x1b[81;1u"), ([("quit",)], b""))

    def test_arrows(self):
        self.assertEqual(self.P(b"\x1b[D"), ([("prev",)], b""))
        self.assertEqual(self.P(b"\x1b[C"), ([("next",)], b""))
        self.assertEqual(self.P(b"\x1b[1;2D"), ([("prev",)], b""))   # with a modifier
        self.assertEqual(self.P(b"\x1bOC"), ([("next",)], b""))      # SS3 form
        self.assertEqual(self.P(b"\x1bOD"), ([("prev",)], b""))

    def test_other_csi_ignored(self):
        self.assertEqual(self.P(b"\x1b[A"), ([], b""))

    def test_left_click_press(self):
        self.assertEqual(self.P(b"\x1b[<0;12;30M"), ([("click", 12, 30)], b""))

    def test_release_and_other_buttons_ignored(self):
        self.assertEqual(self.P(b"\x1b[<0;12;30m"), ([], b""))
        self.assertEqual(self.P(b"\x1b[<2;12;30M"), ([], b""))
        self.assertEqual(self.P(b"\x1b[<32;12;30M"), ([], b""))  # drag

    def test_motion_without_buttons(self):
        self.assertEqual(self.P(b"\x1b[<35;8;1M"), ([("move", 8, 1)], b""))
        self.assertEqual(self.P(b"\x1b[<39;8;1M"), ([("move", 8, 1)], b""))   # with shift

    def test_malformed_mouse_report_ignored(self):
        self.assertEqual(self.P(b"\x1b[<0;5Mq"), ([("quit",)], b""))
        self.assertEqual(self.P(b"\x1b[<;;M"), ([], b""))

    def test_partial_sequences_kept_for_next_read(self):
        self.assertEqual(self.P(b"\x1b[<0;8"), ([], b"\x1b[<0;8"))
        self.assertEqual(self.P(b"\x1b"), ([], b"\x1b"))
        self.assertEqual(self.P(b"\x1bO"), ([], b"\x1bO"))

    def test_actions_before_partial_kept(self):
        self.assertEqual(self.P(b"x\x1b["), ([("remove",)], b"\x1b["))

    def test_malformed_sequence_does_not_swallow_later_keys(self):
        self.assertEqual(self.P(b"\x1b[\x01q"), ([("quit",)], b""))

    def test_several_actions_in_order(self):
        self.assertEqual(self.P(b"\x1b[C\x1b[Cx"), ([("next",), ("next",), ("remove",)], b""))

    def test_q_after_other_sequence(self):
        self.assertEqual(self.P(b"\x1b[Aq"), ([("quit",)], b""))


class TempImages(unittest.TestCase):
    """a.png .. d.png as real files in a temp dir; `missing` doesn't exist."""
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        for n in "abcd":
            with open(os.path.join(self.tmp, n + ".png"), "wb") as f:
                f.write(b"png")
            setattr(self, n, os.path.join(self.tmp, n + ".png"))
        self.missing = os.path.join(self.tmp, "missing.png")

    def tearDown(self):
        self._tmp.cleanup()


class Stack(TempImages):
    def test_starts_on_last_image(self):
        s = iv.Stack([self.a, self.b, self.c])
        self.assertEqual(s.images, [self.a, self.b, self.c])
        self.assertEqual(s.idx, 2)

    def test_unreadable_paths_skipped_at_start(self):
        s = iv.Stack([self.a, self.missing, self.tmp])
        self.assertEqual(s.images, [self.a])
        self.assertEqual(s.idx, 0)

    def test_repeat_jumps_without_duplicate(self):
        s = iv.Stack([self.a, self.b, self.c])
        self.assertTrue(s.add(self.b))
        self.assertEqual(s.idx, 1)
        self.assertEqual(s.images, [self.a, self.b, self.c])

    def test_new_image_goes_on_end_and_is_shown(self):
        s = iv.Stack([self.a, self.b, self.c])
        s.idx = 0
        self.assertTrue(s.add(self.d))
        self.assertEqual(s.images[-1], self.d)
        self.assertEqual(s.idx, 3)

    def test_relative_path_stored_absolute(self):
        s = iv.Stack([self.a])
        s.add(os.path.relpath(self.b))
        self.assertEqual(s.images, [self.a, self.b])

    def test_missing_file_ignored(self):
        s = iv.Stack([self.a, self.b, self.c, self.d])
        self.assertFalse(s.add(self.missing))
        self.assertFalse(s.add(self.tmp))              # a directory
        self.assertEqual(s.idx, 3)
        self.assertEqual(len(s.images), 4)

    def test_remove_last_shows_new_last(self):
        s = iv.Stack([self.a, self.b, self.c, self.d])
        self.assertTrue(s.remove())
        self.assertEqual(s.images, [self.a, self.b, self.c])
        self.assertEqual(s.idx, 2)

    def test_remove_middle_shows_next(self):
        s = iv.Stack([self.a, self.b, self.c])
        s.idx = 1
        self.assertTrue(s.remove())
        self.assertEqual(s.images, [self.a, self.c])
        self.assertEqual(s.idx, 1)

    def test_remove_only_image_empties(self):
        s = iv.Stack([self.a])
        self.assertFalse(s.remove())
        self.assertEqual(s.images, [])


class Footer(unittest.TestCase):
    def test_layout(self):
        counter, buttons = iv.footer(1, 3, 60)
        self.assertEqual(counter, (28, "2 / 3"))
        self.assertEqual(buttons, [("prev", 18, "  ❮  ", True), ("next", 36, "  ❯  ", True),
                                   ("remove", 48, " x remove ", True)])

    def test_arrows_off_at_the_ends(self):
        _, first = iv.footer(0, 3, 60)
        _, last = iv.footer(2, 3, 60)
        self.assertEqual([b[3] for b in first[:2]], [False, True])
        self.assertEqual([b[3] for b in last[:2]], [True, False])

    def test_narrow_pane_slims_the_arrows_and_drops_remove(self):
        counter, buttons = iv.footer(0, 2, 20)
        self.assertEqual(counter, (8, "1 / 2"))
        self.assertEqual(buttons, [("prev", 1, " ❮ ", False), ("next", 15, " ❯ ", True)])

    def test_buttons_stay_on_screen(self):
        for cols in range(7, 40):
            (col, text), buttons = iv.footer(0, 2, cols)
            self.assertLessEqual(col + len(text) - 1, cols, cols)
            for _, c, label, _ in buttons:
                self.assertLessEqual(c + len(label) + 1, cols, cols)

    def test_too_narrow_for_buttons_keeps_the_counter(self):
        self.assertEqual(iv.footer(0, 2, 12), ((4, "1 / 2"), []))


BUTTONS = iv.footer(1, 3, 60)[1]   # prev 18-24, next 36-42, remove 48-59
TOP = 28                            # rows 28-30


class Target(unittest.TestCase):
    def test_above_the_buttons_is_the_image(self):
        for col, row in [(1, 1), (18, 27), (30, 27), (60, 27)]:
            self.assertEqual(iv.target(BUTTONS, TOP, col, row), "image", (col, row))

    def test_whole_box_counts(self):
        self.assertEqual(iv.target(BUTTONS, TOP, 18, 28), "prev")
        self.assertEqual(iv.target(BUTTONS, TOP, 24, 30), "prev")
        self.assertEqual(iv.target(BUTTONS, TOP, 42, 29), "next")
        self.assertEqual(iv.target(BUTTONS, TOP, 59, 29), "remove")

    def test_rest_of_the_bottom_rows_and_below_is_nothing(self):
        for col, row in [(25, 29), (30, 29), (60, 29), (5, 30), (18, 31)]:   # (30, 29): the counter
            self.assertIsNone(iv.target(BUTTONS, TOP, col, row), (col, row))

    def test_switched_off_arrow_is_not_a_target(self):
        self.assertIsNone(iv.target(iv.footer(0, 3, 60)[1], TOP, 20, 29))

    def test_no_bottom_rows_the_whole_pane_is_the_image(self):
        self.assertEqual(iv.target([], 25, 80, 24), "image")


class RenderFooter(unittest.TestCase):
    def render(self, hover=None, idx=1):
        counter, buttons = iv.footer(idx, 3, 60)
        return iv.render_footer(counter, buttons, TOP, hover)

    def test_clears_its_rows_and_draws_rounded_boxes(self):
        out = self.render()
        for row in (28, 29, 30):
            self.assertIn(f"\x1b[{row};1H\x1b[2K", out)
        self.assertIn("\x1b[29;28H" + iv.MUTED_FG + "2 / 3", out)
        self.assertEqual(out.count(iv.MUTED_FG + "╭─────╮"), 2)
        self.assertIn(iv.MUTED_FG + "╭──────────╮", out)
        self.assertIn(iv.BRIGHT + "  ❯  ", out)
        self.assertNotIn(iv.HOVER, out)
        self.assertTrue(out.endswith("\x1b]22;default\x1b\\"))

    def test_hover_lights_only_the_outline(self):
        out = self.render("next")
        self.assertIn("\x1b[28;36H" + iv.HOVER + "╭─────╮", out)
        self.assertIn(iv.HOVER + "│" + iv.BRIGHT + "  ❯  " + iv.HOVER + "│", out)
        self.assertIn("\x1b[30;36H" + iv.HOVER + "╰─────╯", out)
        self.assertEqual(out.count(iv.HOVER + "╭"), 1)
        self.assertNotIn("48;2;", out)                         # no background fill
        self.assertTrue(out.endswith("\x1b]22;pointer\x1b\\"))

    def test_hovered_image_lights_nothing_but_shows_a_hand(self):
        out = self.render("image")
        self.assertNotIn(iv.HOVER, out)
        self.assertTrue(out.endswith("\x1b]22;pointer\x1b\\"))

    def test_hovered_remove_red_outline(self):
        out = self.render("remove")
        self.assertIn(iv.HOVER_REMOVE + "╭──────────╮", out)
        self.assertIn(iv.MUTED_FG + " x remove " + iv.HOVER_REMOVE, out)

    def test_switched_off_arrow_dim(self):
        self.assertIn("\x1b[28;18H" + iv.DIM + "╭─────╮", self.render(idx=0))

    def test_no_counter_just_the_pointer(self):
        self.assertEqual(iv.render_footer(None, [], 25, "image"), "\x1b]22;pointer\x1b\\")
        self.assertEqual(iv.render_footer(None, [], 25, None), "\x1b]22;default\x1b\\")


class Act(TempImages):
    def setUp(self):
        super().setUp()
        self.s = iv.Stack([self.a, self.b, self.c])
        self.s.idx = 1

    def act(self, action):
        return iv.act(self.s, action, BUTTONS, TOP)

    def test_prev_stops_at_first(self):
        self.assertEqual(self.act(("prev",)), "draw")
        self.assertEqual(self.s.idx, 0)
        self.assertIsNone(self.act(("prev",)))
        self.assertEqual(self.s.idx, 0)

    def test_next_stops_at_last(self):
        self.assertEqual(self.act(("next",)), "draw")
        self.assertEqual(self.s.idx, 2)
        self.assertIsNone(self.act(("next",)))
        self.assertEqual(self.s.idx, 2)

    def test_click_arrows(self):
        self.assertEqual(self.act(("click", 39, 29)), "draw")   # ❯
        self.assertEqual(self.s.idx, 2)
        self.assertEqual(self.act(("click", 18, 28)), "draw")   # ❮, corner of its box
        self.assertEqual(self.s.idx, 1)

    def test_click_off_the_buttons_ignored(self):
        self.assertIsNone(self.act(("click", 30, 29)))          # the counter
        self.assertIsNone(self.act(("click", 5, 30)))
        self.assertEqual(self.s.idx, 1)

    def test_click_on_the_image_asks_for_the_popup(self):
        self.assertEqual(self.act(("click", 39, 27)), "popup")
        self.assertEqual(self.act(("click", 1, 1)), "popup")
        self.assertEqual((self.s.images, self.s.idx), ([self.a, self.b, self.c], 1))

    def test_click_remove(self):
        self.assertEqual(self.act(("click", 48, 30)), "draw")
        self.assertEqual(self.s.images, [self.a, self.c])

    def test_move_changes_nothing(self):
        self.assertIsNone(self.act(("move", 39, 29)))
        self.assertEqual(self.s.idx, 1)

    def test_remove_key(self):
        self.assertEqual(self.act(("remove",)), "draw")
        self.assertEqual(self.s.images, [self.a, self.c])

    def test_removing_the_only_image_quits(self):
        self.assertEqual(iv.act(iv.Stack([self.a]), ("remove",), BUTTONS, TOP), "quit")

    def test_quit(self):
        self.assertEqual(self.act(("quit",)), "quit")


class PaneTitle(TempImages):
    def test_one_image_bare_name(self):
        self.assertEqual(iv.pane_title(iv.Stack([self.a])), "a.png")

    def test_position_with_two_or_more(self):
        s = iv.Stack([self.a, self.b, self.c])
        s.idx = 1
        self.assertEqual(iv.pane_title(s), "b.png  2/3")


class Pipe(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.img = os.path.join(self.tmp, "a.png")
        open(self.img, "wb").close()
        self.fifo = os.path.join(self.tmp, "v.fifo")

    def listen(self, path):
        r, keep = iv.open_fifo(path)
        self.addCleanup(self._close, r, keep)
        return r, keep

    @staticmethod
    def _close(*fds):
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass

    def test_no_fifo_means_no_viewer(self):
        self.assertEqual(iv.send(self.fifo, self.img), iv.NO_VIEWER)

    def test_fifo_without_reader_means_no_viewer(self):
        os.mkfifo(self.fifo)
        self.assertEqual(iv.send(self.fifo, self.img), iv.NO_VIEWER)

    def test_regular_file_means_no_viewer(self):
        with open(self.fifo, "wb") as f:
            f.write(b"x")
        self.assertEqual(iv.send(self.fifo, self.img), iv.NO_VIEWER)
        with open(self.fifo, "rb") as f:
            self.assertEqual(f.read(), b"x")          # nothing appended

    def test_sent_path_arrives_absolute(self):
        fifo = os.path.join(self.tmp, "sub", "v.fifo")
        r, _ = self.listen(fifo)
        self.assertEqual(os.stat(os.path.dirname(fifo)).st_mode & 0o777, 0o700)
        self.assertEqual(iv.send(fifo, os.path.relpath(self.img)), iv.SENT)
        self.assertEqual(iv.split_lines(os.read(r, 4096)), ([self.img], b""))

    def test_reads_never_hit_end_of_file(self):
        r, _ = self.listen(self.fifo)
        iv.send(self.fifo, self.img)
        os.read(r, 4096)
        with self.assertRaises(BlockingIOError):      # not b""
            os.read(r, 4096)

    def test_reuses_stale_fifo(self):
        os.mkfifo(self.fifo)
        self.listen(self.fifo)
        self.assertEqual(iv.send(self.fifo, self.img), iv.SENT)

    def test_viewer_quitting_mid_send_means_no_viewer(self):
        r, keep = iv.open_fifo(self.fifo)
        real = stat.S_ISFIFO

        def viewer_quits(mode):                       # between send's open and write
            os.close(r)
            os.close(keep)
            return real(mode)

        with mock.patch.object(iv.stat, "S_ISFIFO", side_effect=viewer_quits):
            self.assertEqual(iv.send(self.fifo, self.img), iv.NO_VIEWER)

    def test_long_path_sent_whole_into_a_full_pipe(self):
        r, keep = self.listen(self.fifo)
        try:
            while True:
                os.write(keep, b"\n" * 4096)
        except BlockingIOError:
            pass
        name = "/" + "d" * 200 + "/" + "e" * 3000 + ".png"   # longer than PIPE_BUF
        got = bytearray()

        def reader():
            time.sleep(0.2)
            end = time.monotonic() + 5
            while name.encode() + b"\n" not in got and time.monotonic() < end:
                select.select([r], [], [], 1)
                try:
                    got.extend(os.read(r, 65536))
                except BlockingIOError:
                    pass

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        self.assertEqual(iv.send(self.fifo, name), iv.SENT)
        t.join(5)
        self.assertIn(b"\n" + name.encode() + b"\n", got)

    def test_newline_in_path_refused(self):
        r, _ = self.listen(self.fifo)
        self.assertEqual(iv.send(self.fifo, "/x/a\nb.png"), iv.BAD_PATH)
        with self.assertRaises(BlockingIOError):      # nothing was sent
            os.read(r, 4096)

    def test_non_utf8_name_round_trips(self):
        r, _ = self.listen(self.fifo)
        name = os.fsdecode(b"/x/\xff.png")             # as sys.argv would carry it
        self.assertEqual(iv.send(self.fifo, name), iv.SENT)
        data = os.read(r, 4096)
        self.assertEqual(data, b"/x/\xff.png\n")
        self.assertEqual(iv.split_lines(data), ([name], b""))

    def test_split_lines_keeps_unfinished_tail(self):
        self.assertEqual(iv.split_lines(b"/a.png\n\n/b.p"), (["/a.png"], b"/b.p"))
        self.assertEqual(iv.split_lines(b""), ([], b""))

    def test_close_fifo_removes_it(self):
        r, keep = self.listen(self.fifo)
        iv.close_fifo(self.fifo, r, keep)
        self.assertFalse(os.path.exists(self.fifo))
        self.assertEqual(iv.send(self.fifo, self.img), iv.NO_VIEWER)

    def test_close_fifo_leaves_a_newer_viewers_fifo(self):
        r, keep = self.listen(self.fifo)
        os.unlink(self.fifo)
        os.mkfifo(self.fifo)                          # another viewer's now
        iv.close_fifo(self.fifo, r, keep)
        self.assertTrue(os.path.exists(self.fifo))

    def test_listening_on_a_regular_file_refused(self):
        with open(self.fifo, "wb") as f:
            f.write(b"x")
        with self.assertRaises(OSError):
            iv.open_fifo(self.fifo)
        with open(self.fifo, "rb") as f:
            self.assertEqual(f.read(), b"x")

    def test_close_fifo_already_gone(self):
        r, keep = self.listen(self.fifo)
        os.unlink(self.fifo)
        iv.close_fifo(self.fifo, r, keep)             # no error


def write_gif_header(path, w, h):
    with open(path, "wb") as f:
        f.write(b"GIF89a" + struct.pack("<HH", w, h) + b"\x00" * 16)


def write_jpeg_header(path, w, h):
    """SOI, an APP0 segment, fill bytes, then a baseline frame header."""
    app = b"JFIF\x00" + b"\x00" * 9
    with open(path, "wb") as f:
        f.write(b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", len(app) + 2) + app
                + b"\xff\xff\xc0" + struct.pack(">HBHHB", 11, 8, h, w, 3) + b"\x00" * 9)


class ImageSize(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "img")

    def test_png(self):
        write_png(self.path, 7, 3)
        self.assertEqual(iv.image_size(self.path), (7, 3, "png"))

    def test_gif(self):
        write_gif_header(self.path, 300, 200)
        self.assertEqual(iv.image_size(self.path), (300, 200, "gif"))

    def test_jpeg_after_other_segments(self):
        write_jpeg_header(self.path, 1600, 900)
        self.assertEqual(iv.image_size(self.path), (1600, 900, "jpg"))

    def test_unknown_short_or_missing_is_none(self):
        for data in (b"", b"png", b"\x89PNG\r\n\x1a\n", b"GIF89a", b"\xff\xd8\xff",
                     b"\xff\xd8\xff\xda\x00\x02", b"\xff\xd8\xff\xe0\x00\x00", b"<svg/>"):
            with open(self.path, "wb") as f:
                f.write(data)
            self.assertIsNone(iv.image_size(self.path), data)
        self.assertIsNone(iv.image_size(self.path + "-missing"))

    def test_zero_size_is_none(self):
        write_gif_header(self.path, 0, 5)
        self.assertIsNone(iv.image_size(self.path))


def fake_herdr(folder):
    """A herdr-app stand-in that appends its arguments, one per line, to calls.txt."""
    path = os.path.join(folder, "herdr-app")
    with open(path, "w") as f:
        f.write(f'#!/bin/sh\nprintf "%s\\n" "$@" >>"{folder}/calls.txt"\n')
    os.chmod(path, 0o755)
    return path


class Popup(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name
        self.home = os.path.join(self.tmp, "home")
        self.folder = os.path.join(self.home, iv.POPUP_DIR)
        self.img = os.path.join(self.tmp, "plot.png")
        write_png(self.img, 40, 30)
        self.herdr = fake_herdr(self.tmp)

    def calls(self):
        with open(os.path.join(self.tmp, "calls.txt")) as f:
            return f.read().splitlines()

    def request(self):
        with open(os.path.join(self.folder, "request.json")) as f:
            return json.load(f)

    def popup(self, path=None):
        """popup(), then wait for its herdr-app."""
        proc = iv.popup(path or self.img, self.home, self.herdr)
        if proc:
            self.assertEqual(proc.wait(5), 0)
        return proc

    def test_copies_the_image_writes_the_request_and_opens_the_mod(self):
        self.assertIsNotNone(self.popup())
        r = self.request()
        self.assertRegex(r["file"], r"^popup-image/\d+\.png$")
        self.assertEqual((r["w"], r["h"]), (40, 30))
        with open(os.path.join(self.home, r["file"]), "rb") as a, open(self.img, "rb") as b:
            self.assertEqual(a.read(), b.read())
        self.assertEqual(self.calls(), ["do", "mod.open", '{"name": "image-pop"}'])

    def test_keeps_only_the_newest_copy(self):
        self.assertIsNotNone(self.popup())
        first = self.request()["file"]
        self.assertIsNotNone(self.popup())
        second = self.request()["file"]
        self.assertNotEqual(first, second)
        self.assertEqual(sorted(os.listdir(self.folder)), sorted(["request.json", second[len("popup-image/"):]]))

    def test_unknown_format_does_nothing(self):
        bad = os.path.join(self.tmp, "x.png")
        with open(bad, "wb") as f:
            f.write(b"png")
        self.assertIsNone(self.popup(bad))
        self.assertFalse(os.path.exists(self.home))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "calls.txt")))

    def test_missing_command_is_none(self):
        self.assertIsNone(iv.popup(self.img, self.home, os.path.join(self.tmp, "no-such-command")))

    def test_app_home_from_the_environment_else_the_config_folder(self):
        with mock.patch.dict(os.environ, {"HERDR_APP_HOME": "/x/home"}):
            self.assertEqual(iv.app_home(), "/x/home")
        with mock.patch.dict(os.environ):
            os.environ.pop("HERDR_APP_HOME", None)
            self.assertEqual(iv.app_home(), os.path.expanduser("~/.config/herdr-app"))


class ParseArgs(unittest.TestCase):
    def test_single_image(self):
        self.assertEqual(iv.parse_args(["iv", "/a.png"]), ("view", None, ["/a.png"]))

    def test_fifo_and_images(self):
        self.assertEqual(iv.parse_args(["iv", "--fifo", "/f", "a.png", "b.png"]),
                         ("view", "/f", ["a.png", "b.png"]))
        self.assertEqual(iv.parse_args(["iv", "a.png", "--fifo", "/f"]),
                         ("view", "/f", ["a.png"]))

    def test_send(self):
        self.assertEqual(iv.parse_args(["iv", "--send", "/f", "a.png"]), ("send", "/f", "a.png"))

    def test_usage_errors(self):
        for argv in (["iv"], ["iv", "--fifo"], ["iv", "--fifo", "/f"], ["iv", "a.png", "--fifo"],
                     ["iv", "--send", "/f"], ["iv", "--send", "/f", "a", "b"],
                     ["iv", "--bogus", "a.png"], ["iv", "a.png", "--close-pane"]):
            self.assertIsNone(iv.parse_args(argv), argv)


def write_png(path, w=4, h=4):
    """A tiny red RGB PNG, standard library only."""
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * w for _ in range(h))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class SendCommand(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fifo = os.path.join(self._tmp.name, "v.fifo")

    def send(self, *args):
        return subprocess.run([sys.executable, VIEWER, "--send", *args],
                              capture_output=True).returncode

    def test_no_viewer_exits_1(self):
        self.assertEqual(self.send(self.fifo, "/a.png"), 1)

    def test_usage_error_is_not_1(self):
        self.assertEqual(self.send(self.fifo), 2)

    def test_other_errors_are_not_1(self):
        os.mkfifo(self.fifo, 0o000)                   # EACCES, not "no viewer"
        self.assertEqual(self.send(self.fifo, "/a.png"), 3)


class Viewer:
    """The real viewer on a 24x80 pty; home is its app home, with a fake herdr-app on PATH."""
    def __init__(self, home, *args):
        self.master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 80, 48))
        bin_dir = os.path.join(home, "bin")
        os.makedirs(bin_dir, exist_ok=True)
        fake_herdr(bin_dir)
        env = dict(os.environ, HERDR_APP_HOME=home, PATH=bin_dir + os.pathsep + os.environ["PATH"])
        self.proc = subprocess.Popen([sys.executable, VIEWER, *args], stdin=slave, stdout=slave,
                                     stderr=slave, start_new_session=True, env=env)
        os.close(slave)
        self.out = bytearray()
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self):
        while True:
            try:
                data = os.read(self.master, 65536)
            except OSError:
                return
            if not data:
                return
            self.out += data

    def stop(self):
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        os.close(self.master)

    def type(self, data):
        os.write(self.master, data)

    def shown(self, text):
        return wait_for(lambda: text in self.out)


@unittest.skipUnless(shutil.which("chafa"), "needs chafa")
class ViewerProcess(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name
        self.a, self.b = (os.path.join(self.tmp, n) for n in ("a.png", "b.png"))
        write_png(self.a)
        write_png(self.b)
        self.fifo = os.path.join(self.tmp, "sub", "v.fifo")

    def spawn(self, *args):
        v = Viewer(os.path.join(self.tmp, "app"), *args)
        self.addCleanup(v.stop)
        return v

    def test_stack_send_flip_quit(self):
        v = self.spawn("--fifo", self.fifo, self.a)
        self.assertTrue(v.shown(b"\x1b]2;a.png\x07"))
        self.assertTrue(stat.S_ISFIFO(os.stat(self.fifo).st_mode))
        self.assertEqual(iv.send(self.fifo, self.b), iv.SENT)
        self.assertTrue(v.shown(b"\x1b]2;b.png  2/2\x07"))
        self.assertTrue(v.shown(b"2 / 2"))
        v.type(b"\x1b[D")
        self.assertTrue(v.shown(b"\x1b]2;a.png  1/2\x07"))
        v.type(b"q")
        self.assertEqual(v.proc.wait(5), 0)
        self.assertFalse(os.path.exists(self.fifo))

    def test_second_viewer_hands_its_image_to_the_first(self):
        first = self.spawn("--fifo", self.fifo, self.a)
        self.assertTrue(first.shown(b"\x1b]2;a.png\x07"))
        second = self.spawn("--fifo", self.fifo, self.b)
        self.assertEqual(second.proc.wait(5), 0)
        self.assertTrue(first.shown(b"\x1b]2;b.png  2/2\x07"))

    def test_click_on_left_arrow_flips(self):
        v = self.spawn(self.a, self.b)
        self.assertTrue(v.shown(b"\x1b]2;b.png  2/2\x07"))
        self.assertIn(b"\x1b[?1003h", v.out)                     # clicks and motion reported
        v.type(b"\x1b[<0;30;23M")                                # ❮ box: cols 28-34, rows 22-24
        self.assertTrue(v.shown(b"\x1b]2;a.png  1/2\x07"))

    def test_hover_lights_a_button_and_leaving_unlights_it(self):
        v = self.spawn(self.a, self.b)
        self.assertTrue(v.shown(b"\x1b]2;b.png  2/2\x07"))
        lit = (iv.HOVER + "╭─────╮").encode()
        v.type(b"\x1b[<35;30;23M")
        self.assertTrue(v.shown(lit))
        self.assertTrue(v.shown(b"\x1b]22;pointer\x1b\\"))
        mark = len(v.out)
        v.type(b"\x1b[<35;5;23M")                                # bottom row, off the buttons
        self.assertTrue(wait_for(lambda: b"\x1b]22;default\x1b\\" in v.out[mark:]))
        self.assertNotIn(lit, v.out[mark:])

    def test_click_on_the_image_opens_the_popup(self):
        v = self.spawn(self.a, self.b)
        self.assertTrue(v.shown(b"\x1b]2;b.png  2/2\x07"))
        mark = len(v.out)
        v.type(b"\x1b[<35;40;10M")                               # hover: a hand, no button lit
        self.assertTrue(wait_for(lambda: b"\x1b]22;pointer\x1b\\" in v.out[mark:]))
        self.assertNotIn(iv.HOVER.encode(), v.out[mark:])
        v.type(b"\x1b[<0;40;10M")
        home = os.path.join(self.tmp, "app")
        calls = os.path.join(home, "bin", "calls.txt")
        self.assertTrue(wait_for(lambda: os.path.exists(calls)))
        with open(calls) as f:
            self.assertEqual(f.read().splitlines(), ["do", "mod.open", '{"name": "image-pop"}'])
        with open(os.path.join(home, iv.POPUP_DIR, "request.json")) as f:
            self.assertEqual(json.load(f)["w"], 4)
        self.assertIsNone(v.proc.poll())                         # still running

    def assert_signal_cleans_up(self, signum):
        v = self.spawn("--fifo", self.fifo, self.a)
        self.assertTrue(v.shown(b"\x1b]2;a.png\x07"))
        self.assertTrue(v.shown(b"\x1b[?1006h"))
        v.proc.send_signal(signum)
        v.proc.wait(5)
        self.assertFalse(os.path.exists(self.fifo))
        self.assertTrue(v.shown(b"\x1b[?1003l"))                 # mouse reporting off
        self.assertEqual(iv.send(self.fifo, self.b), iv.NO_VIEWER)

    def test_hangup_removes_fifo_and_restores_terminal(self):
        self.assert_signal_cleans_up(signal.SIGHUP)

    def test_sigterm_removes_fifo_and_restores_terminal(self):
        self.assert_signal_cleans_up(signal.SIGTERM)

    def test_single_image_without_fifo(self):
        v = self.spawn(self.a)
        self.assertTrue(v.shown(b"\x1b]2;a.png\x07"))
        v.type(b"q")
        self.assertEqual(v.proc.wait(5), 0)
        self.assertNotIn(b" / ", v.out)                          # no bottom row


class Title(unittest.TestCase):
    def test_osc2_with_name(self):
        self.assertEqual(iv.title("plot.png"), "\x1b]2;plot.png\x07")

    def test_control_characters_dropped(self):
        self.assertEqual(iv.title("a\x07b\x1bc\n.png"), "\x1b]2;abc.png\x07")


class ChafaCommand(unittest.TestCase):
    def test_probe_asks_through_tty_with_short_wait(self):
        cmd = iv.chafa_command("/tmp/p.png", 80, 24, probe=True)
        self.assertIn("--probe=0.5", cmd)
        self.assertIn("--probe-mode=ctty", cmd)
        self.assertNotIn("--probe=off", cmd)

    def test_no_probe_by_default(self):
        cmd = iv.chafa_command("/tmp/p.png", 80, 24)
        self.assertIn("--probe=off", cmd)
        self.assertFalse(any(a.startswith("--probe-mode") for a in cmd))

    def test_sized_to_whole_pane(self):
        cmd = iv.chafa_command("/tmp/p.png", 80, 24)
        self.assertEqual(cmd[0], "chafa")
        self.assertIn("--view-size=80x23", cmd)
        for opt in ("-f", "kitty", "--passthrough=none", "--animate=off",
                    "--scale=max", "--align=mid,mid"):
            self.assertIn(opt, cmd)
        self.assertEqual(cmd[-1], "/tmp/p.png")

    def test_never_below_one_row(self):
        self.assertIn("--view-size=5x1", iv.chafa_command("x.png", 5, 1))


if __name__ == "__main__":
    unittest.main()
