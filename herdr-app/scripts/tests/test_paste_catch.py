import glob, hashlib, json, os, re, shutil, subprocess, tempfile, time, unittest
from PIL import Image

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "paste-catch.sh")
FAKE = """#!/bin/bash
for a in "$@"; do last="$a"; done
if [ "$1" = "-e" ] && [ "$2" = "clipboard info" ]; then echo "$FAKE_INFO"; exit 0; fi
sleep "${FAKE_SLEEP:-0}"
cp "$FAKE_PNG" "$last"
"""
# hc get: FAKE_GET if set, else not_found on stderr (as hc does).
FAKE_HC = """#!/bin/bash
if [ "$1" = get ] && [ -n "$FAKE_GET" ]; then echo "$FAKE_GET"; exit 0; fi
echo '{"error":{"kind":"not_found"}}' >&2
exit 3
"""


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.dir = os.path.join(t, "pasted")
        os.mkdir(self.dir)
        self.bin = os.path.join(t, "bin")
        os.mkdir(self.bin)
        p = os.path.join(self.bin, "osascript")
        with open(p, "w") as fh:
            fh.write(FAKE)
        os.chmod(p, 0o755)
        p = os.path.join(self.bin, "hc")
        with open(p, "w") as fh:
            fh.write(FAKE_HC)
        os.chmod(p, 0o755)
        self.home = os.path.join(t, "home")
        os.mkdir(self.home)
        self.a = os.path.join(t, "a.png")
        self.b = os.path.join(t, "b.png")
        Image.new("RGB", (200, 100), "red").save(self.a)
        Image.new("RGB", (200, 100), "blue").save(self.b)

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, png, **kw):
        e = dict(os.environ, PATH=self.bin + ":" + os.environ["PATH"], HOME=self.home,
                 FAKE_INFO="«class PNGf», 100", FAKE_PNG=png)
        e.update(kw)
        return e

    def start(self, png, term="t7", app="claude-code", fg=True, at=None, busy=None, **kw):
        cmd = ["/bin/bash", SCRIPT] + (["--fg"] if fg else []) + [self.dir, term, app]
        cmd += [str(at) if at is not None else ""] if at is not None or busy is not None else []
        cmd += [str(busy)] if busy is not None else []
        return subprocess.Popen(cmd, env=self.env(png, **kw))

    def run_fg(self, png, term="t7", **kw):
        self.assertEqual(self.start(png, term, **kw).wait(), 0)

    def metas(self):
        out = []
        for f in sorted(glob.glob(self.dir + "/*.json")):
            with open(f) as fh:
                out.append(json.load(fh))
        return out

    def test_saves_png_and_meta(self):
        self.run_fg(self.a)
        self.assertEqual(len(glob.glob(self.dir + "/*.png")), 1)
        m = self.metas()
        self.assertEqual(len(m), 1)
        m = m[0]
        self.assertEqual(m["terminal"], "t7")
        self.assertEqual(m["app"], "claude-code")
        self.assertEqual((m["width"], m["height"], m["scale"]), (200, 100, 1))
        self.assertEqual(m["file"], "pasted-images/" + m["id"] + ".png")
        self.assertRegex(m["id"], r"^\d+-\d{3}$")
        self.assertEqual(list(m), ["id", "file", "terminal", "app", "time", "width", "height", "scale", "sha",
                                   "at", "turn", "busy", "session"])
        self.assertEqual((m["turn"], m["busy"], m["session"]), (None, 0, None))
        self.assertLessEqual(abs(m["at"] - m["time"] * 1000), 2000)

    def test_records_paste_moment(self):
        self.run_fg(self.a, at=1795822630123)
        self.assertEqual(self.metas()[0]["at"], 1795822630123)

    def test_bad_paste_moment_uses_now(self):
        self.run_fg(self.a, at="12x")
        m = self.metas()[0]
        self.assertLessEqual(abs(m["at"] - m["time"] * 1000), 2000)

    def test_records_agent_state_at_paste(self):
        sid = "11111111-aaaa-bbbb-cccc-000000000002"
        d = os.path.join(self.home, ".claude", "sessions")
        os.makedirs(d)
        with open(os.path.join(d, "4242.json"), "w") as fh:
            json.dump({"pid": 4242, "sessionId": sid}, fh)
        get = json.dumps({"address": "t7", "state": "live", "turn": 12, "foreground": {"pid": 4242},
                          "status": {"app": "claude-code", "state": "working"}})
        self.run_fg(self.a, FAKE_GET=get)
        m = self.metas()[0]
        self.assertEqual((m["turn"], m["busy"], m["session"]), (12, 1, sid))

    def get(self, state):
        return json.dumps({"address": "t7", "state": "live", "turn": 12, "foreground": {"pid": 4242},
                           "status": {"app": "codex", "state": state}})

    def test_busy_at_key_press_used_over_probe(self):
        self.run_fg(self.a, at=1795822630000, busy=0, FAKE_GET=self.get("working"))
        m = self.metas()[0]
        self.assertEqual((m["turn"], m["busy"]), (12, 0))

    def test_busy_at_key_press_while_probe_idle(self):
        self.run_fg(self.a, at=1795822630000, busy=1, FAKE_GET=self.get("idle"))
        m = self.metas()[0]
        self.assertEqual((m["turn"], m["busy"]), (12, 1))

    def test_bad_busy_argument_uses_probe(self):
        self.run_fg(self.a, at=1795822630000, busy="x", FAKE_GET=self.get("blocked"))
        self.assertEqual(self.metas()[0]["busy"], 1)

    def test_no_image_saves_nothing(self):
        self.run_fg(self.a, FAKE_INFO="«class utf8», 5")
        self.assertEqual(os.listdir(self.dir), [])

    def test_copied_files_with_png_save_nothing(self):
        # terminal.paste pastes copied files as if dropped, not the image.
        self.run_fg(self.a, FAKE_INFO="«class furl», 52, «class icns», 9000, «class PNGf», 100")
        self.assertEqual(os.listdir(self.dir), [])

    def test_text_with_png_saves_nothing(self):
        # terminal.paste pastes the text, not the image.
        self.run_fg(self.a, FAKE_INFO="«class PNGf», 100, «class utf8», 5, string, 5")
        self.assertEqual(os.listdir(self.dir), [])

    def test_browser_image_with_tiff_and_html_saved(self):
        self.run_fg(self.a, FAKE_INFO="«class PNGf», 100, TIFF picture, 200, «class HTML», 90")
        self.assertEqual(len(self.metas()), 1)

    def test_same_image_same_terminal_keeps_one(self):
        self.run_fg(self.a)
        self.run_fg(self.a)
        self.assertEqual(len(self.metas()), 1)

    def test_same_image_same_terminal_within_10s_keeps_one(self):
        self.run_fg(self.a, at=1795822630000)
        self.run_fg(self.a, at=1795822639000)
        self.assertEqual(len(self.metas()), 1)

    def test_double_paste_finishing_out_of_order_keeps_one(self):
        self.run_fg(self.a, at=1795822633000)
        self.run_fg(self.a, at=1795822630000)
        self.assertEqual(len(self.metas()), 1)

    def test_same_image_same_terminal_exactly_10s_apart_saved(self):
        # Skipped only within 10 s: at exactly 10 000 ms it is a new paste.
        self.run_fg(self.a, at=1795822630000)
        self.run_fg(self.a, at=1795822640000)
        self.assertEqual(len(self.metas()), 2)

    def test_same_image_same_terminal_after_10s_saved(self):
        self.run_fg(self.a, at=1795822630000)
        self.run_fg(self.a, at=1795822641000)
        m = self.metas()
        self.assertEqual(len(m), 2)
        self.assertEqual(m[0]["sha"], m[1]["sha"])

    def test_same_image_after_meta_without_paste_moment_saved(self):
        with open(self.a, "rb") as fh:
            sha = hashlib.sha256(fh.read()).hexdigest()
        with open(os.path.join(self.dir, "1795822600-000.json"), "w") as fh:
            fh.write('{"id":"1795822600-000","file":"pasted-images/1795822600-000.png","terminal":"t7",'
                     '"app":"claude-code","time":1795822600,"width":200,"height":100,"scale":1,"sha":"%s"}\n' % sha)
        self.run_fg(self.a)
        self.assertEqual(len(self.metas()), 2)

    def test_same_image_other_terminal_saved(self):
        self.run_fg(self.a, "t1")
        self.run_fg(self.a, "t2")
        self.assertEqual(len(self.metas()), 2)

    def test_same_image_after_newer_one_saved(self):
        self.run_fg(self.a)
        self.run_fg(self.b)
        self.run_fg(self.a)
        self.assertEqual(len(self.metas()), 3)

    def test_ids_sort_in_creation_order(self):
        for p in (self.a, self.b, self.a):
            self.run_fg(p)
        m = [x["sha"] for x in self.metas()]
        self.assertEqual(m[0], m[2])
        self.assertNotEqual(m[0], m[1])

    def test_concurrent_same_image_keeps_one(self):
        ps = [self.start(self.a, FAKE_SLEEP="0.3") for _ in range(2)]
        for p in ps:
            self.assertEqual(p.wait(), 0)
        self.assertEqual(len(self.metas()), 1)

    def test_remote_terminal_address(self):
        self.run_fg(self.a, "remote/t3")
        self.assertEqual(self.metas()[0]["terminal"], "remote/t3")

    def test_detached_returns_fast(self):
        t0 = time.time()
        self.assertEqual(self.start(self.a, fg=False, FAKE_SLEEP="2").wait(), 0)
        self.assertLess(time.time() - t0, 1.0)
        end = time.time() + 4
        while time.time() < end and not self.metas():
            time.sleep(0.1)
        self.assertEqual(len(self.metas()), 1)

    def test_stale_lock_is_broken(self):
        lock = os.path.join(self.dir, ".lock")
        os.mkdir(lock)
        os.utime(lock, (time.time() - 60, time.time() - 60))
        self.run_fg(self.a)
        self.assertEqual(len(self.metas()), 1)
        self.assertFalse(os.path.exists(lock))

    def test_lock_timeout_still_saves_and_keeps_lock(self):
        lock = os.path.join(self.dir, ".lock")
        os.mkdir(lock)
        t0 = time.time()
        self.run_fg(self.a)
        self.assertGreaterEqual(time.time() - t0, 1.5)
        self.assertEqual(len(self.metas()), 1)
        self.assertTrue(os.path.isdir(lock))

    def test_control_chars_in_terminal_stay_valid_json(self):
        self.run_fg(self.a, "t\n9")
        self.assertEqual(self.metas()[0]["terminal"], "t9")

    def test_quotes_and_backslashes_stay_valid_json(self):
        self.run_fg(self.a, 't"7\\x', app='a\\"b\\')
        m = self.metas()[0]
        self.assertEqual((m["terminal"], m["app"]), ('t"7\\x', 'a\\"b\\'))

    def png_at(self, dpi):
        p = os.path.join(self.tmp.name, "dpi%d.png" % dpi)
        Image.new("RGB", (200, 100), "green").save(p, dpi=(dpi, dpi))
        return p

    def test_scale_from_dpi(self):
        self.run_fg(self.png_at(144))
        self.assertEqual(self.metas()[0]["scale"], 2)

    def test_scale_clamped_to_2(self):
        self.run_fg(self.png_at(300))
        self.assertEqual(self.metas()[0]["scale"], 2)

    def test_detached_runs_without_exec_bit(self):
        p = os.path.join(self.tmp.name, "paste-catch.sh")
        shutil.copy(SCRIPT, p)
        os.chmod(p, 0o644)
        e = self.env(self.a)
        self.assertEqual(subprocess.run(["/bin/bash", p, self.dir, "t7", "claude-code"], env=e).returncode, 0)
        end = time.time() + 4
        while time.time() < end and not self.metas():
            time.sleep(0.1)
        self.assertEqual(len(self.metas()), 1)

    def fake_ln(self, extra):
        # Logs each target's extension. extra: bash run on every ln call, before the real ln (its case picks the target).
        p = os.path.join(self.bin, "ln")
        log = os.path.join(self.bin, "ln.log")
        with open(p, "w") as fh:
            fh.write('#!/bin/bash\nt="${@: -1}"\necho "${t##*.}" >> "%s"\n' % log
                     + extra + 'exec /bin/ln "$@"\n')
        os.chmod(p, 0o755)
        return log

    def ln_calls(self, log):
        with open(log) as fh:
            return fh.read().split()

    def test_json_ln_failure_leaves_no_orphan_png(self):
        log = self.fake_ln('case "$t" in *.json) exit 1;; esac\n')
        self.run_fg(self.a)
        calls = self.ln_calls(log)
        self.assertIn("png", calls)
        self.assertIn("json", calls)
        names = os.listdir(self.dir)
        self.assertEqual([n for n in names if not n.startswith(".")], [])
        self.assertFalse([n for n in names if n.startswith(".tmp-")])

    def test_temp_names_carry_the_time(self):
        # The widget dates .tmp-<epoch>-<pid>.* leftovers by name.
        src = os.path.join(self.bin, "src.log")
        self.fake_ln('echo "$1" >> "%s"\n' % src)
        t0 = int(time.time())
        self.run_fg(self.a)
        with open(src) as fh:
            names = [os.path.basename(x) for x in fh.read().split()]
        self.assertEqual(len(names), 2)
        for n in names:
            m = re.match(r"^\.tmp-(\d+)-\d+\.(png|json)$", n)
            self.assertTrue(m, n)
            self.assertLessEqual(abs(int(m.group(1)) - t0), 5)

    def test_json_write_failure_leaves_no_orphan_png(self):
        # After the png link, block the json tmp path with a directory ($1 is the png tmp).
        log = self.fake_ln('case "$t" in *.png) mkdir "${1%.png}.json";; esac\n')
        self.run_fg(self.a)
        self.assertIn("png", self.ln_calls(log))
        self.assertNotIn("json", self.ln_calls(log))
        names = os.listdir(self.dir)
        self.assertEqual([n for n in names if not n.startswith(".")], [])
        self.assertEqual([n for n in names if n.endswith(".png")], [])

    def test_no_temp_files_left(self):
        self.run_fg(self.a)
        self.run_fg(self.a)
        self.run_fg(self.b)
        names = os.listdir(self.dir)
        self.assertFalse([n for n in names if n.startswith(".tmp-")])
        self.assertNotIn(".lock", names)


if __name__ == "__main__":
    unittest.main()
