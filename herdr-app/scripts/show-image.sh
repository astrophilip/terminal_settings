#!/usr/bin/env bash
# Show IMAGE in this tab's image viewer, opening one if needed; focus stays here.
# Prints the new terminal's id when a pane opened. Needs chafa, jq and python3.
set -euo pipefail

viewer="$(cd "$(dirname "$0")" && pwd)/image-view.py"

[ $# -eq 1 ] || { echo "usage: show-image.sh IMAGE" >&2; exit 2; }
case $1 in *$'\n'*) echo "show-image: can't show a path with a newline in it" >&2; exit 1 ;; esac
[ -n "${HC_TERMINAL_ID:-}" ] || { echo "show-image: not in a herdr-app terminal" >&2; exit 1; }
[ -f "$1" ] || { echo "show-image: no such file: $1" >&2; exit 1; }
command -v chafa >/dev/null || { echo "show-image: chafa is not installed" >&2; exit 1; }

image="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
read -r me tab dir target <<<"$(herdr-app ls | jq -r --arg t "$HC_TERMINAL_ID" \
  '.spaces[].tabs[] | .id as $tab | [.terminals[].pane] as $panes | .terminals[]
   | select(.terminal == $t)
   | "\(.pane) \($tab) \(if ($panes | length) == 1 then "right \($panes[0])" else "down \($panes[-1])" end)"')"
[ -n "$me" ] || { echo "show-image: $HC_TERMINAL_ID is not on screen" >&2; exit 1; }

# One viewer per tab; remote tab ids contain a /.
tmp=${TMPDIR:-/tmp}
fifo_dir="${tmp%/}/herdr-image-view-$(id -u)"
mkdir -p -m 700 "$fifo_dir"
[ -O "$fifo_dir" ] || { echo "show-image: $fifo_dir belongs to another user" >&2; exit 1; }
fifo="$fifo_dir/${tab//\//_}.fifo"

# One call at a time; the lock holds the caller's pid.
lock="$fifo.lock"
SECONDS=0
until (set -C; echo $$ >"$lock") 2>/dev/null; do
  pid=$(cat "$lock" 2>/dev/null || true)
  if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
    rm -f "${lock:?}"   # its caller was killed
  elif python3 -c 'import os, sys, time; sys.exit(time.time() - os.stat(sys.argv[1]).st_mtime < 10)' \
         "$lock" 2>/dev/null; then
    rm -f "${lock:?}"   # 10 s old
  else
    [ $SECONDS -lt 5 ] || { echo "show-image: busy: $lock" >&2; exit 1; }
    sleep 0.1
  fi
done
trap 'rm -f "${lock:?}"' EXIT

rc=0
python3 "$viewer" --send "$fifo" "$image" || rc=$?
case $rc in
  0) exit 0 ;;
  1) ;;   # no viewer listening
  *) echo "show-image: can't hand $image to the viewer" >&2; exit 1 ;;
esac

rm -f "$fifo"
args=$(jq -nc --arg v "$viewer" --arg f "$fifo" --arg i "$image" --arg d "$dir" --arg p "$target" \
  '{argv: ["python3", $v, "--fifo", $f, $i], direction: $d, pane: $p}')
t=$(herdr-app do pane.split "$args" | jq -r '.terminal // empty')
[ -n "$t" ] || { echo "show-image: pane.split failed" >&2; exit 1; }
herdr-app do pane.focus --pane "$me" >/dev/null
# Hold the lock until the viewer listens.
n=0
until [ -p "$fifo" ] || [ $n -ge 30 ]; do
  sleep 0.1
  n=$((n + 1))
done
echo "$t"
