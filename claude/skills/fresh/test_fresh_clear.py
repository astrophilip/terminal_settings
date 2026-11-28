import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fresh-clear.sh")

# Fake hc: `get` replays one line of `states` per call (the last repeats), `send` logs to `sends`.
FAKE_HC = r'''#!/bin/bash
D="$(dirname "$0")"
case "$1" in
  get)
    n=$(cat "$D/n" 2>/dev/null || echo 1)
    line=$(sed -n "${n}p" "$D/states")
    if [ -z "$line" ]; then line=$(tail -n 1 "$D/states"); else echo $((n + 1)) > "$D/n"; fi
    set -- $line
    s=$1 pid=100 turn=5
    case "$s" in done|idle) turn=6 ;; esac
    for kv in "${@:2}"; do
      case "$kv" in pid=*) pid=${kv#pid=} ;; turn=*) turn=${kv#turn=} ;; esac
    done
    case "$s" in
      gone) echo '{"state":"finished"}' ;;
      unreadable) exit 1 ;;
      null) echo "{\"state\":\"live\",\"status\":null,\"turn\":$turn,\"foreground\":{\"pid\":$pid}}" ;;
      *) echo "{\"state\":\"live\",\"status\":{\"state\":\"$s\"},\"turn\":$turn,\"foreground\":{\"pid\":$pid}}" ;;
    esac ;;
  send)
    echo "${HC_TERMINAL_ID:+tagged:}${!#}" >> "$D/sends"
    [ "${!#}" = "$FAKE_SEND_FAIL" ] && exit 1
    echo "{\"started\":${FAKE_STARTED:-false},\"status\":\"${FAKE_SEND_STATUS:-done}\"}" ;;
esac
'''


def run(states, env_extra):
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "hc"), "w") as f:
            f.write(FAKE_HC)
        os.chmod(os.path.join(d, "hc"), 0o755)
        with open(os.path.join(d, "states"), "w") as f:
            f.write("\n".join(states) + "\n")
        # HC_TERMINAL_ID is set so a send the script forgets to untag shows up as "tagged:".
        env = dict(os.environ, PATH=d + os.pathsep + os.environ["PATH"], FRESH_POLL="0.05",
                   FRESH_TIMEOUT="5", HC_TERMINAL_ID="t9", **env_extra)
        subprocess.run(["/bin/bash", SCRIPT, "t1"], env=env, capture_output=True, timeout=30)
        try:
            with open(os.path.join(d, "sends")) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []


class FreshClearTest(unittest.TestCase):
    def check(self, cases, expected):
        for states, env_extra in cases:
            with self.subTest(states=states, env=env_extra):
                self.assertEqual(run(states, env_extra), expected)

    def test_clears_and_resumes_untagged(self):
        self.check([
            (["working", "blocked", "null", "done", "idle"], {}),
            (["done"], {}),  # never idle after /clear
        ], ["/clear", "/fresh resume"])

    def test_types_nothing_unless_its_own_turn_ended(self):
        self.check([
            (["working", "error"], {}),
            (["gone"], {}),
            (["working", "done pid=99"], {}),
            (["working", "done turn=7"], {}),
        ], [])

    def test_no_resume_unless_clear_ran(self):
        self.check([
            (["done"], {"FAKE_SEND_FAIL": "/clear"}),
            (["done"], {"FAKE_STARTED": "true"}),
            (["done"], {"FAKE_SEND_STATUS": "working"}),
            (["done", "done", "working"], {}),
            (["done", "done", "gone"], {}),
            (["done", "done", "unreadable"], {}),
        ], ["/clear"])


if __name__ == "__main__":
    unittest.main()
