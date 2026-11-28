#!/bin/bash
# Wait for the turn to end in a herdr-app terminal, then type /clear and /fresh resume.
T="$1"
POLL="${FRESH_POLL:-2}"
[ -n "$T" ] || { echo "usage: fresh-clear.sh TERMINAL" >&2; exit 2; }

# A tagged send would stop /clear from running.
unset HC_TERMINAL_ID

# Prints "status pid turn", or "gone".
state() {
  hc get "$T" --json | jq -r 'if .state != "live" then "gone" else "\(.status.state // "none") \(.foreground.pid) \(.turn)" end'
}

read -r S PID0 TURN0 <<< "$(state)"
# The turn counter rises when a turn ends.
case "$S" in done|idle) ;; *) TURN0=$((TURN0 + 1)) ;; esac

end=$((SECONDS + ${FRESH_TIMEOUT:-600}))
while :; do
  read -r S PID TURN <<< "$(state)"
  case "$S" in
    done|idle) break ;;
    working|blocked|none) ;;
    *) echo "giving up: terminal state is '$S'"; exit 1 ;;
  esac
  [ "$SECONDS" -lt "$end" ] || { echo "timed out"; exit 1; }
  sleep "$POLL"
done
echo "turn ended ($S)"
[ "$PID" = "$PID0" ] || { echo "different program"; exit 1; }
[ "$TURN" -le "$TURN0" ] 2>/dev/null || { echo "another turn ran"; exit 1; }

# hc send holds while someone is typing.
out="$(hc send "$T" /clear)" || { echo "send /clear failed"; exit 1; }
case "$(jq -r '"\(.started) \(.status)"' <<< "$out")" in
  "false done"|"false idle") echo "sent /clear" ;;
  *) echo "clear went in as a prompt"; exit 1 ;;
esac

for _ in 1 2 3 4 5; do
  case "$(state)" in
    idle*) break ;;
    working*|gone|error*|"") echo "giving up after /clear"; exit 1 ;;
  esac
  sleep 0.2
done

hc send "$T" "/fresh resume" >/dev/null || { echo "send /fresh resume failed"; exit 1; }
echo "sent /fresh resume"
