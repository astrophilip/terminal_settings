"""Tests for image-view.py; the pty tests need chafa.

Run: python3 -m unittest discover -s herdr-app/scripts/tests -p 'test_image_view.py'
"""
import fcntl
import importlib.util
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
        self.assertEqual(self.P(b"\x1b[<35;8;1M"), ([], b""))   # motion: no q, no click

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
    def test_pieces_and_zones(self):
        parts, zones = iv.footer(1, 3, 60)
        self.assertEqual(parts, [(23, "‹", iv.BRIGHT), (28, "2 / 3", iv.MUTED_FG),
                                 (37, "›", iv.BRIGHT), (51, "x remove", iv.MUTED_FG)])
        self.assertEqual(zones, {"prev": (21, 25), "next": (35, 39), "remove": (51, 58)})

    def test_arrows_dim_at_the_ends(self):
        first, _ = iv.footer(0, 3, 60)
        last, _ = iv.footer(2, 3, 60)
        self.assertEqual((first[0][2], first[2][2]), (iv.DIM, iv.BRIGHT))
        self.assertEqual((last[0][2], last[2][2]), (iv.BRIGHT, iv.DIM))

    def test_narrow_pane(self):
        parts, zones = iv.footer(0, 2, 12)
        self.assertEqual(parts[0][0], 1)
        self.assertEqual(len(parts), 3)
        self.assertNotIn("remove", zones)

    def test_right_arrow_stays_on_screen(self):
        for cols in range(7, 16):
            parts, zones = iv.footer(0, 2, cols)
            self.assertLessEqual(parts[2][0], cols, cols)      # ›
            self.assertLessEqual(zones["next"][0], cols, cols)

    def test_narrow_pane_keeps_spaces_around_the_counter(self):
        parts, _ = iv.footer(0, 2, 10)
        self.assertEqual([p[0] for p in parts], [1, 3, 9])   # "‹ 1 / 2 ›"


class Act(TempImages):
    ZONES = {"prev": (21, 25), "next": (35, 39), "remove": (51, 58)}   # footer(1, 3, 60)

    def setUp(self):
        super().setUp()
        self.s = iv.Stack([self.a, self.b, self.c])
        self.s.idx = 1

    def act(self, action, row=30):
        return iv.act(self.s, action, self.ZONES, row)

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
        self.assertEqual(self.act(("click", 37, 30)), "draw")   # ›
        self.assertEqual(self.s.idx, 2)
        self.assertEqual(self.act(("click", 21, 30)), "draw")   # ‹, edge of its zone
        self.assertEqual(self.s.idx, 1)

    def test_click_off_the_bottom_row_or_zones_ignored(self):
        self.assertIsNone(self.act(("click", 37, 29)))
        self.assertIsNone(self.act(("click", 30, 30)))          # the counter
        self.assertEqual(self.s.idx, 1)

    def test_click_remove(self):
        self.assertEqual(self.act(("click", 51, 30)), "draw")
        self.assertEqual(self.s.images, [self.a, self.c])

    def test_remove_key(self):
        self.assertEqual(self.act(("remove",)), "draw")
        self.assertEqual(self.s.images, [self.a, self.c])

    def test_removing_the_only_image_quits(self):
        self.assertEqual(iv.act(iv.Stack([self.a]), ("remove",), self.ZONES, 30), "quit")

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
    """The real viewer on a 24x80 pty."""
    def __init__(self, *args):
        self.master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 80, 48))
        self.proc = subprocess.Popen([sys.executable, VIEWER, *args], stdin=slave,
                                     stdout=slave, stderr=slave, start_new_session=True)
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
        v = Viewer(*args)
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
        self.assertIn(b"\x1b[?1000h", v.out)                     # clicks reported
        v.type(b"\x1b[<0;33;24M")                                # ‹ at col 33, row 24
        self.assertTrue(v.shown(b"\x1b]2;a.png  1/2\x07"))

    def assert_signal_cleans_up(self, signum):
        v = self.spawn("--fifo", self.fifo, self.a)
        self.assertTrue(v.shown(b"\x1b]2;a.png\x07"))
        self.assertTrue(v.shown(b"\x1b[?1006h"))
        v.proc.send_signal(signum)
        v.proc.wait(5)
        self.assertFalse(os.path.exists(self.fifo))
        self.assertTrue(v.shown(b"\x1b[?1000l"))                 # mouse reporting off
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
