import json, os, subprocess, tempfile, time, unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "prompt-count.sh")
# hc get T: get/<T, / as _>.json, else not_found on stderr (as hc does); exec --on M: runs locally with HOME=home-M.
# slow-get-M: get on machine M hangs; exec calls are logged to exec.log as "M TIMEOUT".
FAKE_HC = r"""#!/bin/bash
if [ "$1" = "get" ]; then
  case "$2" in */*) [ -e "$FAKE_HC_DIR/slow-get-${2%%/*}" ] && exec sleep 30 ;; esac
  f="$FAKE_HC_DIR/get/$(printf '%s' "$2" | tr / _).json"
  [ -f "$f" ] || { echo '{"error":{"kind":"not_found","message":"no terminal"}}' >&2; exit 3; }
  [ "$(/bin/cat "$f")" = FAIL ] && { echo '{"error":{"kind":"unavailable"}}' >&2; exit 1; }
  /bin/cat "$f"; exit 0
fi
if [ "$1" = "exec" ]; then
  shift; m=""; to=none
  while :; do case "$1" in --on) m=$2; shift 2 ;; --timeout) to=$2; shift 2 ;; --) shift; break ;; *) break ;; esac; done
  [ -n "$m" ] || exit 2
  echo "$m $to" >> "$FAKE_HC_DIR/exec.log"
  [ -e "$FAKE_HC_DIR/down-$m" ] && { echo "unreachable" >&2; exit 1; }
  # slow-M: hangs until hc's --timeout ends it.
  [ -e "$FAKE_HC_DIR/slow-$m" ] && { [ "$to" = none ] && exit 1; sleep "$to"; echo "timed out" >&2; exit 1; }
  export HOME="$FAKE_HC_DIR/home-$m"; mkdir -p "$HOME"; cd "$HOME" || exit 1
  exec "$@"
fi
exit 2
"""

SID_OLD = "11111111-aaaa-bbbb-cccc-000000000001"
SID_NEW = "11111111-aaaa-bbbb-cccc-000000000002"
SID_MID = "11111111-aaaa-bbbb-cccc-000000000003"
PASTE = 1795822630500  # 2026-11-27T23:37:10.500Z


def iso(ms):
    import datetime
    d = datetime.datetime.fromtimestamp(ms // 1000, datetime.timezone.utc)
    return d.strftime("%Y-%m-%dT%H:%M:%S") + ".%03dZ" % (ms % 1000)


def prompt(ms, text="hi"):
    return {"type": "user", "message": {"role": "user", "content": text},
            "origin": {"kind": "human"}, "promptId": "p", "timestamp": iso(ms)}


def midturn(ms):
    # Key order as in a live transcript; both timestamps are the delivery time.
    return {"parentUuid": "u0", "isSidechain": False,
            "attachment": {"type": "queued_command", "prompt": "x", "source_uuid": "s", "delivery_id": "d",
                           "commandMode": "prompt", "origin": {"kind": "human"}, "timestamp": iso(ms),
                           "humanTurn": True},
            "type": "attachment", "uuid": "u1", "timestamp": iso(ms), "sessionId": "x"}


def command(ms, name, human=False):
    # Built-ins (/model, /clear, /compact) carry no origin; skill commands (/fresh) carry the human one.
    d = {"parentUuid": None, "isSidechain": False, "promptId": "p", "type": "user",
         "message": {"role": "user", "content": "<command-name>%s</command-name>" % name},
         "uuid": "u", "timestamp": iso(ms)}
    if human:
        d["origin"] = {"kind": "human"}
    return d


def local_output(ms):
    return [{"type": "user", "isMeta": True, "message": {"role": "user",
             "content": "<local-command-caveat>x</local-command-caveat>"}, "timestamp": iso(ms)},
            {"type": "user", "message": {"role": "user",
             "content": "<local-command-stdout>x</local-command-stdout>"}, "timestamp": iso(ms)}]


def noise(ms):
    # Tool results, skill text and queue records: never human messages.
    return [
        {"type": "user", "message": {"content": [{"type": "tool_result",
         "content": '"origin":{"kind":"human"}'}]}, "timestamp": iso(ms)},
        {"type": "user", "isMeta": True, "message": {"content": "skill"}, "timestamp": iso(ms)},
        {"type": "queue-operation", "operation": "enqueue", "content": "x", "timestamp": iso(ms)},
        {"type": "user", "message": {"content": "<command-name>/clear</command-name>"}, "timestamp": iso(ms)},
    ]


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.dir = os.path.join(t, "pasted")
        os.mkdir(self.dir)
        self.hcdir = os.path.join(t, "hc")
        os.makedirs(os.path.join(self.hcdir, "get"))
        self.home = os.path.join(t, "home")
        os.makedirs(self.home)
        self.bin = os.path.join(t, "bin")
        os.mkdir(self.bin)
        p = os.path.join(self.bin, "hc")
        with open(p, "w") as fh:
            fh.write(FAKE_HC)
        os.chmod(p, 0o755)
        self.n = 0

    def tearDown(self):
        self.tmp.cleanup()

    def env(self):
        return dict(os.environ, PATH=self.bin + ":" + os.environ["PATH"],
                    HOME=self.home, FAKE_HC_DIR=self.hcdir)

    def run_count(self, **env):
        t0 = time.time()
        r = subprocess.run(["/bin/bash", SCRIPT, self.dir], env=dict(self.env(), **env),
                           capture_output=True, text=True, timeout=20)
        self.elapsed = time.time() - t0
        self.assertEqual(r.returncode, 0, r.stderr)
        self.lines = r.stdout.splitlines()
        out = {}
        for line in self.lines:
            k, v = line.split(" ")
            out[k] = v if v == "gone" else int(v)
        return out

    def probe(self, term):
        r = subprocess.run(["/bin/bash", SCRIPT, "--probe", term], env=self.env(),
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.rstrip("\n").split("\t")

    # An entry as paste-catch.sh writes it.
    def entry(self, term="t7", at=PASTE, turn=None, busy=0, session=None, with_at=True):
        self.n += 1
        i = "%d-%03d" % (at // 1000, self.n)
        m = {"id": i, "file": "pasted-images/%s.png" % i, "terminal": term, "app": "claude-code",
             "time": at // 1000, "width": 10, "height": 10, "scale": 1, "sha": "s%d" % self.n,
             "at": at, "turn": turn, "busy": busy, "session": session}
        if not with_at:
            del m["at"]
        with open(os.path.join(self.dir, i + ".json"), "w") as fh:
            fh.write(json.dumps(m) + "\n")
        return i

    def terminal(self, term, app="claude-code", state="working", turn=5, pid=4242, live=True):
        d = {"address": term, "state": "live" if live else "finished", "turn": turn,
             "foreground": {"argv": ["x"], "pid": pid} if pid else None,
             "status": {"app": app, "state": state} if state else None}
        with open(os.path.join(self.hcdir, "get", term.replace("/", "_") + ".json"), "w") as fh:
            json.dump(d, fh)

    def session(self, pid, sid, home=None):
        d = os.path.join(home or self.home, ".claude", "sessions")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "%d.json" % pid), "w") as fh:
            json.dump({"pid": pid, "sessionId": sid, "cwd": "/x"}, fh)

    def transcript(self, sid, lines, home=None, project="-Users-x-proj"):
        d = os.path.join(home or self.home, ".claude", "projects", project)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, sid + ".jsonl"), "w") as fh:
            for l in lines:
                fh.write(json.dumps(l, separators=(",", ":")) + "\n")

    # --- Claude Code: human messages in the transcript after the paste ---

    def test_counts_prompts_after_the_paste_only(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, [prompt(PASTE - 60000), prompt(PASTE + 2000), prompt(PASTE + 90000)])
        i = self.entry(session=SID_NEW)
        self.assertEqual(self.run_count(), {i: 2})

    def test_counts_mid_turn_messages(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, [prompt(PASTE + 1000), midturn(PASTE + 5000), midturn(PASTE + 6000)])
        i = self.entry(session=SID_NEW)
        self.assertEqual(self.run_count(), {i: 3})

    def test_ignores_tool_results_meta_and_queue_records(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, noise(PASTE + 1000) + [prompt(PASTE + 2000)] + noise(PASTE + 3000))
        i = self.entry(session=SID_NEW)
        self.assertEqual(self.run_count(), {i: 1})

    def test_counts_by_milliseconds(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, [prompt(PASTE - 200), prompt(PASTE + 200)])
        i = self.entry(session=SID_NEW)
        self.assertEqual(self.run_count(), {i: 1})

    def test_counts_old_and_current_session_after_clear(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_OLD, [prompt(PASTE + 1000)])
        self.transcript(SID_NEW, [prompt(PASTE + 9000), prompt(PASTE + 10000)])
        i = self.entry(session=SID_OLD)
        self.assertEqual(self.run_count(), {i: 3})

    def test_same_session_counted_once(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, [prompt(PASTE + 1000)])
        a = self.entry(session=SID_NEW)
        b = self.entry(session=SID_NEW)
        self.assertEqual(self.run_count(), {a: 1, b: 1})

    def test_each_entry_counts_from_its_own_paste(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, [prompt(PASTE + 1000), prompt(PASTE + 61000)])
        a = self.entry(session=SID_NEW)
        b = self.entry(at=PASTE + 60000, session=SID_NEW)
        self.assertEqual(self.run_count(), {a: 2, b: 1})

    def test_no_transcript_yet_counts_zero(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        i = self.entry(session=SID_NEW)
        self.assertEqual(self.run_count(), {i: 0})

    def test_entry_without_at_uses_time(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, [prompt(PASTE - 400), prompt(PASTE + 2000)])
        i = self.entry(session=SID_NEW, with_at=False)
        self.assertEqual(self.run_count(), {i: 2})

    def test_bad_session_ids_ignored(self):
        self.terminal("t7")
        self.session(4242, "../../etc")
        self.entry(session="../x", turn=5, busy=0)
        # No usable session: unknown, not the turn counter.
        self.assertEqual(self.run_count(), {})

    def test_paste_time_is_utc_in_any_timezone(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, [prompt(PASTE - 200), prompt(PASTE + 200)])
        i = self.entry(session=SID_NEW)
        self.assertEqual(self.run_count(TZ="America/Los_Angeles"), {i: 1})

    def test_builtin_commands_not_counted_skill_commands_are(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, [command(PASTE + 1000, "/model"), command(PASTE + 2000, "/compact")]
                        + local_output(PASTE + 3000) + [command(PASTE + 4000, "/fresh", human=True)])
        i = self.entry(session=SID_NEW)
        self.assertEqual(self.run_count(), {i: 1})

    def test_transcripts_read_without_cat(self):
        p = os.path.join(self.bin, "cat")
        with open(p, "w") as fh:
            fh.write("#!/bin/sh\nexit 1\n")
        os.chmod(p, 0o755)
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, [prompt(PASTE + 1000)])
        i = self.entry(session=SID_NEW)
        self.assertEqual(self.run_count(), {i: 1})

    # --- sessions after the paste: DIR/<id>.sessions ---

    def sessions_file(self, i):
        with open(os.path.join(self.dir, i + ".sessions")) as fh:
            return fh.read().split()

    def test_counts_middle_sessions(self):
        self.terminal("t7")
        self.transcript(SID_OLD, [prompt(PASTE - 1000), prompt(PASTE + 1000)])
        i = self.entry(session=SID_OLD)
        self.session(4242, SID_MID)
        self.transcript(SID_MID, [prompt(PASTE + 5000)])
        self.assertEqual(self.run_count(), {i: 2})
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, [prompt(PASTE + 9000)])
        self.assertEqual(self.run_count(), {i: 3})
        self.assertEqual(self.sessions_file(i), [SID_MID, SID_NEW])

    def test_no_sessions_file_while_session_unchanged(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        i = self.entry(session=SID_NEW)
        self.run_count()
        self.run_count()
        self.assertFalse(os.path.exists(os.path.join(self.dir, i + ".sessions")))

    def test_listed_sessions_count_without_current(self):
        self.terminal("t7", pid=None)
        self.transcript(SID_OLD, [prompt(PASTE + 1000)])
        self.transcript(SID_MID, [prompt(PASTE + 2000)])
        i = self.entry(session=SID_OLD)
        with open(os.path.join(self.dir, i + ".sessions"), "w") as fh:
            fh.write("../x\n%s\n%s\n" % (SID_MID, SID_MID))
        self.assertEqual(self.run_count(), {i: 2})

    def test_each_entry_counts_only_its_sessions(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_OLD, [prompt(PASTE + 1000)])
        self.transcript(SID_NEW, [prompt(PASTE + 2000)])
        a = self.entry(session=SID_OLD)
        b = self.entry(at=PASTE + 500, session=SID_NEW)
        self.assertEqual(self.run_count(), {a: 2, b: 1})

    # --- other agents, or no session: the core's turn counter ---

    def test_turn_counter_for_other_agents(self):
        self.terminal("t3", app="codex", state="idle", turn=7, pid=99)
        i = self.entry(term="t3", turn=5, busy=0)
        self.assertEqual(self.run_count(), {i: 2})

    def test_turn_counter_counts_a_turn_in_progress(self):
        self.terminal("t3", app="codex", state="working", turn=6, pid=99)
        i = self.entry(term="t3", turn=5, busy=0)
        self.assertEqual(self.run_count(), {i: 2})

    def test_turn_counter_paste_during_a_turn(self):
        self.terminal("t3", app="codex", state="idle", turn=6, pid=99)
        i = self.entry(term="t3", turn=5, busy=1)
        self.assertEqual(self.run_count(), {i: 0})

    def test_claude_without_any_session_is_unknown(self):
        # Claude's turn counter also counts turns no human started: never used for it.
        self.terminal("t7", turn=8, state="idle")
        self.entry(turn=5, busy=0)
        self.assertEqual(self.run_count(), {})

    def test_claude_entry_without_session_unknown_beside_one_with(self):
        self.terminal("t7", turn=8, state="idle")
        self.transcript(SID_OLD, [prompt(PASTE + 1000)])
        self.entry(turn=5, busy=0)
        b = self.entry(turn=5, busy=0, session=SID_OLD)
        self.assertEqual(self.run_count(), {b: 1})

    def test_no_turn_and_no_session_is_unknown(self):
        self.terminal("t3", app="codex", state="idle", turn=7, pid=99)
        self.entry(term="t3")
        self.assertEqual(self.run_count(), {})

    # --- ended agents ---

    def test_missing_terminal_is_gone(self):
        i = self.entry(term="t9", session=SID_NEW)
        self.assertEqual(self.run_count(), {i: "gone"})

    def test_finished_terminal_is_gone(self):
        self.terminal("t7", live=False)
        i = self.entry(session=SID_NEW)
        self.assertEqual(self.run_count(), {i: "gone"})

    def test_agent_exited_is_gone(self):
        self.terminal("t7", state=None, pid=None)
        i = self.entry(session=SID_NEW)
        self.assertEqual(self.run_count(), {i: "gone"})

    def test_unreachable_machine_is_unknown(self):
        with open(os.path.join(self.hcdir, "get", "remote_t3.json"), "w") as fh:
            fh.write("FAIL")
        self.entry(term="remote/t3", session=SID_NEW)
        self.assertEqual(self.run_count(), {})

    # --- remote machines: files read there through hc exec --on ---

    def test_remote_claude_reads_that_machines_transcript(self):
        rhome = os.path.join(self.hcdir, "home-remote")
        self.terminal("remote/t3", pid=777)
        self.session(777, SID_NEW, home=rhome)
        self.transcript(SID_NEW, [prompt(PASTE + 1000)], home=rhome)
        # Same session id here must not be read.
        self.transcript(SID_NEW, [prompt(PASTE + 2000), prompt(PASTE + 3000)])
        i = self.entry(term="remote/t3", session=SID_NEW)
        self.assertEqual(self.run_count(), {i: 1})

    def test_remote_down_while_reading_is_unknown(self):
        rhome = os.path.join(self.hcdir, "home-remote")
        self.terminal("remote/t3", pid=777)
        self.session(777, SID_NEW, home=rhome)
        open(os.path.join(self.hcdir, "down-remote"), "w").close()
        self.entry(term="remote/t3", session=SID_NEW)
        self.assertEqual(self.run_count(), {})

    # --- a slow machine must not hold up the rest ---

    def local_claude(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        self.transcript(SID_NEW, [prompt(PASTE + 1000)])
        return self.entry(session=SID_NEW)

    def test_slow_remote_get_is_bounded(self):
        local = self.local_claude()
        self.terminal("remote/t3", pid=777)
        self.terminal("remote/t4", pid=778)
        open(os.path.join(self.hcdir, "slow-get-remote"), "w").close()
        self.entry(term="remote/t3", session=SID_NEW)
        self.entry(term="remote/t4", session=SID_NEW)
        self.assertEqual(self.run_count(), {local: 1})
        # One bounded wait for the machine, not one per terminal.
        self.assertLess(self.elapsed, 5.5)

    def test_slow_remote_exec_is_bounded(self):
        local = self.local_claude()
        rhome = os.path.join(self.hcdir, "home-remote")
        for t, pid in (("remote/t3", 777), ("remote/t4", 778)):
            self.terminal(t, pid=pid)
            self.session(pid, SID_NEW, home=rhome)
            self.entry(term=t, session=SID_NEW)
        open(os.path.join(self.hcdir, "slow-remote"), "w").close()
        self.assertEqual(self.run_count(), {local: 1})
        self.assertLess(self.elapsed, 7.5)
        with open(os.path.join(self.hcdir, "exec.log")) as fh:
            calls = fh.read().split("\n")[:-1]
        self.assertTrue(calls)
        for c in calls:
            m, to = c.split(" ")
            self.assertTrue(to.isdigit() and int(to) <= 5, c)

    def test_local_terminals_before_remote(self):
        rhome = os.path.join(self.hcdir, "home-remote")
        self.terminal("remote/t3", pid=777)
        self.session(777, SID_NEW, home=rhome)
        self.transcript(SID_NEW, [prompt(PASTE + 1000)], home=rhome)
        r = self.entry(term="remote/t3", session=SID_NEW)
        local = self.local_claude()
        self.assertEqual(self.run_count(), {r: 1, local: 1})
        self.assertEqual(self.lines[0].split(" ")[0], local)

    # --- input handling ---

    def test_bad_metas_skipped(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        good = self.entry(session=SID_NEW)
        with open(os.path.join(self.dir, "1-000.json"), "w") as fh:
            fh.write("{")
        with open(os.path.join(self.dir, "2-000.json"), "w") as fh:
            fh.write(json.dumps({"id": "../settings", "terminal": "t7", "at": PASTE}))
        with open(os.path.join(self.dir, "3-000.json"), "w") as fh:
            fh.write(json.dumps({"id": "3-000", "terminal": 7, "at": PASTE}))
        self.assertEqual(self.run_count(), {good: 0})

    def test_meta_without_final_newline(self):
        self.terminal("t7")
        self.session(4242, SID_NEW)
        a = self.entry(session=SID_NEW)
        b = self.entry(session=SID_NEW)
        for i in (a, b):
            p = os.path.join(self.dir, i + ".json")
            with open(p) as fh:
                s = fh.read().rstrip("\n")
            with open(p, "w") as fh:
                fh.write(s)
        self.assertEqual(self.run_count(), {a: 0, b: 0})

    def test_empty_folder(self):
        self.assertEqual(self.run_count(), {})

    # --- probe, for paste-catch.sh ---

    def test_probe_claude(self):
        self.terminal("t7", state="working", turn=12)
        self.session(4242, SID_NEW)
        self.assertEqual(self.probe("t7"), ["12", "1", SID_NEW])

    def test_probe_idle_other_agent(self):
        self.terminal("t3", app="codex", state="idle", turn=3, pid=99)
        self.assertEqual(self.probe("t3"), ["3", "0", "-"])

    def test_probe_blocked_counts_as_busy(self):
        self.terminal("t3", app="codex", state="blocked", turn=3, pid=99)
        self.assertEqual(self.probe("t3"), ["3", "1", "-"])

    def test_probe_remote_session(self):
        rhome = os.path.join(self.hcdir, "home-remote")
        self.terminal("remote/t3", pid=777, turn=2, state="idle")
        self.session(777, SID_NEW, home=rhome)
        self.assertEqual(self.probe("remote/t3"), ["2", "0", SID_NEW])

    def test_probe_unknown_terminal(self):
        self.assertEqual(self.probe("t9"), ["-", "0", "-"])


if __name__ == "__main__":
    unittest.main()
